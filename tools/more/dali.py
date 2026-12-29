# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""DALI single controller, P8 to and from a bus interface, low active.
Load alphabet(), BASE=0. Mailbox in: 16-bit forward frame, address first.
Out: backward byte, 256 for silence, 257 for a bad reply. The chip supplies
start, stop, turnaround and timeout. Host chooses commands and retries.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN


def alphabet():
    # A tick either way is 1/6 of a bit. Enough to follow a slow lamp.
    return voice(6, [("111000", "x"), ("000111", "x"), ("1", "x")], PLAIN,
                 rate=rate(7200), most=1, msb=True, say=(8, 15), hear=(8, 15))


SOURCE = BEGIN + """
        say 2
next:   in r0
        puth r0
        say 1
        spell 16
        say 2 2 2  ; 2.46 ms of stop
        wait voice
        ldi r1 32000&255
        ldih r1 32000>>8
        timer set r1
        wait pin 8 0 timer
        pins r1
        shr r1 8
        shl r1 15
        br nonzero silent
        ldi r1 32300&255
        ldih r1 32300>>8
        timer set r1 watch
        hunt 2 1
        read 8
        read 1 raw
        getl r0 pop
        br bad wrong
        shl r0 8
        shr r0 8
        timer set r1
        ldi r2 3
stop:   getl r1 pop
        br bad wrong
        bnl 2 wrong
        addi r2 -1
        br zero done
        read 1 raw
        jmp stop
silent: ldi r0 0
        ldih r0 1
        jmp done
wrong:  timer set r1
        abort
        ldi r1 31000&255
        ldih r1 31000>>8
        timer set r1        ; let even a damaged reply finish
        wait timer
        ldi r0 1
        ldih r0 1
done:   out r0
        ldi r1 27000&255
        ldih r1 27000>>8
        timer set r1
        wait timer
        timer add r1
        wait timer
        jmp next
"""
