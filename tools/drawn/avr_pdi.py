# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""AVR XMEGA PDI, P0 data, P1 clock. Separate roles. Programmer thread 0
runs a host-assembled byte script with receive and BREAK tokens. Thread 1
makes its clock. Target thread 0 interprets instructions on a 256 byte
RAM window. No actual flash, fuses, processor reset or JTAG.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN

RX, BREAK, END = 256, 257, 258
KEY = 0x1289AB45CDD888FF


def instruction(name, value=0, size=1, address=0, length=1, mode=0, repeat=1):
    """XMEGA AU fig. 32-14. Return byte and receive tokens, little endian.
    length is address bytes, size data bytes. For repeated ST concatenate
    all the data into value, first byte in the low bits.
    """
    assert 1 <= size <= 4 and 1 <= length <= 4 and repeat >= 1
    opcode = "LDS LD STS ST LDCS REPEAT STCS KEY".split().index(name) << 5
    if name == "KEY":
        return [opcode, *value.to_bytes(8, "little")]
    if name == "REPEAT":
        return [opcode + size - 1, *value.to_bytes(size, "little")]
    if name in ("LDCS", "STCS"):
        assert 0 <= address <= 2
        return [opcode + address, RX if name == "LDCS" else value]
    if name in ("LD", "ST"):
        assert 0 <= mode <= 2
        fields = [opcode + mode * 4 + size - 1]
    else:
        assert repeat == 1
        fields = [opcode + (length - 1) * 4 + size - 1, *address.to_bytes(length, "little")]
    if name in ("LD", "LDS"):
        return fields + [RX] * (size * repeat)
    return fields + list(value.to_bytes(size * repeat, "little"))


def frames(broken):
    # Start, byte, even parity, two stops. Both the sender and the
    # receiver index this alphabet by the eight data bits.
    return [0xC00 | ((bin(b).count("1") & 1) ^ broken) << 9 | b << 1 for b in range(256)]


def programmer(script, broken=False, hz=125_000):
    assert 0 < len(script) <= 703 and all(0 <= b <= BREAK for b in script)
    assert 10_000 <= hz <= 10_000_000
    # The clock says 01. DATA says 00 or 11, and listens only
    # at the rising edge, even if a contender releases at the fall.
    letters = [("00", "x"), ("01", "x"), ("xx", "x"), ("11", "x")]
    clock = voice(2, letters, [(0, 0, 3, 0, 1)], rate=rate(2 * hz), track=False,
                  say=(1, 15), tick_pin=1, mask=2, mute=(1, 2))
    return frames(broken) + list(script) + [END], clock, [PROGRAMMER, CLOCK]


CLOCK = "BASE = 960\n" + BEGIN + """
        say 0
        wait flag 1
tick:   say 1
        br flag2 stop
        jmp tick
stop:   wait voice
        halt
"""


# Enter with clock high. Each bit is set during low and checked on
# high. Return during the last high. r3 survives every call.
WIRE = """
send:   ld r1 r0
        ldi r2 12
        wait pin 1 0
        pin 0 low       ; the start is always low
        jmp sample
bit:    wait pin 1 0
        mov r0 r1
        shl r0 15
        br zero low
        pin 0 high
        jmp sample
low:    pin 0 low
sample: wait pin 1 1
        pins r0
        xor r0 r1
        shl r0 15
        br nonzero clash
        shr r1 1
        dbnz r2 bit
        ret

recv:   read 11
        hunt 1 0
        geth r1 pop
        shr r1 5
        shl r1 1
        br zero sync
        mov r0 r1
        shr r0 1
        ldih r0 0
        ld r2 r0
        cmp r1 r2
        br nonzero invalid
        ret

idle:   wait pin 1 0
        wait pin 1 1
        dbnz r2 idle
        ret
"""


