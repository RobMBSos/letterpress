# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""S/PDIF, 48 kHz stereo, 24 bits. SENDER and RECEIVER are two programs, one pin each.

Both use a ring of 128 stereo frames in the data memory, words 512 to 1023: low 16 bits and high 8 bits of the
left sample, then of the right one. The chip tells the host 0 or 1 when it is through with that half of the ring.
Sender, host: fills the ring and 12 words of channel status, writes any word to start, and keeps ahead.
Sender, chip: preambles, the biphase code, the status bit of every frame, and parity.
Receiver, host: gets the ring with more bits in the high words: 8 to 11 are V, U, C, P as they came, 14 in the right
word says that a block ends here. A frame with 0x2000 in the left high word is a gap: frames were lost there, because
of a damaged code, a wrong parity, or no signal. Receiver, chip: finds the preambles, also of an inverted signal,
decodes, and checks code, parity, and that the right preamble follows, before it gives a sample away.
So the very last frame of a signal is lost. After a fault it needs up to half a millisecond to begin again.
Left out: other sample rates, and channel status that differs between left and right in the sender.
Outside: an RS-422 or coax driver, or the optical parts, and for coax a comparator at the receiver.

Biphase mark is a drawing: a letter is one bit, and the table knows the level before it. Preambles are said and
heard with the same letters, in an order that data never has: a high bit cell, and after it a cell that starts high.
"""

from alphabet import rate, voice
from programs import BEGIN

BIT = 48_000 * 64
LETTERS = ("00", "11", "01", "10")                  # the wire in the two halves of a bit
BIPHASE = [(1, 1, 3, 0, 1), (0, 0, 2, 1, 1)]        # state: the level before
PARITY = 1 << 31
MASK, CALM = 0b0111110001111100, 1                  # of the receiver, which has eight ticks for each half

NOTICE = """
turn:   mov r0 r3       ; after a frame. Half a ring is 256 words
        shl r0 8
        br nonzero on
        mov r0 r3
        shr r0 8
        addi r0 -3      ; 0 or 1, which half is done
        br zero first
        ldih r3 2       ; back to the beginning of the ring
first:  br out free     ; never waits for the host
        ret
free:   out r0
on:     ret
"""

SENDER = (
    BEGIN
    + """
        say 0
        in r0
        ldi r3 0
        ldih r3 2       ; the ring
        ldi r1 STATUS&255
        ldih r1 STATUS>>8
        ld r2 r1        ; the first word of the channel status
        ldi r0 0
        st r0 r1 12     ; the number of the frame
        call next       ; the first left sample waits in the send buffer
left:   ldi r1 STATUS&255
        ldih r1 STATUS>>8
        ld r0 r1 12
        mov r0 r0
        br nonzero middle
        say 1 3 3       ; B, the beginning of a block
        say 0
        jmp sound
middle: say 1 3 0       ; M
        say 3
sound:  crczero
        spell 27 crc
        call next       ; the right sample
        spell 1 sendcrc ; parity
        say 1 3 2       ; W
        say 0
        crczero
        spell 27 crc
        call turn
        shr r2 1        ; the status bit of the next frame
        ldi r1 STATUS&255
        ldih r1 STATUS>>8
        ld r0 r1 12
        addi r0 1
        st r0 r1 12
        shl r0 12
        br nonzero same
        ld r0 r1 12     ; every 16 frames comes the next word, and after 12 words the next block
        shr r0 4
        addi r0 -12
        br nonzero word
        st r0 r1 12
        addi r0 -12
word:   add r1 r0
        ld r2 r1 12
same:   call next
        spell 1 sendcrc
        jmp left
next:   ld r0 r3 +
        putl r0         ; waits until the sample before is on its way
        ld r1 r3 +
        ldih r1 0
        mov r0 r2       ; the status bit goes to place 26
        shl r0 15
        shr r0 5
        or r1 r0
        puth r1
        ret
"""
    + NOTICE
)

RECEIVER = (
    BEGIN
    + """
        ldi r1 STATE&255
        ldih r1 STATE>>8
        ldi r0 BASE&255
        ldih r0 BASE>>8
        st r0 r1 1      ; which alphabet is in use
        ldi r3 0
        ldih r3 2       ; the ring
        jmp find
lost:   timer set r0    ; the watch is off, or the voice would hear nothing
        abort
        shr r3 2        ; the broken frame becomes the gap
        shl r3 2
        ldi r1 STATE&255
        ldih r1 STATE>>8
        st r3 r1
        ld r0 r1 1
        ldi r2 64       ; the other polarity
        xor r0 r2
        st r0 r1 1
        mov r1 r0
        call teach
        ldi r1 STATE&255
        ldih r1 STATE>>8
        ld r3 r1
find:   ldi r0 150      ; 40 us, almost four preambles
        timer set r0 watch
        state 0
        hunt 2 1
        sync 1 3        ; only a preamble has this
        read 1 raw
        read 1 raw
        getl r0 pop
        br bad lost
        timer set r0    ; no watch
        crczero
        read 28 crc
        getl r0 pop     ; the third letter of the preamble
        ldi r0 0
        ldih r0 0x20
        st r0 r3 0
        st r0 r3 1
        st r0 r3 2
        st r0 r3 3
        addi r3 2
        bl 0 startm
        bl 2 fourth     ; W: the right sample still finds a place in the frame of the gap
        bnl 3 lost
        addi r3 2       ; B
        call turn
fourth: getl r0 pop     ; the wrong polarity can look like the first three letters, but not like four
        bnl 0 lost
        jmp loop
startm: addi r3 2
        call turn
        getl r0 pop
        bnl 3 lost
loop:   read 3 raw
        getl r0
        geth r1 pop
        br bad lost
        read 1 raw
        mov r2 r1       ; bits 4 to 31 come down to 0 to 27
        shl r2 12
        shr r0 4
        or r0 r2
        shr r1 4
        br crcbad lost
        crczero
        read 28 crc
        getl r2 pop     ; which preamble comes after this sample
        br bad lost
        mov r2 r3
        shl r2 14       ; negative: this was a right sample
        bl 2 right
        br negative over
        jmp lost
right:  br negative lost
        jmp zero
over:   bl 0 three      ; M
        bnl 3 lost
        ldi r2 0        ; B: the block ends here
        ldih r2 0x40
        or r1 r2
zero:   getl r2 pop     ; the fourth letter of B and W
        bnl 0 lost
        jmp keep
three:  getl r2 pop     ; and of M
        bnl 3 lost
keep:   br bad lost
        st r0 r3 +
        st r1 r3 +
        call turn
        jmp loop
"""
    + NOTICE
)


def sender(pin, clock=60e6):
    letters = [(drawing, "x") for drawing in LETTERS]
    return voice(2, letters, BIPHASE, rate=rate(2 * BIT, clock), track=False, say=(pin, 15), poly=PARITY)


def receiver(pin, inverted=False, clock=60e6):
    """Compares five of the eight ticks in each half of a bit, so edges may move."""
    halves = [f"{a}" * 8 + f"{b}" * 8 for a, b in LETTERS]
    if inverted:
        halves = [h.translate({48: 49, 49: 48}) for h in halves]
    return voice(
        16, [(h, "x") for h in halves], BIPHASE, rate=rate(16 * BIT, clock), most=2, calm=CALM,
        hear=(pin, 15), poly=PARITY, mask=MASK,
    )  # fmt: skip


