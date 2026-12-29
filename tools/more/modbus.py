# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Modbus RTU responder at 115200 baud 8N2, P8 to/from automatic RS-485.
BASE=0, UNIT=1..247. Host puts 128 holding registers at 128..255.
Handles eight-byte requests, function 03 and exceptions 1, 2 and 3.
No mailbox. The voice checks the CRC and sends it. The thread checks
the pauses and ignores broadcast, framing errors and damaged requests.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN


def alphabet():
    return voice(16, [("0", "x"), ("1", "x")], PLAIN, rate=rate(16 * 115200),
                 track=False, most=5, mask=0xFFF, say=(8, 15), hear=(8, 15), poly=0x80050000)


SOURCE = BEGIN + """
        say 1
quiet:  wait pin 8 1
        ldi r3 6563&255
        ldih r3 6563>>8
        timer set r3            ; 1.75 ms at rates above 19200
        wait pin 8 0 timer
        pins r0
        shr r0 8
        shl r0 15
        br zero quiet
ready:  crc 16
        ldi r1 64
        ldi r2 8
        jmp byte
more:   ldi r3 2825&255         ; 750 us plus the tail of the second stop
        ldih r3 2825>>8
        timer set r3
        wait pin 8 0 timer
        pins r0
        shr r0 8
        shl r0 15
        br nonzero quiet
byte:   hunt 1 0
        read 8 crc
        read 1 raw
        geth r0 pop
        br bad quiet
        read 1 raw
        getl r3 pop
        bnl 1 quiet
        br bad quiet
        getl r3 pop
        bnl 1 quiet
        br bad quiet
        shr r0 8
        st r0 r1 +
        dbnz r2 more
        br crcbad quiet
        ldi r3 6578&255
        ldih r3 6578>>8
        timer set r3
        wait pin 8 0 timer
        pins r0
        shr r0 8
        shl r0 15
        br zero quiet
        ldi r1 64
        ld r0 r1
        ldi r3 UNIT
        cmp r0 r3
        br nonzero ready
        ld r0 r1 1
        ldi r2 1
        addi r0 -3
        br nonzero refuse
        ldi r2 3
        ld r0 r1 4
        mov r0 r0
        br nonzero refuse
        ld r3 r1 5
        mov r3 r3
        br zero refuse
        ldi r0 125
        sub r0 r3
        br negative refuse
        ldi r2 2
        ld r0 r1 2
        mov r0 r0
        br nonzero refuse
        ld r1 r1 3
        ldi r0 128
        sub r0 r1
        sub r0 r3
        br negative refuse
        addi r1 127
        addi r1 1
        crc 16
        ldi r0 UNIT
        call send
        ldi r0 3
        call send
        mov r0 r3
        shl r0 1
        call send
reg:    ld r2 r1 +
        swap r0 r2
        call send
        mov r0 r2
        call send
        dbnz r3 reg
        jmp tail
refuse: crc 16
        ldi r0 UNIT
        call send
        ldi r1 64
        ld r0 r1 1
        ldi r3 128
        or r0 r3
        call send
        mov r0 r2
        call send
tail:   say 0
        spell 8 sendcrc
        say 1 1
        say 0
        spell 8 sendcrc
        say 1 1
        wait voice
        jmp quiet
send:   putl r0
        say 0
        spell 8 crc
        say 1 1
        ret
"""