# Both directions use the same voice. Spell two half-bits and compare
# the whole echo. Switch to rising edges to find and read a reply. The
# next HUNT starts while the processor checks parity and the two stops.
PROGRAMMER = "BASE = 960\n" + BEGIN + """
        ldi r0 240
        ldih r0 240
        cfg r0 50
        call falling
        in r0
        say 3
        ldi r2 24
enable: dbnz r2 enable
        signal 1
        ldi r2 16
idle:   wait pin 1 0
        wait pin 1 1
        dbnz r2 idle
        ldi r3 0
        ldih r3 1
next:   ld r0 r3
        mov r1 r0
        shr r1 8
        br nonzero token
        ld r1 r0
        putl r1
        wait pin 1 1
        wait pin 1 0
        spell 12 x
        say 2
sent:   addi r3 1
        ld r2 r3
        addi r2 -128
        addi r2 -128
        geth r0 pop
        shr r0 4
        cmp r0 r1
        br nonzero clash
        addi r2 0
        br zero answer
        jmp next

token:  ldih r0 0
        addi r0 0
        br zero answer
        addi r0 -1
        br nonzero finish
        ldi r1 0
        putl r1
        wait pin 1 1
        wait pin 1 0
        spell 12 x
        say 3 2         ; drive the keeper high before release
        jmp sent

answer: wait voice
        ldi r0 1
        cfg r0 56
        ldi r0 0
        ldih r0 8
        cfg r0 49
        hunt 1 0
        read 11
; The first guard can take 12.8 ms at 10 kHz. Give it a timed
; wait of 32000 ticks, then a second window for the voice.
        ldi r0 0
        ldih r0 125
        timer set r0
        wait pin 0 0 timer
listen: ldi r0 0
        ldih r0 125
        timer set r0 watch
        hunt 1 0
        geth r1 pop
        br bad timeout
        timer set r0
        read 11         ; may be back to back, cancel on a change of direction
        shr r1 5
        mov r0 r1
        ldih r0 0
        ld r2 r0
        shl r1 1
        cmp r1 r2
        br zero save
        ldih r0 1
save:   st r0 r3 +
        ld r1 r3
        addi r1 -128
        addi r1 -128
        br zero listen
        abort
        call falling
        wait pin 1 0
        wait pin 1 1
        jmp next
falling:ldi r0 2
        cfg r0 56
        ldi r0 1
        ldih r0 24
        cfg r0 49
        ret

timeout:ldi r0 2
        jmp report
finish: ldi r0 0
        jmp report
clash:  ldi r0 1
report: signal 2
        out r0
        halt
"""


def target(memory, broken=False, hz=125_000):
    """Data image for address zero and the target program on thread 0."""
    assert len(memory) == 256 and 10_000 <= hz <= 10_000_000
    state = [0] * 64
    state[16:24] = [128, 64, 32, 16, 8, 4, 2, 2]
    state[24:32] = KEY.to_bytes(8, "little")
    receiver = voice(1, [("0", "x"), ("1", "x")], PLAIN, ticks="rise",
                     tick_pin=1, track=False, most=0, hear=(0, 15))
    image = frames(False) + state + receiver
    wire = WIRE
    if broken:
        wire = wire.replace("send:   ld r1 r0", """send:   ld r1 r0
        ldi r2 0
        ldih r2 2
        xor r1 r2""")
    return image + [0] * (512 - len(image)) + list(memory), "BASE = 320\n" + BEGIN + TARGET + wire


