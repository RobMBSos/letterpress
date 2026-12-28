# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Turns the drawing of a line code into what the chip needs to hear it: an alphabet and a program.

    alphabet(drawing)            up to 128 words for data memory 0 to 127, the 59 words of the voice first
    listener(words, crc_bits)    the source of the one thread that listens, for tools/asm.py

`drawing` has: cells in a letter, ticks in a cell, rate (ticks per clock in 1/65536), idle (the level of
rest), zero, one, start and end (each cell 0 or 1), code ("plain": each bit is its letter, "change": a one
is the other letter than the one before), crc_bits and crc (the polynomial, first value zero).

A frame is the start letter, `words` words of 16 bits with the most significant bit first, the check sum
and the end letter. Between frames the wire rests for three letters. The wire is on pin 8.

The listener writes one record after another to data memory from word RECORDS on: the words of the frame,
then 1 if the frame is good and any other number if not, then the wear. It has FRAMES records at most.
A frame is good only if the wire had its start letter, its end letter and the right check sum. Spikes, noise
and a frame that is cut off are never good. A letter may have wrong ticks and still be recognised.
The names BASE, RECORDS, BITS and FRAMES are given to the assembler. It uses one thread and its voice, and
at most 128 words of program with the loader.
"""

from alphabet import PLAIN, margin, voice
from programs import BEGIN

PIN = 8


def alphabet(drawing):
    """The first tick of every cell is left out of the comparison, and the last one too if three are left:
    an edge may fall there. With two ticks left in a cell, a letter heard one tick early cannot be told
    from the wire one cell earlier, and the ear may follow the wrong one."""
    cells, ticks = drawing["cells"], drawing["ticks"]
    wide = lambda pattern: "".join(c * ticks for c in pattern)
    letters = [(wide(drawing[name]), "x") for name in ("zero", "one", "start", "end")]
    length = cells * ticks
    mask = sum(1 << length - 1 - (c * ticks + t) for c in range(cells) for t in range(1, max(4, ticks - 1)))
    table = PLAIN if drawing["code"] == "plain" else [(0, 0, 1, 1, 1), (1, 1, 0, 0, 1)]
    return voice(
        length, letters, table, rate=drawing["rate"], most=max(0, margin(letters, length, mask)), msb=True,
        hear=(PIN, 15), poly=drawing["crc"] << 32 - drawing["crc_bits"], mask=mask | 0xFFFF0000,
    )  # fmt: skip


def listener(words, crc_bits):
    """One read is always queued ahead of the one that is taken, so the program is written out for the
    number of words."""
    lines = [BEGIN, """
        ldi r1 RECORDS&255
        ldih r1 RECORDS>>8
        ldi r2 FRAMES
frame:  mov r3 r1
        crczero
        state 0
        hunt 4 0        ; the start letter, exactly
        read 16 crc"""]
    for _ in range(words - 1):
        lines.append("        read 16 crc\n        getl r0 pop\n        br bad fail\n        st r0 r3 +")
    lines.append(f"""
        read BITS crc
        getl r0 pop
        br bad fail
        st r0 r3 +
        read 1 raw      ; the end letter
        getl r0 pop     ; the check sum
        br bad fail
        br crcbad wrong
        getl r0 pop
        br bad fail
        bnl 3 fail
        ldi r0 1
        jmp done
wrong:  getl r0 pop
        ldi r0 3
        jmp done
fail:   abort
        ldi r0 2
done:   st r0 r1 {words}
        wear r0
        st r0 r1 {words + 1}
        addi r1 {words + 2}
        dbnz r2 frame
        halt
""")
    return "\n".join(lines)
