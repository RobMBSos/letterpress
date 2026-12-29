# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""MIL-STD-1553B, P8/P9 positive/negative through a transceiver, idle equal.
Load alphabet(), BASE=0. BC takes a command by mailbox, sends data from
65..96, returns 1 for a valid reply at 128 (status) and 129..160 (data),
0 on timeout or error. RT answers RT/ SUB with status and up to 32 words
from 65..96, or records received words at 129 and returns command to host.
RT ignores damaged traffic. Host consumes mailbox before next command.
Ordinary addressed transfers only. No mode, broadcast or RT-to-RT.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN


def alphabet():
    pos, neg = "1" * 6 + "0" * 6, "0" * 6 + "1" * 6
    letters = [(neg, pos), (pos, neg), ("1", "0"), ("0", "1"), ("0", "0")]
    return voice(12, letters, PLAIN, rate=rate(12e6), most=4, msb=True, poly=1 << 31,
                 say=(8, 9), hear=(8, 9))


SEND = """
send:   ldi r1 64
        say 2 1 3               ; command or status sync
word:   crc 1
        ld r0 r1 +
        puth r0
        spell 16 crc
        spell 1 sendcrc
        dbnz r2 data
        say 4
        wait voice
        ret
data:   say 3                   ; split so parity starts before resetting CRC
        say 0 2
        jmp word
"""

# The first three letters are the three bit times of sync. The fourth
# through twentieth carry the word and parity. Look one letter beyond
# each word for either the next data sync or silence.
RECEIVE = """
listen: ldi r1 128
        hunt 4 0
        read 1 raw
        read 1 raw
        getl r0 pop
        br bad bad
        bnl 1 bad
        crc 1
        read 16 crc
        getl r0 pop
        br bad bad
        bnl 3 bad
bits:   read 1 crc
        getl r0 pop
        br bad bad
        read 1 raw
        st r0 r1 +
        getl r3 pop
        br bad bad
        br crcbad bad
        read 1 raw
        getl r3 pop
        br bad bad
        bl 4 finish
        bnl 3 bad
        read 1 raw
        getl r3 pop
        br bad bad
        bnl 0 bad
        crc 1
        read 16 crc
        getl r3 pop
        br bad bad
        bnl 2 bad
        ldi r3 161
        cmp r1 r3
        br zero bad
        jmp bits
finish: abort
        addi r1 -128
        ret
"""

BC = BEGIN + """
idle:   in r0
        ldi r1 64
        st r0 r1
        ldi r2 31
        and r2 r0
        br nonzero count
        ldi r2 32
count:  addi r2 1
        ldi r3 1
        shl r0 5
        br negative ask
        jmp go
ask:    mov r3 r2
        ldi r2 1
go:     st r3 r1 35
        call send
        ldi r0 70
        timer set r0
        wait pin 8 1 timer
        pins r0
        shr r0 8
        shl r0 15
        br zero bad
        ldi r0 3000&255
        ldih r0 3000>>8
        timer set r0 watch
        call listen
        timer set r0
        ldi r2 64
        ld r3 r2 35
        cmp r1 r3
        br nonzero bad
        ld r3 r2
        ldi r2 128
        ld r0 r2
        xor r0 r3
        shr r0 11
        br nonzero bad
        ldi r0 1
        out r0
        jmp idle
bad:    timer set r0
        abort
        ldi r0 0
        out r0
        jmp idle
""" + SEND + RECEIVE


RT = BEGIN + """
bad:    abort
        call listen
        ldi r3 128
        ld r0 r3
        mov r3 r0
        shr r3 11
        addi r3 -RT
        br nonzero bad
        mov r3 r0
        shl r3 6
        shr r3 11
        addi r3 -SUB
        br nonzero bad
        ldi r2 31
        and r2 r0
        br nonzero count
        ldi r2 32
count:  addi r2 1
        shl r0 5
        br negative asked
        cmp r1 r2
        br nonzero bad
        ldi r2 1
        jmp respond
asked:  addi r1 -1
        br nonzero bad
respond: ldi r0 0
        ldih r0 RT<<3
        ldi r1 64
        st r0 r1
        call send
        ldi r1 128
        ld r0 r1
        out r0
        jmp bad
""" + SEND + RECEIVE
