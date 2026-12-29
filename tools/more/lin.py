# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""LIN 2.x at 19200 baud. COMMANDER and RESPONDER are two programs. Pins: TXD and RXD of a LIN transceiver.
Commander, host: writes order(identifier, count) and gets the bytes of the answer, or writes order(..., send=True)
and then count words with one byte each. Commander, chip: break, sync, parity of the identifier, check sum.
Responder, host: puts a count and that many bytes anywhere in the data memory and writes the address into the
mailbox. From then on these bytes answer the identifier GIVE. It gets the bytes that come with the identifier TAKE.
Every message to the host begins with a word: 1 good, the bytes follow. 0 the bytes did not come or stopped.
2 a wrong check sum or stop bit. 3 the wire did not follow while the chip was sending. All answers are the chip's work.
Left out: classic check sums (identifiers 60 and 61), sleep. The sync byte is checked but its speed is not measured.
Outside: the transceiver, tested with a delay of up to 6 us.
"""

from alphabet import rate, voice
from programs import BEGIN

# One letter is one bit, eight ticks. A break is heard with the same letters at another tempo: one tick for each
# bit, so eleven low ticks are eleven low bits, and no byte has more than nine.

BAUD = 19200

# Shared by both programs. r1 is the pointer to the bytes, r2 how many, r3 the protected identifier and the sum.
GIVE = """
give:   addi r2 7       ; how many more goes into the bits of r1 that an address does not use
        shl r2 12
        or r1 r2
        wait voice
        ldi r0 0x0f     ; hears only the later half of every bit, so the wire may be late
        cfg r0 56
        say 1           ; one bit of space
byte:   ld r0 r1 +
        add r3 r0
        call send
        ldi r0 0
        ldih r0 0xf0
        add r1 r0
        br negative byte
        call sum
        call send
        jmp given
send:   mov r2 r0
        putl r0
        say 0
        spell 8 x
        say 1
        geth r0 pop     ; what was on the wire
        br bad clash
        shr r0 8
        cmp r0 r2
        br nonzero clash
        ret
clash:  wait voice
        ldi r0 3
        jmp tell
"""

TAKE = """
take:   addi r2 1       ; the check sum
        wait voice
        ldi r0 0xff     ; all ticks count
        cfg r0 56
        timer set r0
more:   ldi r0 SLACK&255
        ldih r0 SLACK>>8
        timer add r0 watch      ; 1.4 times the shortest time, for all bytes up to this one
        call hear
        st r0 r1 +
        add r3 r0
        dbnz r2 more
        timer set r0    ; the watch is off
        call sum
        br nonzero wrong
        ldi r0 1
        out r0
        ldi r1 BUFFER&255
        ldih r1 BUFFER>>8
        ld r2 r1 9      ; the low byte is how many
        ldih r2 0
show:   ld r0 r1 +
        out r0
        dbnz r2 show
        jmp shown
hear:   hunt 1 1
        read 9          ; a byte and its stop bit
        geth r0 pop
        br bad lost
        mov r0 r0
        br negative stop
        jmp lost
stop:   shl r0 1
        shr r0 8
        ret
sum:    ldi r1 2        ; r0 = the check sum of r3: carries come in again at the bottom, then all is inverted
fold:   mov r0 r3
        shr r0 8
        ldih r3 0
        add r3 r0
        dbnz r1 fold
        ldi r0 255
        xor r0 r3
        ret
"""


COMMANDER = (
    BEGIN
    + """
        jmp next
given:  ldi r0 1
        jmp tell
lost:   timer set r0
        bl 7 none
wrong:  ldi r0 2
        jmp tell
none:   ldi r0 0
tell:   out r0
shown:  next: in r3
        ldi r1 BUFFER&255
        ldih r1 BUFFER>>8
        st r3 r1 9
        mov r2 r3
        ldih r2 0
        mov r3 r3
        br negative load
        jmp head
load:   in r0
        st r0 r1 +
        dbnz r2 load
head:   ldi r0 0        ; 14 low bits, 2 high, and 0x55 with its start and stop
        ldih r0 0xc0
        putl r0
        ldi r0 0xaa
        ldih r0 0x02
        puth r0
        spell 26
        shl r3 1
        shr r3 9        ; the identifier
        mov r0 r3
        mov r1 r3
        ldi r2 3
par:    shl r1 2        ; bits 0, 2, 4 come to place 6, and bits 1, 3, 5 to place 7
        xor r0 r1
        dbnz r2 par
        mov r1 r3
        shl r1 5
        ldi r2 0x40
        and r1 r2
        xor r0 r1       ; and bit 1 to place 6
        mov r1 r3
        shl r1 3
        ldi r2 0x80
        and r1 r2
        xor r0 r1       ; and bit 4 to place 7
        xor r0 r2       ; which is inverted
        ldi r1 0xc0
        and r0 r1
        or r3 r0
        wait voice
        ldi r0 0x0f
        cfg r0 56
        mov r0 r3
        call send
        ldi r1 BUFFER&255
        ldih r1 BUFFER>>8
        ld r2 r1 9
        mov r2 r2
        ldih r2 0
        br negative give
"""
    + TAKE
    + GIVE
)

RESPONDER = (
    BEGIN
    + """
        ldi r1 BUFFER&255
        ldih r1 BUFFER>>8
        ldi r0 COUNT
        st r0 r1 9
        in r0           ; where the bytes for GIVE are
        st r0 r1 10
given:  shown: idle: wait voice
        ldi r0 SLOW     ; one tick for each bit, and eleven of them count
        cfg r0 48
        ldi r0 0xff
        ldih r0 7
        cfg r0 56
        hunt 1 0
        wait voice
        ldi r0 FAST
        cfg r0 48
        ldi r0 0xff
        cfg r0 56
broke:  ldi r2 0        ; the host is not told about a wrong header
        hunt 2 1        ; the end of the break
        call hear
        ldi r1 0x55
        cmp r0 r1
        br nonzero idle
        call hear
        ldi r1 BUFFER&255
        ldih r1 BUFFER>>8
        mov r3 r0
        ldi r2 GIVE
        cmp r0 r2
        br zero mine
        ldi r2 TAKE
        cmp r0 r2
        br nonzero idle
        ldi r2 COUNT
"""
    + TAKE
    + """
mine:   br in new
        jmp old
new:    in r0
        st r0 r1 10
old:    ld r1 r1 10
        ld r2 r1 +
"""
    + GIVE
    + """
lost:   timer set r0
        mov r2 r2
        br zero quiet
        bl 7 none
wrong:  ldi r0 2
        jmp tell
none:   ldi r0 0
tell:   out r0
quiet:  bl 0 broke      ; a stop bit that is low may be the beginning of a break
        jmp idle
"""
)


def order(identifier, count, send=False):
    """The first word that the host writes to the commander."""
    return send << 15 | identifier << 8 | count


def bus(txd, rxd, clock=60e6):
    """The letters of both programs."""
    words = voice(
        8, [("0" * 8, "x"), ("1" * 8, "x")], [(0, 0, 1, 0, 1)], rate=rate(8 * BAUD, clock), most=1,
        say=(txd, 15), hear=(rxd, 15), mask=0xFF,
    )  # fmt: skip
    words[0] = 0                # letter 0 is also low in the eight ticks before, for the break
    return words


def names(buffer, clock=60e6, **more):
    """What the programs have to know. For the responder also GIVE, TAKE, both with parity bits, and COUNT."""
    fast = rate(8 * BAUD, clock)
    return {"BUFFER": buffer, "SLACK": round(14 * clock / BAUD / 16), "FAST": fast, "SLOW": round(fast / 8), **more}
