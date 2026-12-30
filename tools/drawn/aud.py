# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""AUD, the branch trace of Renesas SH microcontrollers (SH7058 manual, section 20), the side that is traced.

Pins: AUDCK, /AUDSYNC and AUDATA0 to 3, all outputs. AUDCK runs at 10 or 15 MHz and never stops.
Host: writes a list of branch destinations into the data memory, each with a pause after it or the place where the
next branch interrupts it, and then one word that starts the list. It gets a status when the list has gone out.
Chip: finds the shortest width for every destination, and puts command, nibbles and idle on the wires without a gap.
Left out: the RAM monitor mode, and clocks other than these two. It takes all four threads.

Three voices speak in step, two wires each. The table carries two bits a clock, one for each wire: it takes the first
one while the wires still have their old levels. Thread 3 makes the three streams, threads 0 to 2 play them.
"""

from alphabet import PLAIN, voice
from programs import BEGIN

VARS = 192                      # START, BLOCKS and COUNT are shared by all threads, the rest belongs to thread 3
STREAMS = 256                   # 64 words for /AUDSYNC, 128 for D1 and D0, 128 for D3 and D2
FREE = 576                      # the host has the data memory from here
NAMES = {"V": VARS, "START": 0, "BLOCKS": 1, "COUNT": 2, "W0": 3, "W1": 4, "W2": 5, "N": 6, "PTR": 7, "LIST": 8, "LEFT": 9,
         "NLO": 10, "NHI": 11, "CTL": 12, "BLO": 13, "BHI": 14, "SLO": 15, "SHI": 16, "S0": STREAMS, "S1": STREAMS + 64}  # fmt: skip


def lane(number, idle, wide, stream):
    """One player. A block is 16 clocks of AUDCK. All players count their blocks, so they leave the idle at the same one."""
    load = lambda reg, word: f"\n        ldi {reg} {word & 255}\n        ldih {reg} {word >> 8}\n"
    rest = load("r0", idle) + "        puth r0\n        putl r0\n" + load("r1", VARS)
    return BEGIN + f"""
        state {7 & idle % 4 if wide else 0}
        ldi r2 0
        {rest}
        wait flag {number}
        {("mov r0 r0" + chr(10)) * (3, 1, 0)[number]}
idle:   spell {32 if wide else 16}
        addi r2 1
        {"" if number else "st r2 r1 COUNT"}
        ld r0 r1 START
        cmp r0 r2
        br nonzero idle
        ld r3 r1 BLOCKS
        {load("r1", stream)}
play:   ld r0 r1 +
        puth r0
        {"ld r0 r1 +" if wide else ""}
        {"putl r0" if wide else ""}
        spell {32 if wide else 16}
        addi r2 1
        dbnz r3 play
        {"" if number else "signal 3"}
        {rest}
        {"" if number else "st r2 r1 COUNT"}
        jmp idle
"""


COMPOSER = """
        ldi r0 255      ; this voice has no pins
        ldih r0 255
        cfg r0 50
        ldi r3 V&255
        ldih r3 V>>8
        ldi r0 0
        st r0 r3 START
        st r0 r3 COUNT
        st r0 r3 BLO    ; the first address is compared with zero
        st r0 r3 BHI
        ldi r0 100
        timer set r0
        wait timer      ; all players wait by now
        signal 0
        signal 1
        signal 2
list:   call rest
        br in take
        jmp list
take:   in r0           ; [15:10] destinations, [9:0] where the first one is
        st r0 r3 PTR
        shr r0 10
        br zero list
        st r0 r3 LIST
        ldi r0 0
        st r0 r3 N
        ld r0 r3 BLO
        st r0 r3 SLO
        ld r0 r3 BHI
        st r0 r3 SHI
entry:  ld r1 r3 PTR
        ld r0 r1 0
        st r0 r3 NLO
        ld r2 r1 2
        st r2 r3 CTL
        ld r1 r1 1
        st r1 r3 NHI
        ld r2 r3 BHI
        xor r1 r2
        br nonzero eight
        ld r2 r3 BLO
        xor r0 r2
        mov r1 r0
        shr r1 8
        br nonzero four
        shr r0 4
        br nonzero two
        ldi r0 0x18     ; sync high, command 8
        ldi r1 1
        jmp width
two:    ldi r0 0x19
        ldi r1 2
        jmp width
four:   ldi r0 0x1a
        ldi r1 4
        jmp width
eight:  ldi r0 0x1b
        ldi r1 8
width:  st r1 r3 LEFT
        call emit
        ld r0 r3 LIST   ; the last one of a list cannot be interrupted
        addi r0 -1
        br zero nibble
        ld r2 r3 CTL
        ldi r0 15
        and r2 r0
        br zero nibble
        ld r0 r3 LEFT
        cmp r2 r0
        br negative short
        jmp nibble
short:  st r2 r3 LEFT   ; fewer nibbles than the width: this address stays incomplete
        ldi r0 0
        ldih r0 128
        st r0 r3 CTL
