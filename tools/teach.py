# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Turns the drawing of a line code into what the chip needs to hear it: an alphabet and a program.

    alphabet(drawing)            up to 128 words for data memory 0 to 127, the 59 words of the voice first
    listener(words, crc_bits)    the source of the one thread that listens, for tools/asm.py

`drawing` has: cells in a letter, ticks in a cell, rate (ticks per clock in 1/65536), idle (the level of
rest), zero, one, start and end (each cell 0 or 1), code ("plain": each bit is its letter, "change": a one
is the other letter than the one before), crc_bits and crc (the polynomial, first value zero).

A frame is the start letter, `words` words of 16 bits with the most significant bit first, the check sum
and the end letter. Between frames the wire rests for three letters. The wire is on pin 8.

The listener writes one record after another to data memory from word RECORDS on: the words of the frame,
then 1 if the frame is good and any other number if not, then the wear. It has FRAMES records at most.
A frame is good only if the wire had its start letter, its end letter and the right check sum. Spikes, noise
and a frame that is cut off are never good. A letter may have wrong ticks and still be recognised.
The names BASE, RECORDS, BITS and FRAMES are given to the assembler. It uses one thread and its voice, and
at most 128 words of program with the loader.
"""

import math
from alphabet import distance, voice
from programs import BEGIN

PIN = 8

# Per-tick matched-filter weights in {0, 1, 2}, realised by hearing PIN on both wire A and wire B.
# Each profile keeps 0-weight guard ticks at cell edges and weights interior ticks 2x, giving both
# higher edge-shake immunity and a larger quiet-wire distance margin.
WEIGHTS = {
    4: (0, 1, 2, 1),
    5: (0, 1, 2, 1, 0),
    6: (0, 1, 2, 2, 1, 0),
    8: (0, 1, 1, 2, 2, 1, 1, 0),
}

# Fixed-support peak-shifted weights for cells with an active edge on only one side.
# Keeping the same active tick support avoids phase fighting between zero and one while
# moving the 2x interior peak away from the shaking edge.
SHIFT_RIGHT = {
    5: (0, 1, 1, 2, 0),
    6: (0, 1, 1, 2, 2, 0),
}
SHIFT_LEFT = {
    5: (0, 2, 1, 1, 0),
    6: (0, 2, 2, 1, 1, 0),
}


def _weighted_pair(pattern, cell_weights):
    """Encodes per-cell tick weights {0, 1, 2} into (wire_a, wire_b) drawings using 'x' for omitted ticks."""
    a, b = [], []
    for ch, weights in zip(pattern, cell_weights):
        for w in weights:
            a.append(ch if w >= 1 else "x")
            b.append(ch if w >= 2 else "x")
    return "".join(a), "".join(b)


def _edge_scores(pattern, prev_chars, next_chars):
    """Returns (left, right) edge certainty in {0=none, 1=possible, 2=certain} for each cell."""
    cells = len(pattern)
    scores = []
    for c, ch in enumerate(pattern):
        if c == 0:
            diff = sum(pc != ch for pc in prev_chars)
            left = 2 if diff == len(prev_chars) else (0 if diff == 0 else 1)
        else:
            left = 2 if pattern[c - 1] != ch else 0
        if c == cells - 1:
            diff = sum(nc != ch for nc in next_chars)
            right = 2 if diff == len(next_chars) else (0 if diff == 0 else 1)
        else:
            right = 2 if pattern[c + 1] != ch else 0
        scores.append((left, right))
    return scores


def _safe_thresholds(dt, mids):
    """Computes strict-`<` time thresholds strictly outside the nominal [floor(dt)-1, ceil(dt)+1] band."""
    lo_cap = max(1, math.floor(dt) - 1)
    hi_flr = math.ceil(dt) + 2
    return [
        max(1, min(lo_cap, round(dt * (1.0 + m)))) if m < 0 else max(hi_flr, round(dt * (1.0 + m)) + 1)
        for m in mids
    ]


def alphabet(drawing):
    """Oversamples letters up to 16 ticks, weights interior ticks via both input channels, swaps
    word 58 per phase, and stores a 7-step rate-adaptation table in words 59..76.

    Slots: 0=end, 1=zero, 2=one, 3=idle (or ~end if end==idle), 4..6=start prefixes, 7=start.
    """
    cells, ticks = drawing["cells"], drawing["ticks"]
    max_by_rate = int(65535 * ticks / drawing["rate"])
    new_ticks = max(ticks, min(16 // cells, max_by_rate))
    new_rate = round(drawing["rate"] * new_ticks / ticks)
    length = cells * new_ticks

    base_w = WEIGHTS.get(new_ticks, (0,) + (1,) * max(1, new_ticks - 2) + (0,))
    q = str(drawing["idle"])
    idle_pat = q * cells
    z_pat, o_pat = drawing["zero"], drawing["one"]
    start_pat, end_pat = drawing["start"], drawing["end"]
    inv_end_pat = "".join("1" if c == "0" else "0" for c in end_pat)
    end_is_idle = end_pat == idle_pat
    prefixes = [q * s + start_pat[: cells - s] for s in range(1, cells)]

    prev_data = (z_pat[-1], o_pat[-1])
    next_data = (z_pat[0], o_pat[0])

    def make_data(pat):
        if new_ticks in SHIFT_RIGHT:
            cws = [
                SHIFT_RIGHT[new_ticks] if left > right else (SHIFT_LEFT[new_ticks] if right > left else base_w)
                for left, right in _edge_scores(pat, prev_data, next_data)
            ]
            return _weighted_pair(pat, cws)
        return _weighted_pair(pat, [base_w] * cells)

    make_uni = lambda pat: _weighted_pair(pat, [base_w] * cells)

    z_let, o_let = make_data(z_pat), make_data(o_pat)
    e_let, i_let = make_uni(end_pat), make_uni(idle_pat)

    # Measure against a solid quiet wire; on wide oversampled cells (>=6 ticks), keep a 3-weight
    # safety margin so a wire cut right before the last CRC bit cannot match via edge bleed.
    quiet = (q * length, q * length)
    d0i = distance(z_let, quiet, length, 0xFFFFFFFF)
    d1i = distance(o_let, quiet, length, 0xFFFFFFFF)
    dei = distance(e_let, quiet, length, 0xFFFFFFFF)
    margin = 3 if new_ticks >= 6 else 1
    most = min(15, max(0, min(d0i, d1i) - margin))

    # If end differs from idle by <= most, keep tick 0 of end's first non-idle cell active in idle
    # (slot 3) so a late-shifted end letter cannot score 0 on idle and be stolen.
    if not end_is_idle and dei <= most:
        ia, ib = list(i_let[0]), list(i_let[1])
        ke = next((c for c in range(cells) if end_pat[c] != q), 0)
        ia[ke * new_ticks] = q
        slot3_let = ("".join(ia), "".join(ib))
    else:
        slot3_let = make_uni(inv_end_pat) if end_is_idle else i_let

    s_let = make_uni(start_pat)
    if new_ticks >= 5:
        # On symmetric 0...0 masks, d(t=-1) == d(t=0) == 0 makes HUNT lock 1 tick early.
        # Comparing tick 0 of start's first non-idle cell breaks the tie so HUNT locks on exact center t=0.
        sa, sb = list(s_let[0]), list(s_let[1])
        ks = next((c for c in range(cells) if start_pat[c] != q), 0)
        sa[ks * new_ticks] = start_pat[ks]
        s_let = ("".join(sa), "".join(sb))

    letters = [e_let, z_let, o_let, slot3_let]
    for p in prefixes:
        letters.append(make_uni(p))
    while len(letters) < 7:
        letters.append(i_let)
    letters.append(s_let)

    table = [(1, 0, 2, 0, 1)] if drawing["code"] == "plain" else [(1, 0, 2, 1, 1), (2, 1, 1, 0, 1)]

    idle_slot = 0 if end_is_idle else 3
    w58_hunt = (1 << idle_slot) | (1 << 7) | sum(1 << (4 + k) for k in range(len(prefixes)))
    w58_data = (1 << 1) | (1 << 2)
    # When dei > most, a quiet wire already fails d(end) > most, so idle need not compete during end.
    w58_end = (1 << 0) if (not end_is_idle and dei > most) else ((1 << 0) | (1 << 3))

    words = voice(
        length, letters, table, rate=new_rate, most=most, msb=True,
        hear=(PIN, PIN), poly=drawing["crc"] << 32 - drawing["crc_bits"], mask=0xFFFFFFFF,
    )
    words[58] = w58_hunt

    # 7-step rate adaptation table from 16-letter wall time dt16 (in 16-clock units).
    # Wide ±3% inner dead-band keeps nominal rate under edge shake while covering ±9% clock error.
    dt16 = length * 65536 / new_rate
    offs = (-0.090, -0.062, -0.040, 0.0, 0.040, 0.062, 0.090)
    mids = (-0.076, -0.051, -0.030, 0.030, 0.051, 0.076)
    rates = [max(1, min(65535, round(new_rate / (1.0 + off)))) for off in offs]
    ths = _safe_thresholds(dt16, mids)

    # Data memory 59..76 (indexed from r3=59):
    #   +0..+2: w58_hunt, w58_data, w58_end
    #   +3: scratch t0 / save_r2
    #   63..69: ths[0..5], sentinel 32767
    #   70..76: rates[0..6]
    return words + [w58_hunt, w58_data, w58_end, 0] + ths + [32767] + rates


def listener(words, crc_bits):
    """Switches audible letters per phase and adapts the voice rate from 16-bit elapsed time."""
    lines = [BEGIN, """
        ldi r1 RECORDS&255
        ldih r1 RECORDS>>8
        ldi r2 FRAMES
        ldi r3 59
