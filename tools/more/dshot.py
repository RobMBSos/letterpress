# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""DShot600: frames for the speed controller of a motor. The chip only sends, on one pin.

Host: writes one word for each frame, the command (0 to 2047) in bits 11 to 1 and the telemetry bit in bit 0.
Chip: the line code and the check sum. A frame starts as soon as its word is there. After it the wire is low
for three bits or longer.
Left to the host: how often a frame goes out. Left out: the answer of the bidirectional variant.
Outside: nothing. The input of a speed controller takes the logic level.

A bit is a letter of eight ticks, high for three (zero) or six (one). The check sum is the exclusive or of the
three groups of four bits. That is a CRC of four bits with the polynomial x^4 + 1, so the voice makes it.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN

SENDER = (
    BEGIN
    + """
        say 2           ; the wire rests low
next:   in r0
        shl r0 4
        puth r0         ; waits until the frame before has gone
        crczero
        spell 12 crc
        spell 4 sendcrc
        say 2 2 2
        jmp next
"""
)


def sender(pin, bits_per_second=600e3, clock=60e6):
    letters = [("11100000", "x"), ("11111100", "x"), ("0", "x")]
    return voice(8, letters, PLAIN, rate=rate(8 * bits_per_second, clock), track=False, msb=True, say=(pin, 15), poly=1 << 28)
