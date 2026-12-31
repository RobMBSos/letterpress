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
    length, k, rate = divider(baud, (2, 4, 6, 8), range(1, 17))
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


def order(address, count):
    """Write these two words to DATA, then send their address as one mailbox word."""
    if not 0 <= address < 1024 or not 1 <= count <= 1024-address:
        raise ValueError("frame block outside DATA")
    return [address, count]


def sender(cts=None, rts=None, rx_base=64):
    """One mailbox word addresses an order. The plain voice queues gapless frames."""
    gate = "" if cts is None else f"wait voice\nwait pin {cts} 0\n"
    wake = "block"
    drain = "wait voice"
    finish = "jmp block"
    if rts is not None:
        # PUTL has copied the frame. r0 and r3 are scratch until SPELL.
        # Distinguish a wake in the idle loop (r1 negative) from one
        # while working. A zero remaining count means wait to post OUT.
        gate = "call check\n"
        wake = "ready"
        drain = "call check"
        pause = "" if cts is None else f"""
        pins r0
        shl r0 {15-cts}
        br negative check"""
        finish = f"""
        ldi r3 BASE&255
        ldih r3 BASE>>8
        ld r1 r3 61
        mov r1 r1
        br zero block
        st r2 r3 61
        addi r1 -1
        jmp send

check:  br in service
        br busy check
        mov r2 r2
        br zero posting
        {pause}
        ret
posting: br out free
        jmp check
free:   ret

        ; A third order never overwrites the pending one. Record its
        ; descriptor address plus one at BASE+62 until the host clears it.
service: ldi r0 BASE&255
        ldih r0 BASE>>8
        ld r3 r0 61
        mov r3 r3
        in r3
        br nonzero full
        addi r3 1
        br zero ready
        st r3 r0 61
        jmp check
full:   addi r3 1
        br zero ready
        st r3 r0 62
        jmp check

        ; Read the producer last. RX publishes it five slots before
        ; raising RTS. A wake using the old count can only lower it
        ; four slots after the read, before that raise.
ready:  ldi r3 {rx_base & 255}
        ldih r3 {rx_base >> 8}
        ld r0 r3 63
        ld r3 r3 61
        sub r0 r3
        br negative held
        br zero held
        pin {rts} low
held:   mov r1 r1
        br negative block
        jmp check
"""
    source = BEGIN + f"""
        state 0
        say 1
block:  in r1
        mov r1 r1
        br negative {wake}
send:   ld r2 r1 1
        ld r1 r1
next_tx: ld r0 r1 +
        mov r3 r0
        br zero low
        ldi r3 BASE&255
        ldih r3 BASE>>8
        ld r3 r3 59
"""
    for n in range(7, 14):
        source += f"""
        dbnz r3 size{n}
        putl r0
        {gate}spell {n}
        jmp sent
size{n}:
"""
    return source + f"""
low:    putl r0
        spell 16
        jmp next_word
sent:   ldi r3 BASE&255
        ldih r3 BASE>>8
        ld r3 r3 60
        mov r3 r3
        br zero next_word
extra:  say 1
        dbnz r3 extra
next_word:
        dbnz r2 next_tx
        {drain}
        out r1
        {finish}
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
