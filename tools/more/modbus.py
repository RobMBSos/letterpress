# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Modbus RTU responder, P8 to/from automatic RS-485. BASE=0, UNIT=1..247.
Load alphabet(baud) and source(baud) for 19200 8E1 or 115200 8N2.
Host puts 128 holding registers at 128..255. No mailbox.
Handles eight-byte requests, function 03 and exceptions 1, 2 and 3.
The voice checks and sends CRC. The thread times pauses, checks and
sends parity, and ignores broadcast, framing errors and damaged requests.
"""

from math import ceil

from alphabet import PLAIN, rate, voice
from programs import BEGIN


def alphabet(baud=115200):
    return voice(16, [("0", "x"), ("1", "x")], PLAIN, rate=rate(16 * baud),
                 track=False, most=5, mask=0xFFF, say=(8, 15), hear=(8, 15), poly=0x80050000)


def fold(temp):
    """XOR the eight high bits of r0 into bit 15 while the voice runs."""
    return "".join(f"""
        mov {temp} r0
        shl {temp} {shift}
        xor r0 {temp}""" for shift in (4, 2, 1))


EVEN_RX = fold("r3") + """
        geth r3 pop         ; bit 15 holds the received parity
        br bad quiet
        xor r0 r3           ; keep the sign until the stop bit is popped
"""

FIRST_STOP = """
        geth r3 pop
        br bad quiet
        not r3 r3           ; sign set for a low first stop bit
"""

EVEN_TX = """
check:  say 0
        crch r0             ; next eight bits of CRC, in reverse order
        spell 8 sendcrc
        jmp parity          ; reversing a byte leaves parity unchanged
send:   putl r0
        say 0
        spell 8 crc
        shl r0 8
parity:
""" + fold("r2") + """
        br negative odd
        say 0 1
        ret
odd:    say 1 1
        ret
"""

STOP_TX = """
check:  say 0
        spell 8 sendcrc
        say 1 1
        ret
send:   putl r0
        say 0
        spell 8 crc
        say 1 1
        ret
"""


def source(baud):
    """Count from each start bit. Allow for the slowest legal character
    before timing the silence. One timer unit is 16 clocks at 60 MHz."""
    char = 11e6 / baud
    short, long = {19200: (1.5 * char, 3.5 * char), 115200: (750, 1750)}[baud]
    idle = ceil(long * 3.75)
    within = ceil((char / 0.98 + short) * 3.75)
    rest = ceil((long - short) * 3.75)
    even = baud == 19200
    return BEGIN + f"""
        say 1
quiet:  wait pin 8 1
        ldi r3 {idle}&255
        ldih r3 {idle}>>8
        timer set r3
        wait pin 8 0 timer
        pins r0
        shr r0 8
        shl r0 15
        br zero quiet
ready:  crc 16
        ldi r1 64
        ldi r2 8
        wait pin 8 0
        jmp byte
more:   wait pin 8 0 timer
        pins r0
        shr r0 8
        shl r0 15
        br nonzero gap
byte:   ldi r3 {within}&255
        ldih r3 {within}>>8
        timer set r3        ; one character plus t1.5
        hunt 1 0
        read 8 crc
        read 1
        geth r0 pop
        br bad quiet
        read 1 raw
        mov r3 r0
        shr r3 8
        st r3 r1 +
{EVEN_RX if even else FIRST_STOP}
        getl r3 pop
        bnl 1 quiet
        br bad quiet
        br negative quiet   ; bad parity or first stop, after draining the last bit
        dbnz r2 more
gap:    ldi r3 {rest}&255
        ldih r3 {rest}>>8
        timer add r3        ; extend t1.5 to t3.5 for the final byte
        wait pin 8 0 timer
        pins r0
        shr r0 8
        shl r0 15
        br zero quiet
        mov r2 r2
        br nonzero ready    ; partial request
        br crcbad ready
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
reg:    ld r0 r1
        swap r0 r0
        call send
        ld r0 r1 +
        call send
        dbnz r3 reg
        jmp tail
refuse: mov r3 r2
        crc 16
        ldi r0 UNIT
        call send
        ldi r1 64
        ld r0 r1 1
        ldi r2 128
        or r0 r2
        call send
        mov r0 r3
        call send
tail:   call check
        call check
        wait voice
        jmp quiet
{EVEN_TX if even else STOP_TX}
"""


SOURCE = source(115200)     # Original interface with alphabet()