# r3 points to DATA 256. Offsets 0..3 pointer, 4..6 control registers,
# 7 extra transfers, 8 bytes left, 9 opcode, 10 cursor, 11 remaining
# address bytes, 13 faults, 14 key comparison, 32..34 saved transfer parameters.
TARGET = """
        ldi r3 0
        ldih r3 1
        ldi r2 16
enable: wait pin 1 0
        wait pin 1 1
        pins r0
        shl r0 15
        br zero reset
        dbnz r2 enable
        hunt 1 0
        jmp fetch
reset:  ldi r2 16
        jmp enable

fetch:  call recv
        st r0 r3 9
        mov r1 r0
        shr r1 5
        addi r1 -4
        br zero control
        shl r1 0
        br negative memory
        addi r1 -1
        br zero repeat
        addi r1 -1
        br zero control
        jmp key
memory: shl r1 15
        br zero direct
        jmp indirect

control:ldi r1 15
        and r1 r0
        add r1 r3
        addi r1 4
        st r1 r3 10
        ldi r1 64
        and r0 r1
        br zero response
        call recv
        ld r1 r3 9
        ld r2 r3 10
        addi r1 -128
        addi r1 -64
        br zero status
        addi r1 -1
        br zero resetreg
        ldi r1 7
        and r0 r1
        jmp setreg
status: shl r0 14
        br zero fetch
        ldi r0 0
        jmp setreg
resetreg:
        addi r0 -89
        br zero asserted
        ldi r0 0
        jmp setreg
asserted:
        ldi r0 1
setreg: st r0 r2
        jmp fetch

key:    ldi r0 0
        st r0 r3 14
keybyte:call recv
        ld r1 r3 14
        mov r2 r1
        ldih r2 1
        ld r2 r2 24
        cmp r0 r2
        br zero match
        ldi r0 1
        st r0 r3 15
match:  addi r1 1
        st r1 r3 14
        addi r1 -8
        br nonzero keybyte
        ld r0 r3 15
        addi r0 0
        br nonzero nokey
        ldi r0 2
        st r0 r3 4
nokey:  ldi r0 0
        st r0 r3 15
        jmp fetch

repeat: ldi r1 3
        and r0 r1
        st r0 r3 11
        call recv
        st r0 r3 7
upper:  ld r0 r3 11
        addi r0 0
        br zero fetch
        addi r0 -1
        st r0 r3 11
        call recv
        addi r0 0
        br zero upper
        jmp invalid

direct: shr r0 2
        ldi r1 3
        and r0 r1
        addi r0 1
        st r0 r3 11
        st r3 r3 10
address:call recv
        ld r1 r3 10
        st r0 r1 +
        st r1 r3 10
        ld r0 r3 11
        addi r0 -1
        st r0 r3 11
        br nonzero address

indirect:
        ld r0 r3 9
        ldi r1 64
        and r0 r1
        br nonzero transfer
response:
        abort
        ld r2 r3 6
        add r2 r3
        ld r2 r2 16
        call idle
        ld r0 r3 9
        ldi r1 128
        and r0 r1
        br zero transfer
        ld r1 r3 10
        ld r0 r1
        call send
        jmp release

transfer:
        ld r0 r3 9
        ldi r1 3
        and r1 r0
        addi r1 1
        st r1 r3 8
        st r1 r3 32     ; restore the size without decoding the opcode again
        ldi r1 44
        and r0 r1
        addi r0 -36
        st r0 r3 33     ; zero for *(ptr++)
        addi r0 -4
        br zero ptr
        ld r0 r3
        ldih r0 2
        jmp cursor
ptr:    mov r0 r3
cursor: st r0 r3 10
        st r0 r3 34     ; restart address for *(ptr) and ptr

byte:   ld r0 r3 9
        shl r0 9
        br negative write
        ld r1 r3 10
        ld r0 r1
        call send
        jmp move
write:  call recv
        ld r1 r3 10
        st r0 r1
move:   ld r1 r3 10
        addi r1 1
        st r1 r3 10
        ld r2 r3 8
        addi r2 -1
        st r2 r3 8
        br nonzero byte
        ld r0 r3 33
        ld r2 r3 7
        addi r2 0
        br zero done
        addi r2 -1
        st r2 r3 7
        ld r2 r3 32
        st r2 r3 8
        addi r0 0
        br zero byte
        ld r1 r3 34
        st r1 r3 10
        jmp byte
done:   addi r0 0
        br nonzero keep
        ldih r1 0
        st r1 r3
keep:   ld r0 r3 9
        shl r0 9
        br negative fetch2
release:wait pin 1 0
        pin 0 release
        hunt 1 0
fetch2: jmp fetch

clash:  wait pin 1 0
        pin 0 release
invalid:abort
        ldi r0 1
        st r0 r3 13
restart:ldi r2 12
zeros:  wait pin 1 0
        wait pin 1 1
        pins r0
        shl r0 15
        br nonzero restart
        dbnz r2 zeros
sync:   abort
        ldi r0 0
        st r0 r3 7
        st r0 r3 15
space:  wait pin 1 0
        wait pin 1 1
        pins r0
        shl r0 15
        br zero space
        hunt 1 0
        jmp fetch
"""
