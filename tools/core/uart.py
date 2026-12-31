# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Full duplex UART. TX and RX have independent clocks and start times."""

from math import ceil

from alphabet import PLAIN, voice
from programs import BEGIN


def parity(value, kind):
    if kind in ("even", "odd"):
        return (bin(value).count("1") & 1) ^ (kind == "odd")
    return {"none": 0, "mark": 1, "space": 0}[kind]


def frame(value, bits=8, kind="none", stops=1):
    if not 0 <= value < 1 << bits:
        raise ValueError("data width")
    word = value | parity(value, kind) << bits
    return word << 1 | ((1 << int(stops)) - 1) << (1 + bits + (kind != "none"))


def received(word, bits=8, kind="none"):
    """Decode a ring entry. The final stop sample is in bit 15."""
    samples = word >> (15 - bits - (kind != "none"))
    value = samples & ((1 << bits) - 1)
    if not samples:
        return None, "break"
    if not word & 0x8000:
        return value, "framing"
    if kind != "none" and samples >> bits & 1 != parity(value, kind):
        return value, "parity"
    return value, None


def send_break(bit_times, bits=8, kind="none", stops=1):
    low = max(bit_times, 2 + bits + (kind != "none") + stops)
    return [0] * ceil(low * 1.01 / 16) + [0xffff]


def divider(baud, copies, lengths):
    choices = []
    for k in copies:
        for length in lengths:
            ideal = baud * k * length * 65536 / 60000000
            word = round(ideal)
            if 1 <= word <= 65536 and k * baud <= 30000000:
                choices.append((abs(word / ideal - 1), -length, k, word & 65535))
    _, neg, copies, word = min(choices)
    return -neg, copies, word