frame:  crczero
        state 0
        ld r0 r3 0      ; audible set for hunt
        cfg r0 58
        hunt 128 15     ; lock on start (letter 7) when strictly closer than idle and prefixes
        ld r0 r3 1      ; preload data audible set while hunting
        wait voice
        cfg r0 58       ; switch to zero/one only before the first data letter is matched
        read 16 crc
        time r0
        st r0 r3 3      ; save frame start time t0"""]
    if words == 1:
        lines.append("""        read BITS crc
        getl r0 pop
        br bad fail
        st r0 r1 0
        call adapt""")
    else:
        lines.append("""        read 16 crc
        getl r0 pop
        br bad fail
        st r0 r1 0
        call adapt""")
        for w in range(1, words - 1):
            lines.append(f"        read 16 crc\n        getl r0 pop\n        br bad fail\n        st r0 r1 {w}")
        lines.append(f"""        read BITS crc
        getl r0 pop
        br bad fail
        st r0 r1 {words - 1}""")
    lines.append(f"""        ld r3 r3 2      ; preload end audible set while CRC is read
        getl r0 pop     ; CRC finishes, voice is idle
        cfg r3 58       ; switch to end audible set without touching flags
        read 1 raw      ; the end letter
        ldi r3 59
        br bad fail
        br crcbad wrong
        getl r0 pop
        br bad fail
        bnl 0 fail      ; end is letter 0
        ldi r0 1
        jmp done
wrong:  getl r0 pop
        ldi r0 3
        jmp done
fail:   abort
        ldi r0 2
done:   st r0 r1 {words}
        wear r0
        st r0 r1 {words + 1}
        addi r1 {words + 2}
        dbnz r2 frame
        halt
adapt:  time r0
        ld r3 r3 3      ; t0
        sub r0 r3       ; dt = t1 - t0
        ldi r3 59
        st r2 r3 3      ; save r2
        ldi r3 63       ; scan thresholds at 63..68 + sentinel 32767 at 69
scan:   ld r2 r3 +
        cmp r0 r2       ; negative when dt < threshold
        br negative hit
        jmp scan
hit:    ld r0 r3 6      ; rates[i] at 70 + i = (64 + i) + 6
        cfg r0 48
        ldi r3 59
        ld r2 r3 3      ; restore r2
        ret
""")
    return "\n".join(lines)
