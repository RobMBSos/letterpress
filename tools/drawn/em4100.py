# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""EM4100, the tag: Manchester at 64 or 32 cycles of the field for one bit. One thread, two pins.

Pins: the clock of the field in (100 to 150 kHz), the modulation out, high = the switch is off.
Host: writes the three words of an identifier into the data memory, then their address. It can change the
identifier at any time, the new one begins after a whole frame.
Chip: header, both parities and the stop bit, frame after frame without a gap, for ever.
Left out: the biphase and PSK parts. Outside: coil, supply, the circuit that makes a clock of the field, load switch.

The ticks of the voice are the cycles of the field. The table draws a bit as two halves, each of one or two letters.
The parity of a row is a CRC of one bit.
"""

from alphabet import voice
from programs import BEGIN

TAG = (
    BEGIN
    + """
        state 0
        crczero
        in r3           ; where the identifier is
        ldi r0 0        ; the stream begins with a stop bit. Without it the nine ones after a rest
        puth r0         ; look the same as nine zeros
        spell 1
        jmp frame
new:    in r3
frame:  ldi r0 255
        ldih r0 255
        puth r0         ; waits until the queue is free, so this program is always one command ahead
        spell 9
        ldi r2 0        ; the parities of the columns, in the upper four bits
        ld r1 r3 0
        ldi r0 2
        call rows
        ld r1 r3 1
        ldi r0 4
        call rows
        ld r1 r3 2
        ldi r0 4
        call rows
        puth r2
        spell 4
        ldi r0 0
        puth r0
        spell 1
        br in new
        jmp frame

rows:   puth r1
        xor r2 r1
        spell 4 crc
        spell 1 sendcrc ; leaves a zero in the register
        shl r1 4
        dbnz r0 rows
        ret
"""
)


def identifier(customer, data):
    """The three words of a tag: eight bits of the customer and 32 of data."""
    if not (0 <= customer < 256 and 0 <= data < 1 << 32):
        raise ValueError("eight bits of the customer and 32 bits of data")
    return [customer << 8, data >> 16, data & 0xFFFF]


def parts(field=8, out=8, cycles=64, thread=0, base=None, wrong=False):
    """What to load: [(thread, program, names, {data address: words})]. `cycles` of the field for one bit, 64 or 32.
    `wrong` turns the parities of all rows over."""
    if cycles not in (32, 64):
        raise ValueError("a bit has 32 or 64 cycles of the field")
    base = 64 * thread if base is None else base
    # Row 0 takes the bit and says its first letter. The other letters of a zero are rows 1 to 3, of a one rows 4 to 6.
    # They take nothing: rows of that kind after the last bit still belong to the command.
    half = cycles // 32                         # letters of sixteen cycles for one half of a bit
    table = [(0, 1, 1, 4, 1)] + [None] * 6
    for bit, row in ((0, 1), (1, 4)):
        letters = [bit] * (half - 1) + [1 - bit] * half
        for k, said in enumerate(letters):
            after = row + k + 1 if k + 1 < len(letters) else 0
            table[row + k] = (said, after, said, after, 0)
    table = [row or (0, 0, 0, 0, 1) for row in table]
    alphabet = voice(16, [("0", "x"), ("1", "x")], table, ticks="rise", tick_pin=field, track=False, msb=True, crc_inv=wrong,
                     say=(out, 15), poly=1 << 31)  # fmt: skip
    return [(thread, TAG, {"BASE": base}, {base: alphabet})]
