# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""I2C, UM10204 rev. 7: a controller and a target, one thread each. i2c_host.md tells how a host uses them.

The controller works through a list in data memory: START, bytes to send, bytes to read, a repeated START, and so on, then
STOP. A read, a write, a write and read, and ten bit addresses are only different lists, so the program knows none of them.
A bit is one letter of 16 ticks that begins and ends in the low part of SCL: 7 ticks low, SCL let go until it is really high,
7 ticks high, 2 ticks low. SDA moves only at its ends. A one that is said is also heard. If the wire is low then, another
controller has won, and the chip lets go of both wires before SCL rises again.

The target is a memory of up to 256 registers. It moves with the edges of SCL, so it has no speed of its own.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN

OK, NACK, LOST, STUCK, BUSY = range(5)
CLEAR = 0x8000                  # in place of a list: nine clocks and a STOP

CONTROLLER = (
    BEGIN
    + """
        ldi r0 0xff
        ldih r0 0xff
        puth r0         ; for reading: ones let go of SDA
idle:   in r1           ; the place of the list
        ldi r3 LIMIT&255
        ldih r3 LIMIT>>8
        timer set r3 watch
        mov r1 r1
        br negative clear
        ldi r3 1<<SCL|1<<SDA
        ldi r2 TRIES&255
        ldih r2 TRIES>>8
look:   call both       ; the bus is free if both wires are high now, SCL stays high for tBUF, and both are high then
        br nonzero low
        ldi r0 FREE
        timer set r0
        wait pin SCL 0 timer
        call both
        br zero free
low:    dbnz r2 look
        ldi r2 BUSY
        jmp tell
both:   pins r0
        and r0 r3
        cmp r0 r3
        ret

again:  say 3 x         ; repeated START: SDA high, SCL high
        say 2
        getl r3 pop
        bnl 1 lost      ; SDA stays low: another controller goes on with a zero or with its STOP
        br bad lost
        jmp begin
free:   say 2
begin:  ld r2 r1 +
        ldi r3 LIMIT&255
        ldih r3 LIMIT>>8
        timer set r3 watch
        ldi r3 2        ; hear only ones: a zero on a wire that should be a one is an illegal letter
        wait voice
        cfg r3 58
load:   ld r0 r1 +      ; the byte at [14:7] and a one at [6]. That one is the clock for the acknowledge
calm:   shl r0 1        ; the bit before was a zero, there is nothing to look at
        br negative one
        say 0
        jmp calm
one:    say 1 x
eager:  shl r0 1        ; the bit before was a one. The next one is given first, so that SCL does not wait
        br zero ack
        br negative more
        say 0
        getl r3 pop
        br bad lost
        jmp calm
more:   say 1 x
        getl r3 pop
        br bad lost
        jmp eager
ack:    ldi r3 LIMIT&255
        ldih r3 LIMIT>>8
        getl r0 pop
        br good refuse
        bl 7 stuck
        timer set r3 watch
        dbnz r2 load

        ld r2 r1 +      ; how many bytes to read
        ldi r0 3
        mov r2 r2
        br zero next
        wait voice
        cfg r0 58
fetch:  spell 8 x
        timer set r3 watch
        getl r0 pop
        bl 7 stuck
        st r0 r1 +
        dbnz r2 yes
        say 1 x         ; no acknowledge
        ld r2 r1        ; 0 at the end of the list
        mov r2 r2
        getl r0 pop
        bnl 1 lost      ; SDA is low: another controller reads on
        br nonzero again
        jmp stop        ; r2 is 0: OK
yes:    say 0
        jmp fetch

next:   ld r2 r1
        mov r2 r2
        br nonzero again
        jmp stop
clear:  ldi r2 9
        say 1
        dbnz r2 clear+1
        wait voice
        jmp stop
refuse: ldi r2 NACK
stop:   say 4 x
        shl r2 12
        or r2 r1
        ldi r3 1<<SCL|1<<SDA
        wait pin SCL 1 timer
        wait pin SDA 1 timer    ; if it rises while SCL is high, this was a STOP
        pins r0
        and r0 r3
        cmp r0 r3
        getl r0 pop
        bl 7 stuck
        br zero done
        jmp lost+2      ; another controller held SDA low and goes on with a zero
stuck:  ldi r2 STUCK
        jmp tell
lost:   bl 7 stuck
        abort
        ldi r2 LOST
tell:   shl r2 12
        or r2 r1
done:   out r2
        jmp idle
"""
)

TARGET = (
    BEGIN
    + """
        ldi r3 0xff
        ldih r3 0xff
        ldi r1 0
        call place
idle:   wait break      ; SDA moved while SCL was high
        wait pin SCL 0  ; after a START it falls. After a STOP the next START comes first
        timer set r3
        wait break timer        ; forget the edges until now
        puth r3
        spell 8 x
        ldi r2 OWN&255
        ldih r2 OWN>>8
        ld r2 r2        ; the own address at [15:9]
        getl r0 pop
        br bad idle
        shl r0 8
        xor r0 r2
        br zero write
        shr r0 8
        dbnz r0 idle    ; anything but a one: another address
        say 0

send:   ld r0 r1
        puth r0
        spell 8
        say 1 x         ; let go of SDA and hear the answer
        addi r1 1
        call place
        getl r0 pop
        bl 0 send
        jmp idle

write:  say 0
        spell 8 x
        getl r0 pop
        br bad idle
        say 0
        mov r1 r0
        call place
        spell 8 x
data:   getl r0 pop
        br bad idle
        br out go       ; there is room for the next message
        pin SCL low     ; the host has not read the last one: stretch
        say 0
        ldi r2 19       ; SDA is right 1250 ns before SCL can rise, UM10204 table 11, note 4
settle: dbnz r2 settle
hold:   br out free
        jmp hold
free:   pin SCL release
        jmp keep
go:     say 0
keep:   shl r0 8
        st r0 r1
        mov r2 r1
        ldih r2 0
        or r0 r2
        out r0          ; byte and register
        addi r1 1
        call place
        spell 8 x
        jmp data

place:  ldi r2 MASK
        and r1 r2
        ldih r1 PLACE>>8
        ret
"""
)


