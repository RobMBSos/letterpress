# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""DMX512, 250 kb/s 8N2, P8 to or from RS-485. Load alphabet(tx), BASE=0.
COUNT is the packet size including START code, 1..513. One byte per word
from 64. TX sends on any mailbox word, returns COUNT after the minimum
period. RX returns COUNT for a whole configured prefix, zero for bad stops.
Restart RX after a fault is automatic. Host sets size and interprets START.
Slot watchdog 1 ms, break detector 66.7 us. No checksum in DMX.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN


def alphabet(tx):
    # Lock after 12 low ticks. Leave room to rearm before the next start.
    return voice(16, [("0", "x"), ("1", "x")], PLAIN, rate=rate(4e6), most=5, mask=0xFFF,
                 track=False, say=(8 if tx else 15, 15), hear=(15 if tx else 8, 15))


TX = BEGIN + """
        say 1
next:   in r0
        ldi r1 64
        ldi r2 COUNT&255
        ldih r2 COUNT>>8
        ldi r0 4800&255
        ldih r0 4800>>8
        timer set r0            ; 1.28 ms from break to next packet or more
        ldi r3 10
brk:    say 0 0 0               ; 120 us
        dbnz r3 brk
        say 1 1 1
        say 1                   ; 16 us mark
slot:   ld r0 r1 +
        putl r0
        say 0
        spell 8
        say 1 1
        wait voice              ; leave a short mark while loading the next slot
        dbnz r2 slot
        wait timer
        addi r1 -64
        out r1
        jmp next
"""

RX = BEGIN + """
again:  abort
        wait pin 8 0
        ldi r0 250              ; low longer than any slot, 66.7 us
        timer set r0
        wait pin 8 1 timer
        pins r0
        shr r0 8
        shl r0 15
        br nonzero again
        wait pin 8 1
        ldi r1 64
        ldi r2 COUNT&255
        ldih r2 COUNT>>8
slot:   ldi r3 3750&255
        ldih r3 3750>>8
        timer set r3 watch
        hunt 1 0
        read 8
        read 1 raw
        geth r0 pop
        br bad wrong
        read 1 raw
        getl r3 pop
        bnl 1 wrong
        br bad wrong
        getl r3 pop
        bnl 1 wrong
        br bad wrong
        timer set r3
        shr r0 8
        st r0 r1 +
        dbnz r2 slot
        addi r1 -64
        out r1
        jmp again
wrong:  timer set r3
        ldi r0 0
        out r0
        jmp again
"""
