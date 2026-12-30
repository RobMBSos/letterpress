# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Siemens SDA 2506-5, an EEPROM of 128 bytes on three wires: the controller. One thread.

Pins: clock out, D (open drain, needs a pull-up), /CE out.
Host: writes an operation with the address, and a data byte if it is not a read. It gets the byte or "done".
Chip: reads, erases and writes, with the word shifted once or twice, and keeps the 15 ms of each erase and write.
Left out: the erase of the whole memory with pin TP. Outside: the pull-up, and 5 V levels.

A bit is a letter of sixteen ticks of 0.8 us: the clock is high from tick 5 to 8, D stays for all of them. A read says
ones, which let go of D, and hears what the memory makes of them 6 us after the clock fell.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN

READ, PROGRAM, PROGRAM_TWICE, ERASE, WRITE = range(5)
DONE, REFUSED = 0x0100, 0xFFFF
WAIT = 24                       # units of 16 clocks around an edge of /CE: 6.4 us

CONTROLLER = (
    BEGIN
    + f"""
        pin CE high
        say 3           ; the clock is low, D is free
        ldi r3 {WAIT}
next:   in r1           ; [15:8] operation, [6:0] address
        mov r2 r1
        shr r2 8
        shl r1 9        ; the address is seven bits, the control bit after it is a zero for a read
        shr r1 9
        mov r2 r2
        br zero fetch
        ldi r0 5
        cmp r2 r0
        br negative known
        ldi r0 255
        ldih r0 255
        jmp reply
known:  ldi r0 128
        or r1 r0
        shl r1 8
        in r0           ; the byte, bit 0 goes first
        shl r0 8
        shr r0 8
        or r1 r0
        putl r1
        spell 16
        ldi r0 {WRITE}
        cmp r2 r0
        br zero zeros
        say 3           ; D high: erase
        wait voice
        pin CE low
        timer set r3
        wait timer
        say 1           ; the start pulse
        call burn
        ldi r0 {ERASE}
        cmp r2 r0
        br zero done
        ldi r0 {PROGRAM_TWICE}
        cmp r2 r0
        br nonzero zeros
        putl r1         ; the memory still has the word, but it may be sent again
        spell 16
zeros:  say 2           ; D low: write the zeros
        wait voice
        pin CE low
        timer set r3
        wait timer
        say 0
        call burn
done:   ldi r0 {DONE & 255}
        ldih r0 {DONE >> 8}
reply:  out r0
        jmp next

fetch:  putl r1
        spell 8
        say 3           ; lets go of D before the memory may drive it
        wait voice
        pin CE low
        timer set r3
        wait timer
        ldi r0 255
        putl r0
        spell 8 x
        geth r0 pop
        shr r0 8
        timer set r3
        wait timer      ; the last bit stays as long as the others
        pin CE high
        timer set r3
        wait timer
        jmp reply

burn:   wait voice
        ldi r0 HALF&255
        ldih r0 HALF>>8
        timer set r0
        wait timer
        timer add r0
        wait timer
        pin CE high     ; D keeps its level
        timer set r3
        wait timer
        ret
"""
)


def request(operation, address):
    """The first word of an operation. All but READ need a second word with the byte."""
    return operation << 8 | address


def parts(clock=0, data=1, enable=2, thread=0, base=None, wrong=False, hertz=60e6):
    """What to load: [(thread, program, names, {data address: words})]. `hertz` is the clock of the chip.
    `wrong` ends every erase and write after 4 ms."""
    base = 64 * thread if base is None else base
    pulse = "0000" + "1111" + "00000000"
    letters = [(pulse, "0"), (pulse, "1"), ("0", "0"), ("0", "1")]
    alphabet = voice(16, letters, PLAIN, rate=rate(1.25e6, hertz), most=0, track=False, drain=(False, True),
                     say=(clock, data), hear=(15, data), mask=1 << 16, mute=(2, 3))  # fmt: skip
    half = round((0.002 if wrong else 0.0075) * hertz / 16)
    return [(thread, CONTROLLER, {"BASE": base, "CE": enable, "HALF": half}, {base: alphabet})]