nibble: ld r0 r3 NLO
        ldi r1 15
        and r0 r1
        call emit
        ld r0 r3 NLO
        ld r1 r3 NHI
        mov r2 r1
        shr r0 4
        shl r2 12
        or r0 r2
        shr r1 4
        st r0 r3 NLO
        st r1 r3 NHI
        ld r0 r3 LEFT
        addi r0 -1
        st r0 r3 LEFT
        br nonzero nibble
        ld r2 r3 CTL
        mov r2 r2
        br negative after
        ld r1 r3 PTR    ; a complete address is the base of the next one
        ld r0 r1 0
        st r0 r3 BLO
        ld r0 r1 1
        st r0 r3 BHI
        shr r2 8
        br zero after
pause:  st r2 r3 LEFT
        ldi r0 0x13
        call emit
        ld r2 r3 LEFT
        addi r2 -1
        br nonzero pause
after:  ld r1 r3 PTR
        addi r1 3
        st r1 r3 PTR
        ld r0 r3 LIST
        addi r0 -1
        st r0 r3 LIST
        br nonzero entry
fill:   ldi r0 0x13     ; idle to the end of the block, at least once
        call emit
        ld r1 r3 N
        ldi r2 15
        and r2 r1
        br nonzero fill
        shr r1 4
        st r1 r3 BLOCKS
        ld r0 r3 COUNT
        addi r0 4
        st r0 r3 START
        wait flag 3
        ldi r2 0
answer: call rest
        br out free
        jmp answer
free:   out r2
        jmp list
full:   ld r0 r3 SLO
        st r0 r3 BLO
        ld r0 r3 SHI
        st r0 r3 BHI
        ldi r2 1
        jmp answer

rest:   ld r0 r3 COUNT  ; the count goes round, and the players must not meet an old start
        addi r0 -2
        st r0 r3 START
        ret

emit:   ld r1 r3 W0     ; one clock of AUDCK: r0 has /AUDSYNC and the nibble
        shl r1 1
        mov r2 r0
        shr r2 4
        or r1 r2
        st r1 r3 W0
        ld r1 r3 W1
        shl r1 2
        ldi r2 3
        and r2 r0
        or r1 r2
        st r1 r3 W1
        ld r1 r3 W2
        shl r1 2
        shl r0 12
        shr r0 14
        or r1 r0
        st r1 r3 W2
        ld r1 r3 N
        mov r2 r1
        shr r2 10
        br nonzero full
        addi r1 1
        st r1 r3 N
        ldi r2 7
        and r2 r1
        br nonzero back
        shr r1 3
        ldi r2 (S1-1)&255
        ldih r2 (S1-1)>>8
        add r2 r1
        ld r0 r3 W1
        st r0 r2
        addi r2 127
        ld r0 r3 W2
        st r0 r2 1
        ldi r2 1
        and r2 r1
        br nonzero back
        shr r1 1
        ldi r2 (S0-1)&255
        ldih r2 (S0-1)>>8
        add r2 r1
        ld r0 r3 W0
        st r0 r2
back:   ret
"""


def branch(address, pause=0, cut=0):
    """The three words of one destination. `pause` is the number of idle clocks after it, 0 to 127. With `cut`, 1 to 7,
    the next branch comes after so many nibbles. If the destination has no more than that, it is sent whole."""
    if not (0 <= address < 1 << 32 and 0 <= pause < 128 and 0 <= cut < 8):
        raise ValueError("32 bits of address, 0 to 127 idle clocks, cut after 1 to 7 nibbles")
    return [address & 0xFFFF, address >> 16, pause << 8 | cut]


def start(address, count):
    """The word that starts a list of 1 to 63 destinations at `address`."""
    return count << 10 | address


def parts(clock=0, sync=1, data=(2, 3, 4, 5), mhz=10, wrong=False):
    """What to load: [(thread, program, names, {data address: words})]. `data` has the pins of AUDATA0 to AUDATA3.
    `wrong` takes an interrupted address as the base of the next one."""
    if mhz not in (10, 15):
        raise ValueError("AUDCK runs at 10 or 15 MHz")
    half = 3 if mhz == 10 else 2                # ticks of one clock of the chip
    # AUDCK rises one or two clocks before the other wires move
    drawing = "110001" if mhz == 10 else "0011"
    clocked = voice(2 * half, [(drawing, "0"), (drawing, "1")], PLAIN, track=False, msb=True, say=(clock, sync))
    pairs = [(str(p >> 1), str(p & 1)) for p in range(4)]
    table = [(p, 4, p, 5, 1) for p in range(4)] + [(2 * a, 2 * a, 2 * a + 1, 2 * a + 1, 1) for a in (0, 1)]
    low, high = (voice(half, pairs, table, track=False, msb=True, say=(data[k + 1], data[k])) for k in (0, 2))
    composer = COMPOSER.replace("ldih r0 128", "ldih r0 0") if wrong else COMPOSER
    # idle: /AUDSYNC high and the code 3
    return [
        (0, lane(0, 0xFFFF, False, STREAMS), {"BASE": 0, **NAMES}, {0: clocked}),
        (1, lane(1, 0xFFFF, True, STREAMS + 64), {"BASE": 64, **NAMES}, {64: low}),
        (2, lane(2, 0x0000, True, STREAMS + 192), {"BASE": 128, **NAMES}, {128: high}),
        (3, composer, NAMES, {}),
    ]