def config(baud, bits=8, kind="none", stops=1, tx=8, rx=8, broken=False):
    """Two 64-word data pages. Each can be overwritten while its thread is stopped."""
    if not 300 <= baud <= 6000000 or not 5 <= bits <= 9 or stops not in (1, 1.5, 2):
        raise ValueError("format or baud")
    parity(0, kind)
    n = 1 + bits + (kind != "none")
    # Repeat each bit with non-consuming table rows. Longer periods give
    # fine resolution down to 300 baud. Half a bit is an integer of letters.
    # A SAY fits three letters. At low rates keep the finer divider
    # choice and send the fourth half-stop letter separately.
    copies = (2, 4, 6) if stops == 1.5 and baud >= 19200 else (2, 4, 6, 8)
    length, k, rate = divider(baud, copies, range(1, 17))
    table = [(0, 1, 1, k, 1)]
    for bit in (0, 1):
        for i in range(k - 1):
            nxt = len(table) + 1 if i < k - 2 else 0
            table.append((bit, nxt, bit, nxt, 0))
    drawings = [("0", "x"), ("1", "x")]
    tx_words = voice(length, drawings[::-1] if broken else drawings, table,
                     rate=rate, track=False, say=(tx, 15), lag=0)
    tx_words += [n + int(stops) - 6, k // 2 if stops == 1.5 else 0, 0, 0, 0]
    # At slow rates use a timer for RX. Faster rates use the matcher.
    slow = round(3750000 / baud) if baud < 19200 else 0
    if baud <= 3750000:
        # HUNT locks on low sample 11. Compare the newest four samples
        # on both inputs so the median of 15 votes is sample 8 of 16.
        # This leaves five ticks after the last vote for break recovery.
        length, _, rate = divider(max(baud, 19200), [1], [16])
        rx_words = voice(length, [("0", "0"), ("1", "1")], PLAIN,
                         rate=rate, track=False, most=15,
                         hear=(rx, rx), mask=0x000f07ff)
    else:
        length, _, rate = divider(baud, [1], range(15, 9, -1))
        rx_words = voice(length, drawings, PLAIN, rate=rate, track=False, most=15,
                         hear=(rx, 15), mask=(1 << (length - 1)) - 1)
    rx_words += [n - 5, slow, 0, n, 254]
    return tx_words, rx_words


def sender(cts=None, rts=None, rx_base=64):
    """Serve one pending pair during transmission, including the final frame."""
    resume = "" if rts is None else f"""
        ; Signed distance to the stop threshold, including counter wrap.
        ; Read the producer last. RX publishes it before raising RTS.
        ldi r3 {rx_base & 255}
        ldih r3 {rx_base >> 8}
        ld r0 r3 63
        ld r3 r3 61
        sub r0 r3
        br negative held
        br zero held
        pin {rts} low
"""
    # Never wait on a full voice queue. Preload the *next* data word
    # before queuing the previous frame's optional half stop.
    source = BEGIN + f"""
        state 0
        say 1
        jmp block
poll:   br in service
        ret
service: in r0
        mov r0 r0
        br negative resume
        ldi r3 BASE&255
        ldih r3 BASE>>8
        st r0 r3 61
        in r0
        st r0 r3 62
        ret
resume: {resume}
        ; An idle wake has no active block (r1 is ffff). Otherwise
        ; poll again now in case a pair immediately followed the wake.
held:   mov r1 r1
        br negative block
        br in service
        ret

block:  in r1
        mov r1 r1
        br negative resume
        in r2
first:  ld r0 r1 +
        putl r0
prepare: mov r0 r0
        br zero low
        call poll
        ldi r3 BASE&255
        ldih r3 BASE>>8
        ld r3 r3 59
"""
    for n in range(7, 14):
        # Keep the no-CTS idle test right beside SPELL for the shortest
        # frames. Each trip around this loop takes two thread slots.
        gate = f"""wait{n}: call poll
        br busy wait{n}
        pins r0
        shl r0 {15-cts}
        br negative wait{n}""" if cts is not None else f"""wait{n}: br in more{n}
        br busy wait{n}"""
        more = "" if cts is not None else f"""
more{n}: call service
        jmp wait{n}"""
        source += f"""
        dbnz r3 size{n}
        {gate}
        spell {n}
        jmp sent{more}
size{n}:
"""
    return source + """
low:    call poll
        br busy low
        spell 16
        dbnz r2 first
        jmp finish
sent:   call poll
        ldi r3 BASE&255
        ldih r3 BASE>>8
        ld r3 r3 60
        dbnz r2 preload
        call extra
        jmp finish
preload: ld r0 r1 +
        putl r0
        call extra
        jmp prepare
extra:  mov r3 r3
        br zero ended
        dbnz r3 two
        say 1
        ret
two:    dbnz r3 three
        say 1 1
        ret
three:  dbnz r3 four
        say 1 1 1
ended:  ret
finish: call poll
        br busy finish
        br out reply
        jmp finish
reply:  out r1
        ldi r3 BASE&255
        ldih r3 BASE>>8
        ld r2 r3 62
        mov r2 r2
        br nonzero queued
        jmp block
queued: ld r1 r3 61
        ldi r0 0
        st r0 r3 62
        jmp first

        ; A fourth letter only occurs at low rates. POLL takes the
        ; return address and may use r0, so restore the preloaded value.
four:   say 1 1 1
drain:  call poll
        br busy drain
        say 1
        mov r2 r2
        br zero finish
        addi r1 -1
        ld r0 r1 +
        jmp prepare
"""


def receiver(rx=8, rts=None):
    """Pipeline the next HUNT before popping the stop sample."""
    ready = "" if rts is None else f"pin {rts} low"

    def credit(label):
        if rts is None:
            return ""
        return f"""
        ld r3 r2 63
        cmp r1 r3
        br nonzero {label}
        ; A stale TX credit read can lower RTS at most four slots after
        ; that read. Raise it five slots after publishing the producer.
        mov r3 r3
        pin {rts} high
{label}:
"""
    source = BEGIN + f"""
        state 0
        {ready}
        ldi r2 BASE&255
        ldih r2 BASE>>8
        ld r3 r2 60
        mov r3 r3
        br nonzero slow
        ldi r1 0
        addi r1 -1
        hunt 1 0
        ld r3 r2 59
"""
    for n in range(6, 12):
        source += f"""
        dbnz r3 size{n}
read{n}: read {n}
        call store
        jmp read{n}
size{n}:
"""
    return source + f"""
store:  mov r3 r1
        ldih r3 RING>>8
        st r0 r3
        addi r1 1
        st r1 r2 61
{credit("below")}
        hunt 1 0
        geth r0 pop
        bl 1 good
        wait pin RX 1
        abort
        hunt 1 0
good:   ret

slow:   ld r1 r2 60
        shr r1 1
        wait pin RX 0
        timer set r1
        wait timer
        pins r0
        shl r0 15-RX
        br negative slow
        ld r3 r2 62
        ldi r0 0
sample: ld r1 r2 60
        timer add r1
        wait timer
        shr r0 1
        pins r1
        shl r1 15-RX
        br negative one
        jmp next_bit
one:    ldi r1 0
        ldih r1 128
        or r0 r1
next_bit:
        dbnz r3 sample
        ld r1 r2 61
        mov r3 r1
        ldih r3 RING>>8
        st r0 r3
        addi r1 1
        st r1 r2 61
{credit("below_slow")}
        wait pin RX 1
        jmp slow
""".replace("RX", str(rx))
