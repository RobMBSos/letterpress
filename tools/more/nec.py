# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""NEC infrared, the code of most remote controls. SENDER and RECEIVER are two programs, one pin each.

Sender, host: writes two words for each key, command * 256 + address, and then how many repeat codes follow.
Sender, chip: the 38 kHz carrier, leader, inverted bytes, stop, and 110 ms from one start to the next.
Receiver, host: gets 1 and then command * 256 + address, or 2 for a repeat code, or 0 for a code that was cut or
whose inverted bytes do not fit. Receiver, chip: all the rest. Left out: codes with an address of 16 bits.
Outside: a transistor and the infrared LED at the sender (high is light). At the receiver a demodulator for 38 kHz,
like the TSOP382xx, whose output is low while it sees the carrier.
"""

from alphabet import rate, voice
from programs import BEGIN

# The sender has two letters, three periods of the carrier or three periods of silence. The table says a letter seven
# times for each bit it gets, which is one unit of the code, 553 us. So a zero is spelled 10, and a one is spelled 1000.
# The receiver has two letters of one unit, low and high. Its table knows that the third unit of a bit decides:
# low is the start of the next bit, so this one was a zero, and high means one.

CARRIER, UNIT = 38_000, 562.5e-6

SENDER = (
    BEGIN
    + """
        say 0           ; no light
next:   in r3
        call leader
        spell 24        ; 16 units of light, 8 of silence
        ldi r1 255
        and r1 r3
        call twice      ; the address
        mov r1 r3
        shr r1 8
        call twice      ; the command
        spell 1         ; the end of the last bit is an edge: one more unit of light
        ldi r0 0
        putl r0
        spell 32        ; 121 units until here, and 78 more make 110 ms
        spell 32
        spell 14
        in r2           ; repeat codes
        mov r2 r2
        br zero next
again:  call leader
        spell 20        ; 16 units of light, 4 of silence
        spell 1
        ldi r0 0
        putl r0
        ldi r1 5
rest:   spell 32
        dbnz r1 rest
        spell 18
        dbnz r2 again
        jmp next
leader: ldi r0 0xff
        ldih r0 0xff
        putl r0
        ldi r0 0
        puth r0
        ret
twice:  mov r0 r1       ; a byte and then the same byte inverted
        not r0 r0
        shl r0 8
        or r1 r0
        ldi r0 1
        putl r0
        ldi r2 16
bit:    mov r0 r1
        shl r0 15
        br zero short
        spell 4         ; 1000
        jmp on
short:  spell 2         ; 10
on:     shr r1 1
        dbnz r2 bit
        ret
"""
)


def sender(pin, clock=60e6):
    letters = [("0", "x"), ("100100100", "x")]
    table = [(0, 1, 1, 7, 1)]                               # takes a bit, and the other rows are six more letters
    for letter in (0, 1):
        table += [(letter, len(table) + k + 1, letter, len(table) + k + 1, 0) for k in range(5)]
        table.append((letter, 0, letter, 0, 0))
    return voice(9, letters, table, rate=rate(3 * CARRIER, clock), track=False, say=(pin, 15))


RECEIVER = (
    BEGIN
    + """
idle:   state 4         ; here only light is a letter
        hunt 1 1
        read 11         ; a leader has 12 units of light and more, a bit has one
        getl r0 pop
        br bad idle
        state 5         ; here only silence is a letter
        hunt 2 1
        read 3
        read 1 raw      ; the fifth unit: light in a repeat code, silence in the others
        getl r0 pop
        br bad wrong
        getl r0 pop
        br bad wrong
        bl 0 again
        ldi r2 WATCH&255
        ldih r2 WATCH>>8
        timer set r2 watch      ; nothing may follow the leader, and then the hunt must not wait for the next code
        state 1
        hunt 1 3        ; the light of the first bit
        read 1
        read 31
        getl r0 pop
        timer set r2    ; the watch is off
        br bad wrong
        read 1          ; the end mark and the silence after it look like one more bit, a one
        getl r1
        geth r3 pop
        br bad wrong
        getl r0 pop
        br bad wrong
        mov r0 r1
        call check
        mov r0 r3
        call check
        ldih r1 0
        shl r3 8
        or r1 r3
        ldi r0 1
        out r0
        out r1
        jmp idle
again:  read 1 raw      ; one unit of light, not more
        getl r0 pop
        br bad wrong
        bnl 1 wrong
        ldi r0 2
        jmp tell
check:  swap r2 r0      ; a byte and its inverse differ in every bit
        xor r2 r0
        not r2 r2
        br zero fits
wrong:  ldi r0 0
tell:   out r0
        jmp idle
fits:   ret
"""
)


def receiver(pin, clock=60e6):
    letters = [("0" * 16, "x"), ("1" * 16, "x")]
    table = [
        (0, 1, 0, 1, 0),        # 0: the light of a bit
        (1, 2, 1, 2, 0),        # 1: the silence after it
        (0, 1, 1, 3, 1),        # 2: light is the next bit already, so this was a zero. Silence: a one
        (1, 0, 1, 0, 0),        # 3: the last silence of a one
        (0, 4, 0, 4, 1),        # 4: only light
        (1, 5, 1, 5, 1),        # 5: only silence
    ]
    return voice(16, letters, table, rate=rate(16 / UNIT, clock), most=6, hear=(pin, 15))


def watch(clock=60e6):
    """6 ms, longer than the rest of the silence after a leader and the first bit."""
    return round(6e-3 * clock / 16)
