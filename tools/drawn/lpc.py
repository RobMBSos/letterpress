# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Slow LPC I/O, memory and firmware cycles, host OR selected peripheral.
P0..3 LAD, P8 LCLK, P9 LFRAME#, P10 LRESET#. Threads 0 and 1 listen
in pairs on rising edges. Two more voices drive LAD in pairs. Host sets
cycle format and outgoing data. Slow clock, late outputs and release.
No DMA, bus master, asynchronous reset, optional pins or PCI timing.
"""

from alphabet import PLAIN, voice
from programs import BEGIN

RATE = 100_000


def nibbles(data):
    return [v for byte in data for v in (byte & 15, byte >> 4)]


def unpack(data):
    return bytes(a | b << 4 for a, b in zip(data[::2], data[1::2]))


def setup(host, kind, write, address=0, payload=b"\0", select=0,
          waits=0, long=False, error=False, silent=False, broken=False, direct=False):
    """One cycle. The peripheral captures the request, independent of address."""
    size = len(payload)
    assert 0 <= waits <= 63 and (long or waits <= 8)
    if kind == "fw":
        assert size in ((1, 2, 4) if write else (1, 2, 4, 16, 128))
        assert not error and not (write and waits) and address % size == 0
        assert 0 <= select <= 15 and 0 <= address < 1 << 28
        header = [14 if write else 13, select]
        digits = 7
    else:
        assert kind in ("io", "mem") and size == 1
        digits = 4 if kind == "io" else 8
        assert 0 <= address < 1 << (4 * digits)
        header = [0, (kind == "mem") * 4 + write * 2]
    header.extend(address >> (4 * j) & 15 for j in reversed(range(digits)))
    if kind == "fw":
        header.append(size.bit_length() - 1)

    request = header + (nibbles(payload) if write else []) + [15]
    response = [6 if long else 5] * waits + [10 if error else 0]
    response += ([] if write else nibbles(payload)) + [15]
    outgoing = request if host else response
    if broken:
        outgoing[-1] = 0

    data, programs = [], []
    letters = [("0", "0"), ("1", "0"), ("0", "1"), ("1", "1"), ("x", "x")]
    for bit in (0, 2):
        data += voice(1, letters[:4], PLAIN, ticks="rise", tick_pin=8,
                      track=False, most=0, hear=(bit, bit + 1)) + [0] * 5
    if host:
        main = initiator(len(request), 0 if write else size * 2, direct)
    else:
        main = responder(len(request), len(response), silent)
    programs.extend(["BASE = 0\n" + BEGIN + main, UPPER])
    for bit, flag in ((0, 0), (2, 3)):
        program = f"BASE = {len(data)}\n" + BEGIN
        data += voice(1, letters, PLAIN, ticks="rise" if direct else "fall",
                      tick_pin=8, track=False, say=(bit, bit + 1)) + [0] * 5
        pairs = [v >> bit & 3 for v in outgoing]
        if host:
            # Release before START. Every transition, even the first
            # one, now follows an external tick. Re-arm for an abort.
            program += f"""
        wait flag {flag}
        say 4
""" + send(pairs) + f"""
        wait flag {flag}
        wait pin 8 0
        say 4 4 3
        say 4
"""
        elif not silent:
            # Count from START through the driven turnaround, then leave
            # both pins floating for the whole empty turnaround.
            program += f"""
        ldi r1 {len(request) - 1}
        wait pin 9 1
        wait pin 9 0
        wait pin 8 1
count:  wait pin 8 0
        wait pin 8 1
        dbnz r1 count
""" + ("" if direct else "        wait pin 8 0\n") + "        say 4\n"
            if waits:
                if direct:
                    program += "        wait pin 8 0\n"
                program += f"""
        ldi r1 {waits}
again:  say {pairs[0]}
        wait pin 8 1
        wait pin 8 0
        pins r0
        shl r0 6
        br negative more
        abort
        halt
more:   dbnz r1 again
"""
            program += send(pairs[waits:])
        programs.append(program + "        halt\n")
    return data, programs


def send(pairs):
    """Three two-wire letters per instruction. Letter four releases LAD."""
    stream = pairs + [4]
    return "".join("        say " + " ".join(map(str, stream[i:i + 3])) + "\n"
                   for i in range(0, len(stream), 3))


UPPER = "BASE = 64\n" + BEGIN + """
        ldi r1 123
upper:  read 1 raw
        getl r0 pop
        stat r0
        shl r0 14
        shr r0 12
        st r0 r1
        jmp upper
"""


# Both listeners sample the same rising edge. Thread 1 always writes
# its pair before the load, even if its GETL is one clock later.
SAMPLE = """read 1 raw
        getl r0 pop
        stat r0
        shl r0 14
        shr r0 14
        ldi r3 123
        ld r3 r3
        or r0 r3"""


def initiator(count, received, direct):
    start = ("        pin 9 low\n        wait pin 8 0" if direct else
             "        wait pin 8 0\n        pin 9 low")
    return f"""
        pin 9 high
        wait pin 10 1
        ldi r2 {count}
        in r0
        signal 0
        signal 3
        wait pin 8 1
{start}
        wait pin 8 1
        pin 9 high
send:   wait pin 8 0
        wait pin 8 1
        dbnz r2 send
        ldi r2 3
        ldi r1 0
        ldih r1 2
        read 1 raw
; Low pair 3 is absent SYNC, 1 short wait, 0 ready. Only a
; long wait and error share a low pair. Check the upper one then.
syncs:  read 1 raw
        getl r0 pop
        bl 3 silence
        bl 1 syncs
        bl 0 normal
        ldi r3 123
        ld r3 r3
        addi r3 -4
        br zero syncs
        ldi r0 10
        jmp ready
normal: ldi r0 0
ready:  st r0 r1 +
        ldi r2 ({received + 1})&255
        ldih r2 ({received + 1})>>8
take:   {SAMPLE}
        st r0 r1 +
        dbnz r2 take
        getl r0 pop     ; already listening for the empty turnaround
        ldi r1 0
        ldih r1 2
        ld r0 r1
        out r0
        halt

silence:dbnz r2 syncs
{start}
        wait pin 8 1
        signal 0
        signal 3
        ldi r2 3
abort:  wait pin 8 0
        wait pin 8 1
        dbnz r2 abort
        pin 9 high
        ldi r0 15
        out r0
        halt
"""


def responder(request, response, silent):
    return f"""
        wait pin 10 1
        ldi r1 0
        ldih r1 2
        ldi r2 {request}
        wait pin 9 1
        wait pin 9 0
        read 1 raw
take:   {SAMPLE}
        st r0 r1 +
        dbnz r2 take
        wait pin 8 0
        wait pin 8 1
        ldi r2 {response}&255
        ldih r2 {response}>>8
        jmp {"silent" if silent else "answer"}
answer: wait pin 8 0
        pins r0
        shl r0 6
        br negative speak
        jmp aborted
speak:  wait pin 8 1
        dbnz r2 answer
        wait pin 8 0
        wait pin 8 1
        ldi r0 0
        out r0
        halt
silent: wait pin 9 0
aborted:wait pin 9 1
        ldi r0 15
        out r0
        halt
"""
