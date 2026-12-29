# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""USB PD 3.0 SOP on P0 via CC driver and comparator (rest low).
BASE=0, load image(). TX takes header and objects as low nibble first at
128, mailbox in = nibble count. Returns 1 on matching GoodCRC, 0 on error.
RX answers as sink/UFP, returns payload nibble count (at 192), 0 on error.
Chip times preamble, checks its tail and SOP, decodes 4b5b and checks CRC.
Host owns policy, message IDs, duplicates and retry. No cables or resets.
"""

from alphabet import rate, voice
from programs import BEGIN

# USB PD 3.0, table 5-1. Code bit zero is the first bit on CC.
CODES = [30, 9, 20, 21, 10, 11, 14, 15, 18, 19, 22, 23, 26, 27, 28, 29]


def image():
    # State is the last line level. Every bit changes it at the start,
    # and a one changes it back in the middle.
    table = [(1, 1, 2, 0, 1), (0, 0, 3, 1, 1)]
    letters = [("0", "x"), ("1", "x"), ("1111111100000000", "x"), ("0000000011111111", "x"), ("x", "x")]
    m = voice(16, letters, table, rate=rate(4.8e6), most=4, say=(0, 15), hear=(0, 15), mute=(4,))
    m += [0] * (480 - len(m))
    m[64:96] = [CODES.index(k) if k in CODES else 16 if k == 13 else 17 for k in range(32)]
    m[112:128] = CODES
    # Reflected CRC-32, one nibble at a time after the 4b5b lookup.
    for n in range(16):
        v = n
        for _ in range(4):
            v = (v >> 1) ^ (0xEDB88320 if v & 1 else 0)
        m[272 + n], m[288 + n] = v & 65535, v >> 16
    # TIME counts 16 clocks. Here it measures 32 bits of the preamble.
    for elapsed in range(350, 460):
        m[elapsed] = round(65536 * 32 / elapsed)
    return m


CRC = """
init:   ldi r0 255
        ldih r0 255
        ldi r1 98
        st r0 r1
        st r0 r1 1
        ret
update: ldi r2 98
        ld r0 r2
        ld r1 r2 1
        xor r3 r0
        shl r3 12
        shr r3 12
        ldih r3 1
        shr r0 4
        mov r2 r1
        shl r2 12
        or r0 r2
        shr r1 4
        ld r2 r3 16
        xor r0 r2
        ld r2 r3 32
        xor r1 r2
        ldi r2 98
        st r0 r2
        st r1 r2 1
        ret
"""

# Locations 100 and 101 hold the nibble pointer and count. A queued
# command always has a full symbol (five bit times) to get ready.
SAY = """
send:   ldi r2 100
        st r0 r2
        st r1 r2 1
        call init
        ldi r2 0
        ld r0 r2 48
        cfg r0 48
        state 1
        ldi r0 0xaa
        ldih r0 0xaa
        putl r0
        puth r0
        spell 32
        putl r0
        puth r0
        spell 32
        ldi r0 0x18
        ldih r0 0xe3
        putl r0
        ldi r0 8
        puth r0
        spell 20            ; Sync-1 three times, Sync-2
next:   ldi r2 100
        ld r0 r2
        ld r3 r0 +
        st r0 r2
        mov r1 r3
        addi r1 112
        ld r1 r1
        putl r1
        spell 5
        call update
        ld r0 r2 3
        addi r0 -1
        st r0 r2 3
        br nonzero next
        ld r0 r2
        ld r1 r2 1
        not r0
        not r1
        ldi r2 8
tail:   mov r3 r0
        shl r3 12
        shr r3 12
        addi r3 112
        ld r3 r3
        putl r3
        spell 5
        shr r0 4
        mov r3 r1
        shl r3 12
        or r0 r3
        shr r1 4
        dbnz r2 tail
        ldi r0 13
        putl r0
        spell 6             ; EOP, then the edge that ends the packet
        say 0 4             ; hold low then release
        wait voice
"""

HEAR = """
measure: time r0
        ldi r2 24