def controller_voice(scl, sda, speed, hertz):
    low, stop = "0000000w11111100", "0000000w11111111"
    letters = [(low, "0"), (low, "1"), ("1" * 14 + "00", "1" * 7 + "0" * 9), (stop, "1"), (stop, "0" * 14 + "11")]     # 0, 1, START, repeat, STOP
    # The chip sees its own SCL rise 5 clocks after it let go. With 4 of them taken off no period is too short.
    return voice(16, letters, PLAIN, rate=int(16 / (1 / speed - 4 / hertz) / hertz * 65536), most=1, track=False, drain=(True, True), msb=True,
                 say=(scl, sda), hear=(scl, sda), mask=0x00E00000, mute=(2, 3, 4))  # fmt: skip


def target_voice(scl, sda):
    return voice(2, [("xx", "00"), ("xx", "11")], PLAIN, most=0, track=False, drain=(True, True), msb=True,
                 ticks="both", tick_pin=scl, lag=0, brk=("edge", sda), say=(15, sda), hear=(scl, sda), mask=0x00020000)  # fmt: skip


def controller(scl=0, sda=1, thread=0, base=None, speed=400e3, limit=0.008, patience=0.025, hertz=60e6, broken=False):
    """What to load: [(thread, program, names, {data address: words})]. speed: clocks of SCL in a second, up to 1e6. limit: seconds
    that a byte may take, 0.0087 at most. patience: seconds to wait for a bus that is stuck. broken: SDA rises with SCL, not before."""
    base = 64 * thread if base is None else base
    free = {100e3: 4700, 400e3: 1300}.get(speed, 4700 if speed <= 100e3 else 1300 if speed <= 400e3 else 500)
    words = controller_voice(scl, sda, speed, hertz)
    if broken:
        words[4:8] = voice(16, [("0000000w11111100", "0000000011111111")], PLAIN)[:4]
    names = {"BASE": base, "SCL": scl, "SDA": sda, "LIMIT": int(limit * hertz / 16), "TRIES": min(65535, int(patience * hertz / 28)),
             "FREE": -(-free * hertz // 16e9) + 1, "BUSY": BUSY, "NACK": NACK, "LOST": LOST, "STUCK": STUCK}  # fmt: skip
    return [(thread, CONTROLLER, {k: int(v) for k, v in names.items()}, {base: words})]


def target(address, scl=0, sda=1, thread=1, base=None, place=256, size=256, registers=(), broken=False):
    """The same for the target. place: a multiple of 256, where the registers are, one in a word. size: a power of two up to 256.
    broken: it does not look at the lowest bit of the address that it hears, and takes it as 0. So with an even address of its own it
    answers to the next one too, and with an odd one it answers to none."""
    base = 64 * thread if base is None else base
    names = {"BASE": base, "SCL": scl, "OWN": base + 59, "MASK": size - 1, "PLACE": place}
    program = TARGET.replace("        shl r0 8\n        xor r0 r2\n", "        shr r0 2\n        shl r0 10\n        xor r0 r2\n") if broken else TARGET
    data = [value << 8 for value in registers] + [0] * (size - len(registers))
    return [(thread, program, names, {base: target_voice(scl, sda) + own(address), place: data})]


def own(address):
    """The word at base + 59. The host may change it at any time."""
    return [address << 9]


def order(*parts):
    """A list for the controller. Each part is (address, bytes to send or None, how many to read), and begins with a START.
    An address above 0x7F is a ten bit one, and is given as 0x400 + address."""
    words = []

    def add(send, count):
        words.extend([len(send), *(byte << 7 | 0x40 for byte in send), count, *([0] * count)])

    for address, send, count in parts:
        long = address >= 0x400
        first = (0xF0 | address >> 7 & 6) if long else address << 1
        rest = [address & 255] * long
        if send is not None or long:
            add([first, *rest, *(send or ())], 0)
        if count:
            add([first | 1], count)
    return words + [0]


def answer(word, words, place=0):
    """The word from the mailbox as (code, where). `words` is the list, `place` where it is in data memory. where: (number of the
    START, number of the byte after it) that had no acknowledge or was lost, the address is byte 0. If only the STOP or the repeated
    START was lost, the bytes were all right: after bytes that were sent the number is one more than that of the last byte, after
    bytes that were read it is the last one. None if all went well."""
    code, at = word >> 12 & 7, (word & 1023) - place - 1
    k = start = 0
    while code in (NACK, LOST) and words[k]:
        send = words[k]
        if at <= k + send:
            return code, (start, at - k - 1)
        k += 1 + send
        if at <= k + words[k]:
            return code, (start, send - 1 + max(1, at - k))
        k, start = k + 1 + words[k], start + 1
    return code, None


def received(words, back):
    """The bytes of each reading part, from the list and what it looks like in data memory afterwards."""
    out, k = [], 0
    while words[k]:
        k += 1 + words[k]
        if words[k]:
            out.append([word & 255 for word in back[k + 1 : k + 1 + words[k]]])
        k += 1 + words[k]
    return out
