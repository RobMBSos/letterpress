# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""TDM audio, one direction at a time. P0 BCK and P1 frame from master,
P2 data from sender. One or two voices.
Host packs whole frames MSB first. Burst or ring, delayed or left
justified. No converter, system clock output or sample arithmetic.
"""

from alphabet import PLAIN, rate, voice
from programs import BEGIN

BCK = 1_250_000
HALF = 448


def setup(master, tx, slots, width, frames, delayed=True, broken=False, bck=BCK):
    """Return DATA from zero and a list of programs. frames=None runs a ring."""
    size = slots * width
    assert width in (16, 24, 32) and 1 <= slots <= 16 and 64 <= size <= 512
    assert size % 32 == 0 and 256_000 <= bck <= 24_576_000
    ring = frames is None
    if not ring:
        assert frames > 0 and size * frames <= 2 * HALF * 16
    letters = [("0", "x"), ("1", "x")]
    if broken and tx:
        letters.reverse()
    together = master and tx
    follow = not master and not tx
    first = follow and not delayed
    if follow:
        # HUNT requires LRCK high. READ tolerates its one-bit difference
        # on low clocks. DATA still picks the nearer of the two letters.
        letters = [("0", "1"), ("1", "1")]
    data = voice(2 if together else 1, letters, PLAIN, msb=True, track=False, most=int(follow),
                 ticks="rate" if together else "fall" if tx else "rise",
                 rate=rate(2 * bck) if together else 0, tick_pin=0,
                 say=(2 if tx else 15, 15), hear=(15 if tx else 2, 1 if follow else 15))
    count = HALF // 2 if ring else size * frames // 32
    source = "BASE = 0\n" + BEGIN + f"""
        ldi r1 128
        ldi r2 {count & 255}
        ldih r2 {count >> 8}
        ldi r3 0
"""
    # The two rate generators start one clock apart. Thread 0 gives the
    # signal, then starts the clock. Thread 1 starts the data just after.
    if tx:
        if master:
            source += """
        call fill
        in r0
        signal 0
        wait flag 1
""" + ("        say 0 0\n" if delayed else "        say 0\n")
        elif delayed:
            # Put the dummy and first 16 bits in the same command. A
            # one-bit SAY here would leave too little time to queue SPELL.
            source += """
        say 0
        ld r0 r1 +
        mov r3 r0
        shr r0 1
        puth r0
        shl r3 15
        putl r3
        ldi r3 0
        wait pin 1 0
        wait pin 1 1
        spell 17
        ld r0 r1 +
        puth r0
        spell 16
        jmp sent
"""
        else:
            # Pre-drive the MSB. Repeat it on seeing LRCK, then advance
            # on the following fall. No late change during the first high.
            source += """
        call fill
        spell 1
        wait pin 1 0
        wait pin 1 1
"""
        source += """
next:   spell 32
sent:
"""
    else:
        source += "        wait pin 1 0\n"
        if follow:
            source += "        hunt 3 0\n"
        else:
            source += f"        read {1 + int(delayed)}\n"
        source += f"        read {31 if first else 32}\n"
        if master:
            source += "        getl r0 pop\n"
        if first:
            source += """
        read 32
        wait flag 0
        geth r0
        ldi r3 123
        ld r3 r3
        or r0 r3
        ldi r3 0
        jmp store
"""
        source += """
next:   read 32
        geth r0
store:
        st r0 r1 +
        getl r0 pop
        st r0 r1 +
"""
    source += "        dbnz r2 more\n"
    if ring:
        source += f"""
        br out free
        jmp turn
free:   out r3
turn:   ldi r2 {count}
        ldi r0 1
        xor r3 r0
        br nonzero more
        ldi r1 128
"""
    else:
        source += ("        wait voice\n" if tx else "        abort\n") + """
        out r2
        halt
"""
    source += "more:   " + ("call fill\n        " if tx else "") + "jmp next\n"
    if tx:
        source += """
fill:   ld r0 r1 +
        puth r0
        ld r0 r1 +
        putl r0
        ret
"""
    programs = [source]
    if first:
        # HUNT consumed the very first data bit. A second listener keeps
        # that bit as the first letter that fails its LRCK-low test.
        data += [0] * 5 + voice(1, [("0", "0"), ("1", "0")], PLAIN, most=0,
                                track=False, ticks="rise", tick_pin=0, hear=(2, 1))
        programs.append("BASE = 64\n" + BEGIN + """
        wait pin 1 0
        read 32
again:  read 32
        getl r0 pop
        br good again
        stat r0
        shl r0 15
        ldi r1 123
        st r0 r1
        signal 0
        halt
""")
    if master:
        data += [0] * 5 + voice(2, [("01", "0"), ("01", "1"), ("11", "0"), ("00", "0")],
                                PLAIN, rate=rate(2 * bck), track=False, say=(0, 1))
        n = frames or 0
        clock = "BASE = 64\n" + BEGIN + f"""
        say 2
        ldi r0 0
        putl r0
        puth r0
        ldi r2 {n & 255}
        ldih r2 {n >> 8}
""" + ("        wait flag 0\n        signal 1\n" if tx else "        in r1\n") + """
        say 0
frame:  say 1
        spell 31
""" + "        spell 32\n" * (size // 32 - 1)
        if ring:
            clock += "        jmp frame\n"
        else:
            clock += "        dbnz r2 frame\n" + ("        say 0\n" if delayed else "") + """
        say 3
        wait voice
        out r2
        halt
"""
        programs.insert(0 if tx else 1, clock)
    return data, programs


def pack(values, width):
    """Raw unsigned slots including any low zero padding."""
    assert all(0 <= v < 1 << width for v in values)
    bits = "".join(f"{v:0{width}b}" for v in values)
    assert len(bits) % 32 == 0
    return [int(bits[i:i + 16], 2) for i in range(0, len(bits), 16)]


def unpack(words, width):
    bits = "".join(f"{w:016b}" for w in words)
    return [int(bits[i:i + width], 2) for i in range(0, len(bits), width)]
