# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""MDIO, clause 22 of IEEE 802.3, at 2.5 MHz: the controller. Two pins, MDC and MDIO, which has a pull-up.

Host: writes request(...), and after it the data word if it is a write. It gets 1 and the 16 bits that were on
the wire, or 0 if nobody answered.
Chip: preamble, frame, turnaround, and the answer. It reads the wire back while it writes.
Left out: clause 45, and a preamble that is left out. Outside: a pull-up of 1.5 kohm on MDIO.

A bit is a letter of eight ticks: MDC low, then high, with the bit on MDIO. A third letter lets MDIO go. The
table knows the place in the frame: rows 0 to 13 count the first 14 bits, and the first bit of the operation
decides if row 14, which lets go of the wire and listens, comes after them. So one program does both.
"""

from alphabet import rate, voice
from programs import BEGIN

CONTROLLER = (
    BEGIN
    + """
        say 3           ; MDC rests low, MDIO is free
again:  in r3
        ldi r1 0        ; a read sends zeros, which let go of the wire
        mov r0 r3
        shl r0 2
        br negative ask
        in r1
ask:    state 0
        ldi r2 10
pre:    say 1 1 1       ; 32 ones
        dbnz r2 pre
        say 1 1
        puth r3
        putl r1
        spell 32 x      ; the whole frame. What is heard is what was on the wire
        say 3
        getl r0
        geth r1 pop
        br bad nobody
        shl r1 15       ; the second bit of the turnaround is always a zero
        br nonzero nobody
        ldi r1 1
        out r1
        out r0
        jmp again
nobody: ldi r1 0
        out r1
        jmp again
"""
)


def request(read, phy, reg):
    """The first half of a frame: start 01, operation, address of the PHY, register, turnaround 10 of a write."""
    return 1 << 14 | (2 if read else 1) << 12 | phy << 7 | reg << 2 | (0 if read else 2)


def table():
    plain = 15
    rows = [(0, k + 1, 1, k + 1, 1) for k in range(14)]
    rows[2] = (0, plain, 1, 3, 1)               # the operation: 01 is a write, 10 a read
    rows.append((2, 14, 1, plain, 1))           # says: let go, for ever. Hears: the pull-up, then plain bits
    return rows + [(0, plain, 1, plain, 1)]


def controller(mdc, mdio, hertz=2.5e6, clock=60e6):
    """MDIO moves when MDC falls, and is judged just before MDC rises."""
    letters = [("00001111", "0"), ("00001111", "1"), ("00001111", "x"), ("0", "x")]
    return voice(
        8, letters, table(), rate=rate(8 * hertz, clock), most=0, track=False, msb=True,
        say=(mdc, mdio), hear=(15, mdio), mask=1 << 16 + 4, mute=(2, 3),
    )  # fmt: skip
