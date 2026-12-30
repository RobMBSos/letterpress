# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Slow LPC I/O, memory and firmware cycles, host OR selected peripheral.
P0..3 LAD, P8 LCLK, P9 LFRAME#, P10 LRESET#. Threads 0 and 1 listen
in pairs on rising edges. Thread 0 drives nibbles during low. Host sets
cycle format and outgoing data. 100 kHz only, late outputs and release.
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
          waits=0, long=False, error=False, silent=False, broken=False):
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

    def pair(bit):
        # Four two-wire letters. Raw READ returns the closest letter number.
        letters = [("0", "0"), ("1", "0"), ("0", "1"), ("1", "1")]
        return voice(1, letters, PLAIN, ticks="rise", tick_pin=8,
                     track=False, most=0, hear=(bit, bit + 1))

    data = pair(0) + [0] * 5 + pair(2) + [0] * 5 + outgoing
    if host:
        main = initiator(len(request), 0 if write else size * 2)
    else:
        main = responder(len(request), len(response), silent)
    return data, ["BASE = 0\n" + BEGIN + main + IO, UPPER]


UPPER = "BASE = 64\n" + BEGIN + """
        ldi r1 123
upper:  wait flag 1
        read 1 raw
        getl r0 pop
        stat r0
        shl r0 14
        shr r0 12
        st r0 r1
        signal 2
        jmp upper
"""


IO = """
sample: signal 1
        read 1 raw
        getl r0 pop
        stat r0
        shl r0 14
        shr r0 14
        wait flag 2
        ldi r3 123
        ld r3 r3
        or r0 r3
        ret

free:   pin 0 release
        pin 1 release
        pin 2 release
        pin 3 release
        ret

drive:  wait pin 8 0
""" + "".join(f"""
        shl r0 {12 if bit == 3 else 1}
        br negative high{bit}
        pin {bit} low
        jmp done{bit}
high{bit}:  pin {bit} high
done{bit}:
""" for bit in (3, 2, 1, 0)) + """
        wait pin 8 1
        ret
"""


def initiator(count, received):
    return f"""
        pin 9 high
        wait pin 10 1
        in r0
        ldi r1 128
        ldi r2 {count - 1}
        wait pin 8 1
        wait pin 8 0
        pin 9 low
        ld r0 r1 +
        call drive
        pin 9 high
send:   ld r0 r1 +
        call drive
        dbnz r2 send
        call free
        wait pin 8 0
        wait pin 8 1
        ldi r2 3
        ldi r1 0
        ldih r1 2
syncs:  call sample
        addi r0 0
        br zero ready
        addi r0 -5
        br zero syncs
        addi r0 -1
        br zero syncs
        addi r0 -4
        br zero error
        dbnz r2 syncs
        jmp timeout
error:  ldi r0 10
ready:  st r0 r1 +
        ldi r2 ({received + 1})&255
        ldih r2 ({received + 1})>>8
take:   call sample
        st r0 r1 +
        dbnz r2 take
        wait pin 8 0
        wait pin 8 1
        ldi r1 0
        ldih r1 2
        ld r0 r1
        out r0
        halt

timeout:wait pin 8 0
        pin 9 low
        ldi r2 3
abort:  wait pin 8 1
        wait pin 8 0
        dbnz r2 abort
        ldi r0 15
        call drive
        pin 9 high
        call free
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
take:   call sample
        st r0 r1 +
        dbnz r2 take
        wait pin 8 0
        wait pin 8 1
        ldi r1 128
        ldi r2 {response}&255
        ldih r2 {response}>>8
        jmp {"silent" if silent else "answer"}
answer: wait pin 8 0
        pins r0
        shl r0 6
        br negative speak
        jmp aborted
speak:  ld r0 r1 +
        call drive
        dbnz r2 answer
        call free
        wait pin 8 0
        wait pin 8 1
        ldi r0 0
        out r0
        halt
silent: wait pin 9 0
aborted:call free
        wait pin 9 1
        ldi r0 15
        out r0
        halt
"""
