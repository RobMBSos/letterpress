# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""HDMI-CEC on one pin of P1 to P7. NODE speaks both roles, because a node listens whenever it does not send.
Host: puts its logical address at BOX + 32 (15 while it has none). To send: the bytes at BOX + 16, then their number
to the mailbox. Answers: 0x101 every block acknowledged (broadcast: nobody rejected it), 0x100 not, 0x102 another
node won the bus. A message for its address or for all comes as the number of bytes and then the bytes.
Chip: waits for a free bus, start bit, end of message, gives and checks acknowledges, and stops when another node
wins. Then it goes on as a listener in the same bit, so the message of the winner is not lost.
Left out: sending again, and the long low pulse that reports a wrong bit. Faulty messages are dropped in silence.
Letters: 11 ticks of 109 us, a bit is two of them, heard 0.8 to 1.2 ms after its falling edge. The start bit is no
drawing alone: a timer ends it when it speaks, and timers measure it when it listens. Outside: 27 kohm to 3.3 V.
"""

from alphabet import rate, voice
from programs import BEGIN

LETTERS = [
    "0" * 11,           # 0: the first half of a zero
    "00011111111",      # 1: the second half, 14 low ticks together, 1.53 ms
    "000000xx111",      # 2: the first half of a one, 0.66 ms low. The wire may rise slowly
    "1" * 11,           # 3: the second half
    "01111111111",      # 4: after 0 0 0 it ends a start bit (3.71 ms), after 0 an acknowledge
    "xxxxxxx1100",      # 5: heard only, a falling edge
    "xxxxx0000xx",      # 6: heard only, 11 ticks later: zero
    "xxxxx1111xx",      # 7: heard only: one
]

NODE = (
    BEGIN
    + """
idle:   ldi r3 6                ; bit times, counted from the last bit: the bus has to be free for 5
rest:   ldi r0 0
        timer set r0            ; no watch
        abort                   ; what the voice still does, after a short pulse for example
        ldi r0 0xe0             ; hears letters 5, 6 and 7
        cfg r0 58
        hunt 32 0               ; a falling edge
tick:   ldi r1 BIT&255
        ldih r1 BIT>>8
        timer set r1
        wait pin PIN 0 timer
        pins r0
        shl r0 15-PIN
        br negative quiet
        ldi r1 SHORT&255        ; somebody pulls: is it a start bit?
        ldih r1 SHORT>>8
        timer set r1
        wait pin PIN 1 timer
        pins r0
        shl r0 15-PIN
        br negative idle        ; too short
        ldi r1 LONG&255
        ldih r1 LONG>>8
        timer set r1
        wait pin PIN 1 timer
        pins r0
        shl r0 15-PIN
        br negative right
        jmp idle                ; too long
right:        ldi r3 BOX&255
        ldih r3 BOX>>8
block:  ldi r1 0
        ldi r2 9                ; a byte and the end of message bit
bit:    ldi r0 WATCH&255
        ldih r0 WATCH>>8
        timer set r0 watch
        hunt 32 0
        read 1
        getl r0 pop
        br bad idle             ; the message was cut
        shl r1 1
        bnl 7 join
        addi r1 1
join:   dbnz r2 bit
        st r1 r3 +
        ldi r2 BOX&255
        ldih r2 BOX>>8
        ld r0 r2                ; the first block has the address
        shl r0 11
        shr r0 12
        ld r2 r2 32
        ldi r1 WATCH&255
        ldih r1 WATCH>>8
        timer set r1 watch
        hunt 32 0               ; the acknowledge bit
        addi r0 -15
        br zero all
        addi r0 15
        cmp r0 r2
        br nonzero idle         ; not for this node
        wait voice
        pins r0
        shl r0 15-PIN
        br negative idle        ; the bit did not come
        say 0 4
        wait pin PIN 1
        abort                   ; the rest of the letter: the next bit may come early
        jmp after
all:    read 1
        getl r0 pop
        br bad idle
        bnl 7 idle              ; somebody rejected it
after:  addi r3 -1
        ld r0 r3 +
        shl r0 15
        br nonzero whole        ; end of message
        mov r0 r3
        shl r0 12
        br zero idle            ; more than 16 blocks
        jmp block
whole:  timer set r0
        ldi r1 BOX&255
        ldih r1 BOX>>8
        sub r3 r1
        out r3
show:   ld r0 r1 +
        shr r0 1
        out r0
        dbnz r3 show
        jmp idle

quiet:  dbnz r3 tick
        ldi r3 1
        br in send
        jmp tick
send:   abort                   ; the hunt
        ldi r0 0x05             ; hears letters 0 and 2, to compare with what it says
        cfg r0 58
        in r3
        addi r3 -1              ; how many follow goes into the bits that an address does not use
        shl r3 12
        ldi r0 (BOX+16)&255
        ldih r0 (BOX+16)>>8
        or r3 r0
        ldi r0 START&255
        ldih r0 START>>8
        timer set r0
        say 0 0 0
        say 4
        wait timer
        abort
more:   ld r1 r3 +
        shl r1 1
        mov r0 r3
        shr r0 12
        br nonzero nine
        addi r1 1               ; end of message
nine:   shl r1 7
        ldi r2 9
each:   br negative one         ; the flag of the last shift
        say 0 1
        shl r1 1                ; what is on the wire comes in at the other end
        jmp over
one:    say 2 x
        say 3
        shl r1 1
        getl r0 pop
        bl 0 beaten
        addi r1 1
over:   dbnz r2 each
        say 2 x                 ; the acknowledge
        say 3
        getl r0 pop
        ldi r1 (BOX+16)&255
        ldih r1 (BOX+16)>>8
        ld r1 r1
        not r1 r1
        shl r1 12
        br zero wide            ; address 15 is a broadcast
        bnl 0 refuse
        jmp went
wide:   bl 0 refuse
went:   mov r0 r3
        shr r0 12
        br zero done
        ldi r0 0
        ldih r0 0xf0
        add r3 r0
        jmp more
done:   ldi r0 1
        jmp tell
refuse: ldi r0 0
tell:   ldih r0 1
        out r0
        ldi r3 7                ; the same node waits longer
        jmp rest
beaten: abort                   ; the rest of the letter
        ldi r0 0xe0
        cfg r0 58
        ldi r0 2
        ldih r0 1
        out r0
        ldi r3 BOX&255
        ldih r3 BOX>>8
        jmp join
"""
)


def node(pin, clock=60e6):
    letters = [(drawing, "x") for drawing in LETTERS]
    return voice(
        11, letters, [(6, 0, 7, 0, 1)], rate=rate(9155, clock), most=0, track=False, drain=(True, False), msb=True,
        say=(pin, 15), hear=(pin, 15), mute=(4,),
    )  # fmt: skip


def names(pin, box, clock=60e6):
    """What the program has to know. `box` is a multiple of 16, and 33 words belong to it."""
    units = {"BIT": 2.4e-3, "WATCH": 2.9e-3, "SHORT": 3.3e-3, "LONG": 0.7e-3, "START": 4.5e-3}
    return {"PIN": pin, "BOX": box, **{name: round(seconds * clock / 16) for name, seconds in units.items()}}