edge:   wait pin 0 0 timer
        wait pin 0 1 timer
        dbnz r2 edge
        time r1
        sub r1 r0
        ldi r2 350&255
        ldih r2 350>>8
        cmp r1 r2
        br negative bad
        ldi r2 460&255
        ldih r2 460>>8
        cmp r1 r2
        br negative lock
        jmp bad
lock:   ld r1 r1
        cfg r1 48
        state 1
        hunt 2 2            ; the long high of bit 34, counting from zero
        read 29
        read 20
        geth r0
        br bad bad
        getl r1 pop
        ldi r2 0xaa
        ldih r2 0xaa
        cmp r0 r2
        br nonzero bad
        shr r1 3
        shr r2 3
        cmp r1 r2
        br nonzero bad
        read 5
        geth r0
        br bad bad
        getl r1 pop
        ldi r2 0x31
        ldih r2 0x8e
        cmp r0 r2
        br nonzero bad
        shr r1 12
        addi r1 -8
        br nonzero bad
        call init
        ldi r0 192
        ldi r1 100
        st r0 r1
symbol: geth r3 pop
        br bad bad
        shr r3 11
        addi r3 64
        ld r3 r3
        ldi r0 16
        cmp r3 r0
        br zero end
        br negative valid
        jmp bad
valid:  read 5
        ldi r2 100
        ld r1 r2
        st r3 r1 +
        st r1 r2
        ldi r0 5
        ldih r0 1
        cmp r1 r0
        br zero bad
        call update
        jmp symbol
end:    abort
        timer set r0
        ldi r2 98
        ld r0 r2
        ldi r1 0x20e3&255
        ldih r1 0x20e3>>8
        cmp r0 r1
        br nonzero bad
        ld r0 r2 1
        ldi r1 0xbb
        ldih r1 0xde
        cmp r0 r1
        br nonzero bad
        ld r1 r2 2
        addi r1 -100
        addi r1 -100       ; nibbles received, without the CRC
        ldi r2 192
        ld r0 r2 3
        shl r0 3
        addi r0 4
        cmp r0 r1
        br nonzero bad
        ld r3 r2 2
        ldi r0 14
        and r3 r0          ; MessageID, in bits 3 to 1
"""

TX = BEGIN + """
idle:   in r1
        ldi r0 128
""" + SAY + """
        ldi r0 3750&255
        ldih r0 3750>>8
        timer set r0 watch
        wait pin 0 1 timer
""" + HEAR + """
        addi r1 -4
        br nonzero bad
        ld r0 r2
        addi r0 -1
        br nonzero bad
        ld r0 r2 1
        shl r0 15
        br nonzero bad
        ldi r2 128
        ld r0 r2 2
        ldi r1 14
        and r0 r1
        cmp r0 r3
        br nonzero bad
        ldi r0 1
        out r0
        jmp idle
bad:    abort
        timer set r0
        ldi r0 0
        out r0
        jmp idle
""" + CRC


RX = BEGIN + """
idle:   wait pin 0 1
        ldi r3 6000&255
        ldih r3 6000>>8
        timer set r3 watch
""" + HEAR + """
        ldi r0 4
        cmp r1 r0
        br nonzero answer
        ld r0 r2
        addi r0 -1
        br nonzero answer
        ld r0 r2 1
        shl r0 15
        br zero idle         ; never acknowledge a GoodCRC
answer: ldi r0 140
        timer set r0
        ldi r0 104
        st r1 r0 4
        ldi r1 1
        st r1 r0
        ldi r1 0
        st r1 r0 1
        st r3 r0 2
        st r1 r0 3
        ldi r1 4
        wait timer
        jmp send
bad:    abort
        timer set r0
        ldi r0 0
        out r0
        ldi r1 50
quiet:  wait pin 0 0
        timer set r1
        wait pin 0 1 timer
        pins r0
        shl r0 15
        br nonzero quiet
        jmp idle
""" + SAY + """
        ldi r0 104
        ld r1 r0 4
        out r1
        jmp idle
""" + CRC


def nibbles(header, objects):
    """In memory order. The chip supplies the CRC."""
    return [header >> k & 15 for k in range(0, 16, 4)] + [
        word >> k & 15 for word in objects for k in range(0, 32, 4)]
