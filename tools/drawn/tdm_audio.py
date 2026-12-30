# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""TDM audio, one direction at a time. P0 BCK and P1 frame from master,
P2 data from sender. Thread 0 follows these pins. Master adds thread 1.
Host packs whole frames MSB first. Fixed length burst, delayed or left
justified. No converter, system clock output or sample arithmetic.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN

BCK = 1_250_000


def setup(master, tx, slots, width, frames, delayed=True, broken=False):
    """Return DATA from zero and a list of programs in thread order."""
    size = slots * width
    assert width in (16, 24, 32) and 1 <= slots <= 16 and 64 <= size <= 512
    assert size % 32 == 0 and frames > 0 and size * frames <= 896 * 16
    letters = [("0", "x"), ("1", "x")]
    if broken and tx:
        letters.reverse()
    data = voice(1, letters, PLAIN, msb=True, track=False, most=0,
                 ticks="fall" if tx else "rise", tick_pin=0,
                 say=(2 if tx else 15, 15), hear=(15 if tx else 2, 15))
    count = size * frames // 32
    source = "BASE = 0\n" + BEGIN + f"""
        ldi r1 128
        ldi r2 {count & 255}
        ldih r2 {count >> 8}
"""
    if tx:
        source += """
        call fill
        wait pin 1 0
        wait pin 1 1
""" + ("        say 0\n" if delayed else "") + """
next:   spell 32
        dbnz r2 more
        wait voice
        out r2
        halt
more:   call fill
        jmp next
fill:   ld r0 r1 +
        puth r0
        ld r0 r1 +
        putl r0
        ret
"""
    else:
        source += """
        wait pin 1 0
        wait pin 1 1
""" + ("        read 1\n        getl r0 pop\n" if delayed else "") + """
next:   read 32
        geth r0
        st r0 r1 +
        getl r0 pop
        st r0 r1 +
        dbnz r2 next
        out r2
        halt
"""
    programs = [source]
    if master:
        # Draw a complete clock with the frame bit on the other wire.
        data += [0] * 5 + voice(2, [("01", "0"), ("01", "1"), ("11", "0"), ("00", "0")],
                                PLAIN, rate=rate(2 * BCK), track=False, say=(0, 1))
        programs.append("BASE = 64\n" + BEGIN + f"""
        say 2
        ldi r0 0
        putl r0
        puth r0
        in r1
        ldi r2 {frames & 255}
        ldih r2 {frames >> 8}
frame:  say 1
        spell 31
""" + "        spell 32\n" * (size // 32 - 1) + """
        dbnz r2 frame
""" + ("        say 0\n" if delayed else "") + """
        say 3
        wait voice
        out r2
        halt
""")
    return data, programs


def pack(values, width):
    """Raw unsigned slots including any low zero padding."""
    assert all(0 <= v < 1 << width for v in values)
    bits = "".join(f"{v:0{width}b}" for v in values)
    assert len(bits) % 32 == 0
    return [int(bits[i:i + 16], 2) for i in range(0, len(bits), 16)]


def unpack(words, width):
    bits = "".join(f"{w:016b}" for w in words)
    return [int(bits[i:i + width], 2) for i in range(0, len(bits), width)]
