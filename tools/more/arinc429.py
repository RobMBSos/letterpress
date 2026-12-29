# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""ARINC 429 A/B on P8/P9 through an external bipolar line interface.
BASE=0. alphabet(speed, tx) at 100000 or 12500. TX takes a word in two
mailbox writes, low half first, and supplies odd parity in place of bit 31.
RX returns 1 then both halves including parity, or 0 on a bad word.
Host packs labels in wire order. Checks return to null and a trailing gap,
without measuring the exact minimum gap. Run one role per voice.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN


def alphabet(speed, tx):
    pulse, null, rise = "1" * 8 + "0" * 8, "0" * 16, "0" * 15 + "1"
    # The last two letters catch the first non-null tick. Tracking can
    # move back one tick so that the first READ includes that tick too.
    letters = [(null, pulse), (pulse, null), (null, null), (null, rise), (rise, null)]
    return voice(16, letters, PLAIN, rate=rate(16 * speed), most=2,
                 say=(8, 9) if tx else (15, 15), hear=(15, 15) if tx else (8, 9), poly=1 << 31)


TX = BEGIN + """
        say 2
next:   in r0
        putl r0
        in r0
        puth r0
        crc 1
        spell 31 crc
        spell 1 sendcrc
        say 2 2 2
        say 2 2
        wait voice
        jmp next
"""

RX = BEGIN + """
again:  abort
        crc 1
        hunt 24 0
        read 32 crc
        read 1 raw
        getl r0
        br bad wrong
        geth r1 pop
        br crcbad wrong
        ldi r2 3
gap:    getl r3 pop
        br bad wrong
        bnl 2 wrong
        addi r2 -1
        br zero good
        read 1 raw
        jmp gap
good:   ldi r2 1
        out r2
        out r0
        out r1
        jmp again
wrong:  ldi r2 0
        out r2
        jmp again
"""
