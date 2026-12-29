#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Learns an unknown line code by listening to recordings made by the chip.

    ear = learn.Ear()
    while (clocks := ear.wants()) is not None:
        ear.hear(clocks, words)
    drawing = ear.answer()       # drawn-family dict, or None
    real = ear.name()            # real one-wire signal dict, or None
    print(ear.why)

`ear.wants()` asks for 2 to 4096 clocks between two samples. At 60 MHz with
880 words (14,080 samples), 4096 clocks covers about 0.96 s per recording at
68.3 us per sample. Because of that limit, a wire whose pauses last more than
about a second can look silent, and very slow UART rates below roughly 300 baud
cannot fit enough characters inside one recording to be named with certainty.

Pure Python, standard library only. Never guesses when it cannot be sure:
a wrong answer is worse than None.
"""

import zlib

CLOCK_HZ = 60_000_000.0
CLOCK_NS = 1e9 / CLOCK_HZ
MAX_RECORDINGS = 40
MIN_CLOCKS = 2
MAX_CLOCKS = 4096
# (cells, allowed ticks in descending order) from the line-code family.
TICKS_FOR_CELLS = {
    2: (8, 6, 5, 4),
    3: (5, 4),
    4: (4,),
}
# Valid total bit counts L = 16 * words + crc_bits (words 1..4, crc_bits 8/12/16).
VALID_L = (24, 28, 32, 40, 44, 48, 56, 60, 64, 72, 76, 80)


def _make_byte_runs():
    """Precomputed LSB-first run-length table for every byte 0..255."""
    table = []
    for byte in range(256):
        runs = []
        last = byte & 1
        count = 1
        for k in range(1, 8):
            bit = byte >> k & 1
            if bit == last:
                count += 1
            else:
                runs.append((last, count))
                last, count = bit, 1
        runs.append((last, count))
        table.append(tuple(runs))
    return tuple(table)


_BYTE_RUNS = _make_byte_runs()


def _runs_from_words(words):
    """Unpacks 16-bit words (bit 0 of word 0 first) into (level, start, length) runs."""
    if not words:
        return []
    runs = []
    cur_lvl = -1
    cur_start = 0
    cur_len = 0
    pos = 0
    byte_runs = _BYTE_RUNS
    for w in words:
        if w == 0:
            if cur_lvl == 0:
                cur_len += 16
            else:
                if cur_lvl != -1:
                    runs.append((cur_lvl, cur_start, cur_len))
                cur_lvl, cur_start, cur_len = 0, pos, 16
            pos += 16
        elif w == 0xFFFF:
            if cur_lvl == 1:
                cur_len += 16
            else:
                if cur_lvl != -1:
                    runs.append((cur_lvl, cur_start, cur_len))
                cur_lvl, cur_start, cur_len = 1, pos, 16
            pos += 16
        else:
            for b in (w & 0xFF, (w >> 8) & 0xFF):
                for lvl, cnt in byte_runs[b]:
                    if lvl == cur_lvl:
                        cur_len += cnt
                    else:
                        if cur_lvl != -1:
                            runs.append((cur_lvl, cur_start, cur_len))
                        cur_lvl, cur_start, cur_len = lvl, pos, cnt
                    pos += cnt
    if cur_lvl != -1:
        runs.append((cur_lvl, cur_start, cur_len))
    return runs


def _gf2_mod(a, b):
    """Remainder of polynomial a divided by b over GF(2)."""
    db = b.bit_length() - 1
    while a.bit_length() - 1 >= db:
        a ^= b << (a.bit_length() - 1 - db)
    return a


def _gf2_gcd(a, b):
    """Greatest common divisor of polynomials a and b over GF(2)."""
    while b:
        a, b = b, _gf2_mod(a, b)
    return a


def _gf2_gcd_all(vals):
    g = 0
    for v in vals:
        g = _gf2_gcd(g, v)
        if g == 1:
            return 1
    return g


def _gf2_rank(vals):
    """Linear rank over GF(2) of a list of integers."""
    basis = {}
    for v in vals:
        while v:
            msb = v.bit_length() - 1
            if msb in basis:
                v ^= basis[msb]
            else:
                basis[msb] = v
                break
    return len(basis)


def _ols(xs, ys):
    """Ordinary least squares fit y = a + b * x. Returns (a, b)."""
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    num = 0.0
    den = 0.0
    for x, y in zip(xs, ys):
        dx = x - mx
        num += dx * (y - my)
        den += dx * dx
    if den <= 0.0:
        return my, 0.0
    b = num / den
    a = my - b * mx
    return a, b


def _median(vals):
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def _fit_frame(edges, cell_init):
    """Maps frame edges to integer cell indices and fits (t0, cell_clocks, ks, max_err)."""
    m = len(edges) - 1
    if m < 2:
        return None
    c_cur = cell_init
    ks = [0]
    t_grid = edges[0]
    refit_at = (10, 20, 40, 80, 160)
    for j in range(1, m + 1):
        dk = round((edges[j] - t_grid) / c_cur)
        if dk < 1:
            dk = 1
        kj = ks[-1] + dk
        ks.append(kj)
        pred = t_grid + dk * c_cur
        t_grid = pred + 0.35 * (edges[j] - pred)
        if j in refit_at or j == m:
            t0_c, c_c = _ols(ks, edges[: j + 1])
            if c_c > 0.0 and abs(c_c - cell_init) < 0.15 * cell_init:
                c_cur = c_c
                t_grid = t0_c + kj * c_cur
    t0_f, c_f = _ols(ks, edges)
    if c_f <= 0.0 or abs(c_f - cell_init) > 0.15 * cell_init:
        return None
    k2 = [round((t - t0_f) / c_f) for t in edges]
    k0 = k2[0]
    if k0:
        k2 = [x - k0 for x in k2]
    for j in range(1, len(k2)):
        if k2[j] <= k2[j - 1]:
            return None
    t0_f, c_f = _ols(k2, edges)
    if c_f <= 0.0:
        return None
    max_err = max(abs(t - (t0_f + kj * c_f)) for kj, t in zip(k2, edges)) / c_f
    return t0_f, c_f, k2, max_err


def _snap_frame(edges, c_global):
    """Snaps frame edges to a known global cell duration. Returns (t0, ks, max_err) or None."""
    fit = _fit_frame(edges, c_global)
    if fit is None:
        return None
    _, _, ks, _ = fit
    n = len(edges)
    t0 = sum(t - kj * c_global for kj, t in zip(ks, edges)) / n
    k2 = [round((t - t0) / c_global) for t in edges]
    k0 = k2[0]
    if k0:
        k2 = [x - k0 for x in k2]
    for j in range(1, n):
        if k2[j] <= k2[j - 1]:
            return None
    t0 = sum(t - kj * c_global for kj, t in zip(k2, edges)) / n
    max_err = max(abs(t - (t0 + kj * c_global)) for kj, t in zip(k2, edges)) / c_global
    return t0, k2, max_err


def _choose_ticks(cells, cell_clocks):
    """Picks the largest valid tick count per cell for the family, or None if out of range."""
    if cells * cell_clocks < 23.5:
        return None
    for ticks in TICKS_FOR_CELLS[cells]:
        cpt = cell_clocks / ticks
        if 2.45 <= cpt <= 25.5:
            return ticks
    return None


def _power_of_two_clocks(unit_clocks, min_samples=8.0, max_clocks=32):
    """Largest power of two (at least 2) that keeps at least min_samples samples per unit."""
    target = unit_clocks / min_samples
    if target < 2.0:
        return 2
    clocks = 2
    while clocks * 2 <= target and clocks * 2 <= max_clocks:
        clocks *= 2
    return clocks


def _crc_for_length(length):
    """Returns (words, crc_bits) for a valid frame bit length L, or None."""
    rem = length % 16
    if rem == 8:
        crc_bits = 8
    elif rem == 12:
        crc_bits = 12
    elif rem == 0:
        crc_bits = 16
    else:
        return None
    words = (length - crc_bits) // 16
    if not 1 <= words <= 4:
        return None
    return words, crc_bits


def _has_edge(pattern):
    return "01" in pattern or "10" in pattern


def _start_ok(start, quiet):
    cells = len(start)
    if start[0] == quiet:
        return False
    return all(quiet * s + start[: cells - s] != start for s in range(1, cells))


def _end_ok(end, start, quiet):
    cells = len(end)
    if end[-1] != quiet:
        return False
    return all(end[s:] + quiet * s != start for s in range(1, cells))


def _find_crc(vals, errs, crc_bits, min_distinct):
    """Finds the unique odd degree-crc_bits CRC polynomial dividing vals.

    Returns ("exact", poly, passed_count), ("more", deg, len(vals)), or ("none", 0, 0).
    """
    if len(vals) < min_distinct:
        return "more", 0, len(vals)
    g = _gf2_gcd_all(vals)
    if g == 0:
        return "none", 0, 0
    deg = g.bit_length() - 1
    if deg == crc_bits and (g & 1) == 1:
        if len(set(vals)) < min_distinct:
            return "more", deg, len(vals)
        return "exact", g ^ (1 << crc_bits), len(vals)
    if deg > crc_bits:
        return "more", deg, len(vals)

    # Safety net: if 1 frame out of >= 20 had a decoding error, check the cleanest frames.
    if len(vals) >= 20:
        order = sorted(range(len(vals)), key=lambda i: errs[i])
        top = [vals[i] for i in order[:12]]
        seen = set()
        for i in range(min(8, len(top))):
            for j in range(i + 1, min(10, len(top))):
                for k in range(j + 1, min(12, len(top))):
                    cand = _gf2_gcd(_gf2_gcd(top[i], top[j]), top[k])
                    if cand in seen:
                        continue
                    seen.add(cand)
                    if cand.bit_length() - 1 == crc_bits and (cand & 1) == 1:
                        good = [v for v in vals if _gf2_mod(v, cand) == 0]
                        if (
                            len(good) >= len(vals) - 1
                            and len(good) / len(vals) >= 0.96
                            and len(set(good)) >= min_distinct
                        ):
                            return "exact", cand ^ (1 << crc_bits), len(good)
    return "none", deg, 0


# ---- Real one-wire signal helpers ---------------------------------------------------------------

def _level_at_runs(runs, clocks, t_clk):
    """Level of a recording at time t_clk (in clocks) via binary search over runs."""
    target = t_clk / clocks
    lo, hi = 0, len(runs) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if runs[mid][1] <= target:
            lo = mid
        else:
            hi = mid - 1
    return runs[lo][0]


def _next_falling_edge(runs, clocks, start_idx, after_clk):
    """Finds the first falling edge (1 -> 0) at or after after_clk. Returns (run_idx, t_clk) or None."""
    n = len(runs)
    i = start_idx
    while i < n:
        lvl, start, _ = runs[i]
        t_edge = (start - 0.5) * clocks
        if lvl == 0 and i > 0 and t_edge >= after_clk:
            return i, t_edge
        i += 1
    return None


def _bits_to_bytes_lsb(bits):
    n = len(bits) - len(bits) % 8
    out = bytearray(n // 8)
    for i in range(0, n, 8):
        v = 0
        for k in range(8):
            if bits[i + k]:
                v |= 1 << k
        out[i // 8] = v
    return bytes(out)


def _decode_manchester_burst(runs, clocks, start_i, end_i):
    """Attempts to lock a 10BASE-T half-bit grid (~3.0 clocks) onto runs[start_i:end_i+1].

    Returns (t_half, halves, bit_phase, start_lvl) or None.
    """
    if end_i + 1 >= len(runs):
        return None
    # Include the closing edge runs[end_i + 1] so the last active run is preserved.
    edges = [(runs[j][1] - 0.5) * clocks for j in range(start_i, end_i + 2)]
    if len(edges) < 30:
        return None
    # Check interior runs are all short (1 or 2 half-bits, <= 10 clocks).
    # Real 10BASE-T at clocks=2 produces abundant 2-clock and 6-clock runs; a 4-clock square wave does not.
    durs = [edges[j] - edges[j - 1] for j in range(1, len(edges))]
    if max(durs) > 10.5 or sum(d <= 8.5 for d in durs) < 0.98 * len(durs):
        return None
    if sum(d <= 2.5 for d in durs) < 0.05 * len(durs) or sum(d >= 5.5 for d in durs) < 0.05 * len(durs):
        return None

    start_lvl = runs[start_i][0]
    probe = edges[: min(120, len(edges))]
    t_ref = probe[0]
    best_cand = None
    for th_try in (2.997, 3.0, 3.003):
        for s in range(12):
            t0 = t_ref + s * 0.25
            ks = [0]
            t_cur = t0 + round((probe[0] - t0) / th_try) * th_try
            p_repairs = 0
            ok_probe = True
            for j in range(1, len(probe)):
                dk = round((probe[j] - t_cur) / th_try)
                if dk == 0 and len(ks) >= 2 and (ks[-1] - ks[-2]) == 2:
                    ks[-1] -= 1
                    t_cur -= th_try
                    dk = 1
                    p_repairs += 1
                elif dk == 3 and len(ks) >= 2 and (ks[-1] - ks[-2]) == 1:
                    ks[-1] += 1
                    t_cur += th_try
                    dk = 2
                    p_repairs += 1
                if dk not in (1, 2):
                    ok_probe = False
                    break
                ks.append(ks[-1] + dk)
                t_cur += dk * th_try
            if not ok_probe or p_repairs > 4:
                continue
            dks = [ks[j] - ks[j - 1] for j in range(1, len(ks))]
            halves = []
            lvl = start_lvl
            for d in dks:
                halves.extend((lvl,) * d)
                lvl ^= 1
            phases = [
                ph
                for ph in (0, 1)
                if all(halves[ph + 2 * m] != halves[ph + 2 * m + 1] for m in range((len(halves) - ph) // 2))
            ]
            if len(phases) != 1:
                continue
            t0_f, th_f = _ols(ks, probe)
            if not (2.94 <= th_f <= 3.06):
                continue
            res = [t - (t0_f + k * th_f) for k, t in zip(ks, probe)]
            span = max(res) - min(res)
            t0_mid = t0_f + 0.5 * (min(res) + max(res))
            score = (p_repairs, span)
            if best_cand is None or score < best_cand[0]:
                best_cand = (score, t0_mid, th_try)
    if best_cand is None:
        return None

    _, t0, th = best_cand
    ks = [0]
    k_ref = round((edges[0] - t0) / th)
    t_cur = t0 + k_ref * th
    repairs = 0
    for j in range(1, len(edges)):
        dk = round((edges[j] - t_cur) / th)
        if dk == 0 and len(ks) >= 2 and (ks[-1] - ks[-2]) == 2:
            ks[-1] -= 1
            t_cur -= th
            dk = 1
            repairs += 1
        elif dk == 3 and len(ks) >= 2 and (ks[-1] - ks[-2]) == 1:
            ks[-1] += 1
            t_cur += th
            dk = 2
            repairs += 1
        if dk not in (1, 2):
            return None
        ks.append(ks[-1] + dk)
        t_cur += dk * th
        if j % 50 == 0 and j >= 100:
            w0 = max(0, j - 200)
            res = [edges[i] - (t_cur - (ks[j] - ks[i]) * th) for i in range(w0, j + 1)]
            t_cur += 0.5 * (min(res) + max(res))
            if j >= 400:
                _, th_all = _ols(ks[: j + 1], edges[: j + 1])
                if 2.994 <= th_all <= 3.006:
                    th = th_all

    if repairs > 0.04 * len(edges):
        return None
    _, th_final = _ols(ks, edges)
    if not (2.94 <= th_final <= 3.06):
        return None

    dks = [ks[j] - ks[j - 1] for j in range(1, len(ks))]
    # Reject plain square waves (all 1s or all 2s).
    n1 = sum(d == 1 for d in dks)
    n2 = len(dks) - n1
    if n1 < 3 or n2 < 3:
        return None

    halves = []
    lvl = start_lvl
    for d in dks:
        halves.extend((lvl,) * d)
        lvl ^= 1

    valid_phases = []
    for phase in (0, 1):
        nbits = (len(halves) - phase) // 2
        if nbits < 20:
            continue
        ok = True
        for m in range(nbits):
            if halves[phase + 2 * m] == halves[phase + 2 * m + 1]:
                ok = False
                break
        if ok:
            valid_phases.append(phase)
    if len(valid_phases) != 1:
        return None
    bit_phase = valid_phases[0]
    # Reject purely periodic waves by checking 8-bit pattern diversity in the decoded bits.
    nbits = (len(halves) - bit_phase) // 2
    bits = [halves[bit_phase + 2 * m + 1] for m in range(nbits)]
    if nbits >= 64:
        pats = {tuple(bits[k : k + 8]) for k in range(0, nbits - 8, 4)}
        if len(pats) < 4:
            return None
    return th_final, halves, bit_phase, start_lvl


def _check_ethernet_frame(halves, bit_phase, has_tail_idle):
    """Checks for IEEE 802.3 preamble + SFD + CRC-32 in either polarity.

    Returns ("crc", polarity, nbits) or ("sfd", polarity, nbits) or None.
    """
    sfd_hit = None
    for polarity, one_end in (("standard", 1), ("inverted", 0)):
        base = list(halves[bit_phase:])
        seqs = [base]
        if has_tail_idle:
            if len(base) % 2 == 1:
                seqs = [base + [1 - base[-1]], base[:-1]]
            else:
                seqs = [base, base[:-2]]
        for seq in seqs:
            nbits = len(seq) // 2
            if nbits < 30:
                continue
            bits = [1 if seq[2 * m + 1] == one_end else 0 for m in range(nbits)]
            for idx in range(10, min(nbits - 1, 100)):
                if bits[idx] == 1 and bits[idx - 1] == 1:
                    alt = 0
                    k = idx - 1
                    while k >= 1 and bits[k - 1] == (1 - bits[k]):
                        alt += 1
                        k -= 1
                    if alt >= 10:
                        body_bits = bits[idx + 1 :]
                        if has_tail_idle and len(body_bits) >= 64 * 8 and len(body_bits) % 8 == 0:
                            body = _bits_to_bytes_lsb(body_bits)
                            if zlib.crc32(body[:-4]).to_bytes(4, "little") == body[-4:]:
                                return "crc", polarity, nbits
                        if sfd_hit is None and alt >= 16:
                            sfd_hit = ("sfd", polarity, nbits)
    return sfd_hit


def _cluster_two(vals):
    """Splits a 1D list into two clusters via iterative 2-means. Returns (c_lo, c_hi, lo_vals, hi_vals)."""
    lo, hi = min(vals), max(vals)
    c0 = lo + 0.25 * (hi - lo)
    c1 = lo + 0.75 * (hi - lo)
    for _ in range(8):
        g0 = [v for v in vals if abs(v - c0) <= abs(v - c1)]
        g1 = [v for v in vals if abs(v - c0) > abs(v - c1)]
        if not g0 or not g1:
            return c0, c1, g0, g1
        c0 = sum(g0) / len(g0)
        c1 = sum(g1) / len(g1)
    if c0 > c1:
        c0, c1, g0, g1 = c1, c0, g1, g0
    return c0, c1, g0, g1


class Ear:
    """Listens to chip recordings of an unknown wire and works out its line code."""

    def __init__(self):
        self._recs = []          # list of (clocks, nsamples, runs)
        self._next_clocks = 2
        self._done = False
        self._drawing = None
        self._named = None
        self.why = "no recordings yet"
        self._silent_probes = [16, 128, 1024, 4096]
        self._cell_hint = None
        self._no_rest_recs = 0
        self._failed_frame_recs = 0
        self._drawn_alive = True
        self._drawn_why = "the wire does not fit any protocol in the family"
        self._real_recs = 0
        self._real_partial = None
        self._eth_cache = {}

    def wants(self):
        """Clocks between two samples (2 to 4096) for the next recording, or None when finished."""
        if self._done or len(self._recs) >= MAX_RECORDINGS:
            return None
        return max(MIN_CLOCKS, min(MAX_CLOCKS, int(self._next_clocks)))

    def hear(self, clocks, words):
        """Takes one recording: `clocks` between samples, `words` of 16 samples each."""
        runs = _runs_from_words(words)
        nsamples = len(words) * 16
        self._recs.append((clocks, nsamples, runs))
        self._analyse()

    def answer(self):
        """The learned drawn-family dict, or None when the ear is not sure."""
        return dict(self._drawing) if self._drawing is not None else None

    def name(self):
        """For real one-wire signals: dict with name, measured numbers and unknown list, or None."""
        if self._named is None:
            return None
        return {
            "name": self._named["name"],
            "measured": dict(self._named["measured"]),
            "unknown": list(self._named["unknown"]),
        }

    # ---- Main analysis dispatcher ---------------------------------------------------------------

    def _analyse(self):
        total_edges = sum(max(0, len(runs) - 1) for _, _, runs in self._recs)
        if total_edges == 0:
            if self._silent_probes and len(self._recs) < MAX_RECORDINGS:
                self._next_clocks = self._silent_probes.pop(0)
                self.why = "the wire has not moved yet"
            else:
                self._done = True
                self.why = "the wire never moved"
            return

        # Gather interior runs in clocks from all recordings that have edges.
        interior = []
        for clocks, _, runs in self._recs:
            for lvl, _, length in runs[1:-1]:
                interior.append((lvl, length * clocks, clocks))

        if len(interior) < 4:
            if len(self._recs) >= 8:
                self._done = True
                self.why = "too few edges on the wire"
            else:
                # Step up quickly so slow real signals (9600 UART, NEC IR) come into view.
                self._next_clocks = min(max(self._next_clocks * 8, 16), 2048)
                self.why = "waiting for more edges"
            return

        # If edges were first seen only at very coarse clocks (after a silent pause), zoom in once.
        finest_with_edges = min(c for c, _, r in self._recs if len(r) > 2)
        min_raw_len = min(length for c, _, r in self._recs if c == finest_with_edges for _, _, length in r[1:-1])
        if finest_with_edges > 2 and min_raw_len <= 4 and len(self._recs) < 10:
            self._next_clocks = max(2, finest_with_edges // 8)
            self.why = "zooming in on the pulses"
            return

        if self._drawn_alive:
            handled = self._analyse_drawn(interior)
            if handled:
                return

        # Drawn family ruled out; try real one-wire signals.
        self._analyse_real(interior)

    # ---- Part 1: drawn.py family ----------------------------------------------------------------

    def _analyse_drawn(self, interior):
        """Runs the drawn-family learner. Returns True if done or still working on drawn family."""
        durs = sorted(dur for _, dur, _ in interior)
        fine_durs = sorted(dur for _, dur, c in interior if c == 2)
        if fine_durs and len(fine_durs) >= 30:
            p5 = fine_durs[max(0, len(fine_durs) // 20)]
            if p5 < 6.0:
                self._drawn_alive = False
                self._drawn_why = "transitions are faster than any protocol in the family"
                return False

        cands = self._candidate_cells(durs)
        if not cands:
            # If durations are already well above drawn's max cell (205 clocks), move to real signals.
            if durs[0] > 260.0 or len(self._recs) >= 4:
                self._drawn_alive = False
                self._drawn_why = "run lengths are outside the family rate range"
                return False
            self._next_clocks = 2
            self.why = "measuring run lengths"
            return True

        if self._cell_hint is None:
            self._cell_hint = cands[0]

        need_more = False
        need_rests = True
        viable_frames = -1
        viable_hint = None
        failed_frames = 0
        saw_ambiguous = None
        min_distinct = 12 if len(self._recs) < MAX_RECORDINGS else 6

        for c_est in cands:
            status, payload = self._try_cell_duration(c_est, min_distinct)
            if status == "found":
                self._drawing, self.why = payload
                self._done = True
                return True
            if status == "ambiguous":
                saw_ambiguous = payload
            elif status == "more":
                need_more = True
                need_rests = False
                if payload > viable_frames:
                    viable_frames = payload
                    viable_hint = c_est
            elif status == "few_frames":
                need_rests = False
                if payload > viable_frames:
                    viable_frames = payload
                    viable_hint = c_est
            elif status == "frames_no_fit":
                need_rests = False
                failed_frames = max(failed_frames, payload)

        if viable_hint is not None:
            self._cell_hint = viable_hint

        if saw_ambiguous is not None:
            self._done = True
            self._drawing = None
            self.why = saw_ambiguous
            return True

        if len(self._recs) >= MAX_RECORDINGS:
            self._done = True
            self._drawing = None
            if need_rests:
                self.why = "no inter-frame rests found on the wire"
            elif viable_frames >= 0 and viable_frames < 6:
                self.why = "too few complete frames to be sure"
            else:
                self.why = "the wire does not fit any protocol in the family"
            return True

        if need_rests:
            self._no_rest_recs += 1
            longest_win = max(ns * c for c, ns, _ in self._recs)
            max_possible_frame = min(36_000.0, 360.0 * self._cell_hint)
            if longest_win >= 2.5 * max_possible_frame and self._no_rest_recs >= 2:
                self._drawn_alive = False
                self._drawn_why = "no inter-frame rests found (looks like a steady wave or unframed signal)"
                return False
            target = _power_of_two_clocks(self._cell_hint, min_samples=7.0, max_clocks=32)
            if target <= self._next_clocks and self._cell_hint / (self._next_clocks * 2) >= 4.0:
                target = min(self._next_clocks * 2, 32)
            self._next_clocks = max(2, target)
            self.why = "looking for inter-frame rests"
            return True

        if need_more or viable_frames >= 0:
            longest_win = max(ns * c for c, ns, _ in self._recs)
            max_possible_frame = min(36_000.0, 360.0 * self._cell_hint)
            if viable_frames == 0 and longest_win >= 2.5 * max_possible_frame and len(self._recs) >= 4:
                self._drawn_alive = False
                self._drawn_why = "no complete frames fit the family"
                return False
            target = _power_of_two_clocks(self._cell_hint, min_samples=7.0, max_clocks=32)
            last_c, _, _ = self._recs[-1]
            if viable_frames == 0 and self._cell_hint / (last_c * 2) >= 5.0:
                target = max(target, min(last_c * 2, 32))
            self._next_clocks = target
            self.why = "collecting more frames to confirm the check sum"
            return True

        self._failed_frame_recs += 1
        if failed_frames >= 24 or (failed_frames >= 12 and self._failed_frame_recs >= 3) or self._failed_frame_recs >= 6:
            self._drawn_alive = False
            self._drawn_why = "the wire does not fit any protocol in the family"
            return False
        self._next_clocks = _power_of_two_clocks(self._cell_hint, min_samples=7.0, max_clocks=32)
        self.why = "checking more frames"
        return True

    def _candidate_cells(self, durs):
        """Estimates candidate cell durations in clocks from sorted interior run durations."""
        d_min = durs[0]
        c1 = [d for d in durs if d <= 1.55 * d_min]
        u = sum(c1) / len(c1)
        c1 = [d for d in durs if 0.65 * u <= d <= 1.45 * u]
        if c1:
            u = sum(c1) / len(c1)
        out = []
        if 9.0 <= u <= 205.0:
            out.append(u)
        if 9.0 <= u / 2.0 <= 105.0:
            out.append(u / 2.0)
        if len(durs) >= 20:
            d_p5 = durs[len(durs) // 20]
            if d_p5 > 1.55 * d_min:
                c2 = [d for d in durs if 0.65 * d_p5 <= d <= 1.45 * d_p5]
                if c2:
                    u2 = sum(c2) / len(c2)
                    if 9.0 <= u2 <= 205.0 and all(abs(u2 - x) > 0.1 * x for x in out):
                        out.append(u2)
        return out

    def _find_idle(self, c_est):
        """Determines idle level (0 or 1) from long runs (>= 7.5 cells), or None."""
        max_lvl = [0.0, 0.0]
        for clocks, _, runs in self._recs:
            for lvl, _, length in runs:
                dur = length * clocks
                if dur > max_lvl[lvl]:
                    max_lvl[lvl] = dur
        thresh = 7.5 * c_est
        other_cap = 8.0 * c_est
        if max_lvl[0] >= thresh and max_lvl[1] < other_cap and max_lvl[0] > 1.3 * max_lvl[1]:
            return 0
        if max_lvl[1] >= thresh and max_lvl[0] < other_cap and max_lvl[1] > 1.3 * max_lvl[0]:
            return 1
        return None

    def _extract_frames(self, c_est, idle):
        """Extracts complete frames between idle rests and fits their global cell duration."""
        rest_thresh = 7.0 * c_est
        raw_frames = []
        rejected_span = 0
        for clocks, _, runs in self._recs:
            rest_idx = [i for i, (lvl, _, length) in enumerate(runs) if lvl == idle and length * clocks >= rest_thresh]
            for a, b in zip(rest_idx, rest_idx[1:]):
                if b <= a + 2:
                    continue
                span = (runs[b][1] - runs[a + 1][1]) * clocks
                if span < 18.0 * c_est or span > 420.0 * c_est:
                    rejected_span += 1
                    continue
                edges = [(runs[j][1] - 0.5) * clocks for j in range(a + 1, b + 1)]
                raw_frames.append((clocks, edges))

        if not raw_frames:
            if rejected_span > 0:
                return "bad_grid", rejected_span, 0.0, []
            return None

        fits = []
        for clocks, edges in raw_frames:
            fit = _fit_frame(edges, c_est)
            if fit is not None and fit[3] < 0.35:
                fits.append((clocks, edges, fit))
        if not fits:
            return "bad_grid", len(raw_frames), 0.0, []

        c_vals = sorted(f[2][1] for f in fits)
        c_med = c_vals[len(c_vals) // 2]

        c_global = self._pooled_cell_clocks(fits, c_med)
        if c_global is None:
            return "bad_grid", len(raw_frames), 0.0, []

        snapped = []
        for clocks, edges in raw_frames:
            snap = _snap_frame(edges, c_global)
            if snap is not None and snap[2] < 0.32:
                t0, ks, max_err = snap
                snapped.append((clocks, edges, t0, ks, max_err))

        if len(snapped) < 0.9 * len(raw_frames):
            return "bad_grid", len(raw_frames), c_global, []

        num = 0.0
        den = 0.0
        for clocks, edges, _, ks, _ in snapped:
            w = 1.0 / (clocks * clocks + 1.0)
            mk = sum(ks) / len(ks)
            mt = sum(edges) / len(edges)
            for kj, tj in zip(ks, edges):
                dk = kj - mk
                num += w * dk * (tj - mt)
                den += w * dk * dk
        if den > 0.0:
            c_global = num / den

        decoded = []
        for _, _, _, ks, max_err in snapped:
            parts = []
            lvl = 1 - idle
            for j in range(1, len(ks)):
                parts.append(("1" if lvl else "0") * (ks[j] - ks[j - 1]))
                lvl ^= 1
            decoded.append(("".join(parts), max_err))
        return "ok", len(raw_frames), c_global, decoded

    def _pooled_cell_clocks(self, fits, c_med):
        num = 0.0
        den = 0.0
        for clocks, edges, (_, c_f, ks, _) in fits:
            if abs(c_f - c_med) > 0.05 * c_med:
                continue
            w = 1.0 / (clocks * clocks + 1.0)
            mk = sum(ks) / len(ks)
            mt = sum(edges) / len(edges)
            for kj, tj in zip(ks, edges):
                dk = kj - mk
                num += w * dk * (tj - mt)
                den += w * dk * dk
        return num / den if den > 0.0 else None

    def _try_cell_duration(self, c_est, min_distinct):
        idle = self._find_idle(c_est)
        if idle is None:
            return "no_rests", 0
        extracted = self._extract_frames(c_est, idle)
        if extracted is None:
            return "few_frames", 0
        kind, total_frames, c_global, decoded = extracted
        if kind != "ok":
            return "frames_no_fit", total_frames
        if len(decoded) < min_distinct:
            return "few_frames", len(decoded)

        quiet = str(idle)
        need_more = False
        ambiguous_why = None
        for cells in (2, 3, 4):
            ticks = _choose_ticks(cells, c_global)
            if ticks is None:
                continue
            res = self._solve_for_cells(decoded, cells, ticks, c_global, idle, quiet, min_distinct)
            if res[0] == "found":
                return res
            if res[0] == "ambiguous":
                ambiguous_why = res[1]
            elif res[0] == "more":
                need_more = True

        if ambiguous_why is not None:
            return "ambiguous", ambiguous_why
        if need_more:
            return "more", len(decoded)
        return "frames_no_fit", total_frames

    def _solve_for_cells(self, decoded, cells, ticks, c_global, idle, quiet, min_distinct):
        max_len = max(len(s) for s, _ in decoded)
        pad_len = ((max_len + cells - 1) // cells + 2) * cells
        idle_letter = quiet * cells
        frames = []
        for s, err in decoded:
            padded = s + quiet * (pad_len - len(s))
            letters = [padded[i : i + cells] for i in range(0, pad_len, cells)]
            frames.append((letters, err))

        start_counts = {}
        for letters, _ in frames:
            st = letters[0]
            start_counts[st] = start_counts.get(st, 0) + 1
        start, st_cnt = max(start_counts.items(), key=lambda kv: kv[1])
        if st_cnt < 0.95 * len(frames) or not _start_ok(start, quiet):
            return ("none",)

        data_counts = {}
        for letters, _ in frames:
            if letters[0] != start or len(letters) < 25:
                continue
            for p in range(1, 24):
                pat = letters[p]
                data_counts[pat] = data_counts.get(pat, 0) + 1
        if len(data_counts) < 2:
            return ("none",)
        ranked = sorted(data_counts.items(), key=lambda kv: -kv[1])
        pat_a, cnt_a = ranked[0]
        pat_b, cnt_b = ranked[1]
        total_seen = sum(data_counts.values())
        if (cnt_a + cnt_b) < 0.995 * total_seen:
            return ("none",)
        if pat_a == start or pat_b == start or not (_has_edge(pat_a) and _has_edge(pat_b)):
            return ("none",)
        pat_a, pat_b = sorted((pat_a, pat_b))
        ab = (pat_a, pat_b)

        need_more = False
        ambiguous_why = None
        for length in VALID_L:
            wc = _crc_for_length(length)
            if wc is None:
                continue
            words, crc_bits = wc
            good_frames = []
            for letters, err in frames:
                if letters[0] != start or len(letters) < length + 2:
                    continue
                if any(letters[p] not in ab for p in range(1, length + 1)):
                    continue
                if any(letters[p] != idle_letter for p in range(length + 2, len(letters))):
                    continue
                good_frames.append((letters, err))
            if len(good_frames) < max(min_distinct, int(0.95 * len(frames))):
                continue

            end_counts = {}
            for letters, _ in good_frames:
                e = letters[length + 1]
                end_counts[e] = end_counts.get(e, 0) + 1
            end, end_cnt = max(end_counts.items(), key=lambda kv: kv[1])
            if end_cnt < 0.95 * len(good_frames):
                continue
            if end in (start, pat_a, pat_b) or not _end_ok(end, start, quiet):
                continue

            matched = [(letters, err) for letters, err in good_frames if letters[length + 1] == end]
            if len(matched) < min_distinct:
                need_more = True
                continue

            varying = 0
            for p in range(1, length):
                seen_p = {letters[p] for letters, _ in matched}
                if len(seen_p) == 2:
                    varying += 1
            if varying < length // 2:
                continue

            syms = [[0 if letters[p] == pat_a else 1 for p in range(1, length + 1)] for letters, _ in matched]
            errs = [err for _, err in matched]

            interps = (
                ("plain", pat_a, pat_b, [self._bits_to_int(s) for s in syms]),
                ("plain", pat_b, pat_a, [self._bits_to_int([1 - x for x in s]) for s in syms]),
                ("change", pat_a, pat_b, [self._bits_to_int(self._diff(s, 0)) for s in syms]),
                ("change", pat_b, pat_a, [self._bits_to_int(self._diff(s, 1)) for s in syms]),
            )

            exact = []
            pending = 0
            for code, zero, one, vals in interps:
                st, poly, cnt = _find_crc(vals, errs, crc_bits, min_distinct)
                if st == "exact":
                    exact.append((code, zero, one, poly, vals, cnt))
                elif st == "more":
                    pending += 1

            for code, zero, one, poly, _, _ in exact:
                if code == "plain":
                    g_full = (1 << crc_bits) | poly
                    if _gf2_mod((1 << length) - 1, g_full) == 0:
                        return (
                            "ambiguous",
                            "zero and one cannot be told apart on this wire because every frame is also valid with them exchanged",
                        )

            if pending > 0:
                need_more = True
                continue

            if len(exact) > 1:
                ambiguous_why = "more than one code or polarity fits the frames"
                continue

            if len(exact) == 1:
                code, zero, one, poly, vals, cnt = exact[0]
                if _gf2_rank(vals) < min(len(set(vals)), 8):
                    continue

                out_cells, out_ticks, out_c = cells, ticks, c_global
                out_z, out_o, out_s, out_e = zero, one, start, end
                if out_cells == 4 and all(p[0] == p[1] and p[2] == p[3] for p in (out_z, out_o, out_s, out_e)):
                    t2 = _choose_ticks(2, out_c * 2.0)
                    if t2 is not None:
                        out_cells, out_ticks, out_c = 2, t2, out_c * 2.0
                        out_z = out_z[0] + out_z[2]
                        out_o = out_o[0] + out_o[2]
                        out_s = out_s[0] + out_s[2]
                        out_e = out_e[0] + out_e[2]

                rate = round(65536.0 * out_ticks / out_c)
                drawing = {
                    "cells": out_cells,
                    "ticks": out_ticks,
                    "rate": rate,
                    "idle": idle,
                    "zero": out_z,
                    "one": out_o,
                    "start": out_s,
                    "end": out_e,
                    "code": code,
                    "crc_bits": crc_bits,
                    "crc": poly,
                    "words": words,
                }
                kbps = 60e3 / (out_cells * out_c)
                why = (
                    f"{out_cells} cells, {kbps:.0f} kb/s, {code} code, "
                    f"{16 * words} data bits and {crc_bits}-bit CRC 0x{poly:x} "
                    f"verified across {cnt} frames"
                )
                return ("found", (drawing, why))

        if ambiguous_why is not None:
            return ("ambiguous", ambiguous_why)
        if need_more:
            return ("more",)
        return ("none",)

    # ---- Part 2: real one-wire signals (10BASE-T, WS2812, NEC, UART) ----------------------------

    def _analyse_real(self, interior):
        """Identifies real one-wire signals once the drawn family has been ruled out."""
        self._real_recs += 1
        final_pass = len(self._recs) >= MAX_RECORDINGS or self._real_recs >= 18

        wants = []
        partial = None
        reject_why = None
        for checker in (self._try_ethernet, self._try_ws2812, self._try_nec, self._try_uart):
            res = checker(interior, final_pass)
            if res[0] == "found":
                self._named, self.why = res[1], res[2]
                self._done = True
                return
            if res[0] == "partial":
                if partial is None:
                    partial = (res[1], res[2])
                if res[3] is not None:
                    wants.append((res[3], res[2]))
            elif res[0] == "want":
                wants.append((res[1], res[2]))
            elif res[0] == "reject":
                if reject_why is None:
                    reject_why = res[1]

        if not final_pass and wants and len(self._recs) < MAX_RECORDINGS:
            if partial is not None:
                self._real_partial = partial
            self._next_clocks, self.why = wants[0]
            return

        if partial is not None:
            self._named, self.why = partial
            self._done = True
            return
        if self._real_partial is not None:
            self._named, self.why = self._real_partial
            self._done = True
            return

        self._done = True
        self._named = None
        self.why = reject_why if reject_why is not None else self._drawn_why

    def _try_ethernet(self, interior, final_pass):
        """Recognizes 10BASE-T Manchester (10 Mb/s, IEEE 802.3).

        Only names 10BASE-T when a complete frame with preamble, SFD and valid CRC-32 is verified.
        """
        fine_recs = [(idx, c, ns, r) for idx, (c, ns, r) in enumerate(self._recs) if c == 2]
        fine_active = [(idx, c, ns, r) for idx, c, ns, r in fine_recs if len(r) > 30]
        if not fine_active:
            # If coarser recordings caught short bursts separated by pauses, retry clocks=2.
            coarse_bursty = any(c > 2 and len(r) > 20 for c, _, r in self._recs)
            if coarse_bursty and len(fine_recs) < 4 and not final_pass:
                coarse_min = min(l * c for c, _, r in self._recs if c > 2 for _, _, l in r[1:-1])
                if coarse_min <= 64:
                    return ("want", 2, "looking for 10BASE-T bursts at full resolution")
            return ("none",)

        ths = []
        total_bits = 0
        crc_frames = 0
        crc_polarities = set()
        good_bursts = 0
        bad_bursts = 0
        looks_fast_manchester = False

        for rec_idx, clocks, _, runs in fine_active:
            cached = self._eth_cache.get(rec_idx)
            if cached is None:
                rec_fast = False
                rec_good = 0
                rec_bad = 0
                rec_ths = []
                rec_bits = 0
                rec_crc = 0
                rec_pols = set()

                short_durs = [l * clocks for _, _, l in runs[1:-1] if l * clocks <= 10]
                if len(short_durs) >= 30:
                    p2 = sum(d <= 2.5 for d in short_durs) / len(short_durs)
                    p6 = sum(5.5 <= d <= 8.5 for d in short_durs) / len(short_durs)
                    p8 = sum(d <= 8.5 for d in short_durs) / len(short_durs)
                    if p2 >= 0.08 and p6 >= 0.08 and p8 >= 0.90:
                        rec_fast = True

                idle_idx = [i for i, (_, _, length) in enumerate(runs) if length * clocks >= 12]
                bounds = [-1] + idle_idx + [len(runs)]
                for a, b in zip(bounds, bounds[1:]):
                    s_i = a + 1
                    e_i = b - 1
                    if s_i == 0:
                        s_i = 1
                    if e_i >= len(runs) - 1:
                        e_i = len(runs) - 2
                    if e_i - s_i < 29:
                        continue
                    dec = _decode_manchester_burst(runs, clocks, s_i, e_i)
                    if dec is None:
                        rec_bad += 1
                        continue
                    rec_good += 1
                    th, halves, bit_phase, _ = dec
                    rec_ths.append(th)
                    rec_bits += (len(halves) - bit_phase) // 2
                    has_tail_idle = b < len(runs)
                    chk = _check_ethernet_frame(halves, bit_phase, has_tail_idle)
                    if chk is not None and chk[0] == "crc":
                        rec_crc += 1
                        rec_pols.add(chk[1])

                cached = (rec_fast, rec_good, rec_bad, rec_ths, rec_bits, rec_crc, rec_pols)
                self._eth_cache[rec_idx] = cached

            rec_fast, rec_good, rec_bad, rec_ths, rec_bits, rec_crc, rec_pols = cached
            if rec_fast:
                looks_fast_manchester = True
            good_bursts += rec_good
            bad_bursts += rec_bad
            ths.extend(rec_ths)
            total_bits += rec_bits
            crc_frames += rec_crc
            crc_polarities.update(rec_pols)

        if crc_frames > 0:
            half_clk = _median(ths)
            bit_rate = CLOCK_HZ / (2.0 * half_clk)
            half_ns = half_clk * CLOCK_NS
            pol = next(iter(crc_polarities)) if len(crc_polarities) == 1 else None
            info = {
                "name": "10BASE-T",
                "measured": {
                    "bit_rate": round(bit_rate, 1),
                    "half_bit_ns": round(half_ns, 2),
                    "frames": crc_frames,
                    "crc_verified": True,
                    "polarity": pol,
                    "bits_seen": total_bits,
                },
                "unknown": [
                    "differential voltage and link integrity pulses (not seen on a 1-bit wire)",
                ],
            }
            why = (
                f"10BASE-T Manchester at {bit_rate / 1e6:.3f} Mb/s ({half_ns:.1f} ns half-bit), "
                f"preamble, SFD and CRC-32 verified across {crc_frames} frame(s)"
            )
            return ("found", info, why)

        if good_bursts > 0 or looks_fast_manchester:
            # Keep trying up to 16 fine recordings to catch a complete frame with valid CRC-32.
            if len(fine_recs) < 16 and not final_pass:
                return ("want", 2, "looking for a complete 10BASE-T frame to verify CRC-32")
            if good_bursts > 0:
                bit_rate = CLOCK_HZ / (2.0 * _median(ths))
                return (
                    "reject",
                    f"10 Mb/s Manchester code at {bit_rate / 1e6:.3f} Mb/s seen, "
                    "but no complete 10BASE-T frame with a valid CRC-32 was verified",
                )
        return ("none",)

    def _try_ws2812(self, interior, final_pass):
        """Recognizes WS2812 800 kb/s single-wire LED strip signalling."""
        usable = [(c, ns, r) for c, ns, r in self._recs if c <= 8 and len(r) > 8]
        if not usable:
            # Check if coarser recordings saw bursts separated by >= 45 us low pauses.
            coarse_ws = False
            for c, _, runs in self._recs:
                if c > 8 and len(runs) > 10:
                    has_low_pause = any(lvl == 0 and l * c >= 2700.0 for lvl, _, l in runs)
                    hi_min = min((l * c for lvl, _, l in runs[1:-1] if lvl == 1), default=9999)
                    if has_low_pause and hi_min <= 128.0:
                        coarse_ws = True
                        break
            n_c8 = sum(1 for c, _, _ in self._recs if c == 8)
            if coarse_ws and n_c8 < 6 and not final_pass:
                return ("want", 8, "looking for a WS2812 burst")
            return ("none",)

        highs = []
        periods = []
        pairs = []       # (high_clk, low_clk) for non-reset bits
        resets = []
        frame_bits = []
        bad_long_high = 0
        bad_mid_low = 0

        for clocks, _, runs in usable:
            reset_positions = []
            for i, (lvl, _, length) in enumerate(runs):
                dur = length * clocks
                if lvl == 0 and dur >= 2700.0:
                    reset_positions.append(i)
                    if 0 < i < len(runs) - 1:
                        resets.append(dur)
            for i in range(1, len(runs) - 1):
                lvl, _, length = runs[i]
                dur = length * clocks
                if lvl == 1:
                    if dur > 76.0 or dur < 8.0:
                        bad_long_high += 1
                    else:
                        highs.append(dur)
                        if i + 1 < len(runs) - 1:
                            low_dur = runs[i + 1][2] * clocks
                            if low_dur >= 2700.0:
                                pass
                            elif low_dur > 125.0:
                                bad_mid_low += 1
                            else:
                                periods.append(dur + low_dur)
                                pairs.append((dur, low_dur))
            for a, b in zip(reset_positions, reset_positions[1:]):
                n_high = sum(1 for k in range(a + 1, b) if runs[k][0] == 1)
                if n_high >= 4:
                    frame_bits.append(n_high)

        if len(periods) < 20 or bad_long_high > 0 or bad_mid_low > 0:
            return ("none",)

        # Reject non-LED frame sizes (e.g. 16-bit DShot frames) when complete frames are seen.
        if frame_bits and any(nb < 24 or nb % 24 != 0 for nb in frame_bits):
            return ("none",)

        t_bit = _median(periods)
        if not (60.0 <= t_bit <= 90.0):
            return ("none",)
        if sum(abs(p - t_bit) <= 0.25 * t_bit for p in periods) < 0.96 * len(periods):
            return ("none",)

        c0, c1, g0, g1 = _cluster_two(highs)
        has_both = len(g0) >= 3 and len(g1) >= 3 and (c1 - c0) >= 0.16 * t_bit
        if has_both:
            if not (0.15 * t_bit <= c0 <= 0.45 * t_bit and 0.50 * t_bit <= c1 <= 0.85 * t_bit):
                return ("none",)
            tight = sum(min(abs(h - c0), abs(h - c1)) <= 0.22 * t_bit for h in highs)
            if tight < 0.96 * len(highs):
                return ("none",)
            low0 = [lo for hi, lo in pairs if abs(hi - c0) <= abs(hi - c1)]
            low1 = [lo for hi, lo in pairs if abs(hi - c1) < abs(hi - c0)]
            if not low0 or not low1:
                return ("none",)
            t0l = sum(low0) / len(low0)
            t1l = sum(low1) / len(low1)
            if t0l <= t1l + 0.12 * t_bit:
                return ("none",)
            t0h, t1h = c0, c1
        else:
            if not (resets and frame_bits and all(nb % 24 == 0 for nb in frame_bits)):
                return ("none",)
            mean_h = sum(highs) / len(highs)
            if 0.15 * t_bit <= mean_h <= 0.45 * t_bit:
                t0h, t0l, t1h, t1l = mean_h, t_bit - mean_h, None, None
            elif 0.50 * t_bit <= mean_h <= 0.85 * t_bit:
                t0h, t0l, t1h, t1l = None, None, mean_h, t_bit - mean_h
            else:
                return ("none",)

        # Refine bit period across contiguous pulse trains by OLS on rising edges.
        num = 0.0
        den = 0.0
        for clocks, _, runs in usable:
            rises = []
            for i in range(1, len(runs) - 1):
                lvl, start, _ = runs[i]
                if lvl == 1:
                    t_r = (start - 0.5) * clocks
                    if rises and (t_r - rises[-1]) > 1.5 * t_bit:
                        if len(rises) >= 10:
                            n = len(rises)
                            mk = (n - 1) / 2.0
                            mt = sum(rises) / n
                            for k, t in enumerate(rises):
                                dk = k - mk
                                num += dk * (t - mt)
                                den += dk * dk
                        rises = [t_r]
                    else:
                        rises.append(t_r)
            if len(rises) >= 10:
                n = len(rises)
                mk = (n - 1) / 2.0
                mt = sum(rises) / n
                for k, t in enumerate(rises):
                    dk = k - mk
                    num += dk * (t - mt)
                    den += dk * dk
        if den > 0.0:
            t_bit = num / den

        bit_rate = CLOCK_HZ / t_bit
        bit_ns = t_bit * CLOCK_NS
        bits_per_frame = frame_bits[0] if (frame_bits and len(set(frame_bits)) == 1) else None
        leds = bits_per_frame // 24 if (bits_per_frame is not None and bits_per_frame % 24 == 0) else None
        reset_us = round(min(resets) * CLOCK_NS / 1e3, 1) if resets else None

        unknown = [
            "colour channel order (GRB, RGB, or RGBW cannot be told from the wire)",
            "no check sum (bit meaning assumes standard short high = 0, long high = 1)",
        ]
        if bits_per_frame is None:
            unknown.append("strip length (no complete frame between two reset pauses fit in one recording)")
        info = {
            "name": "WS2812",
            "measured": {
                "bit_rate": round(bit_rate, 1),
                "bit_ns": round(bit_ns, 1),
                "t0h_ns": round(t0h * CLOCK_NS, 1) if t0h is not None else None,
                "t0l_ns": round(t0l * CLOCK_NS, 1) if t0l is not None else None,
                "t1h_ns": round(t1h * CLOCK_NS, 1) if t1h is not None else None,
                "t1l_ns": round(t1l * CLOCK_NS, 1) if t1l is not None else None,
                "reset_us": reset_us,
                "bits_per_frame": bits_per_frame,
                "leds": leds,
            },
            "unknown": unknown,
        }
        if leds is not None:
            why = (
                f"WS2812 LED strip at {bit_rate / 1e3:.0f} kb/s "
                f"(T0H {info['measured']['t0h_ns']} ns, T1H {info['measured']['t1h_ns']} ns), {leds} LEDs per frame"
            )
            return ("found", info, why)

        why = (
            f"WS2812 LED strip at {bit_rate / 1e3:.0f} kb/s "
            f"(T0H {info['measured']['t0h_ns']} ns, T1H {info['measured']['t1h_ns']} ns)"
        )
        # Try wider recordings (clocks=4 and 8, up to 1.88 ms) to catch a full frame + reset pause.
        c8_count = sum(1 for c, _, _ in self._recs if c == 8)
        c4_count = sum(1 for c, _, _ in self._recs if c == 4)
        if not final_pass and c8_count < 3:
            nxt = 8 if c4_count >= 1 else 4
            return ("partial", info, why, nxt)
        return ("found", info, why)

    def _try_nec(self, interior, final_pass):
        """Recognizes NEC infrared after the demodulator (9 ms leader, 4.5 ms space, 32 bits)."""
        durs = [dur for _, dur, _ in interior]
        # Do not hijack fast or mid-rate UARTs (9600/14400/19200 baud have min run <= 6,250 clocks).
        if min(durs) < 15_000.0:
            return ("none",)
        nec_marks = [d for d in durs if 20_000.0 <= d <= 52_000.0]
        nec_leads = [d for d in durs if 420_000.0 <= d <= 660_000.0]
        if not nec_marks and not nec_leads:
            return ("none",)

        wide_recs = [(c, ns, r) for c, ns, r in self._recs if ns * c >= 5_500_000 and c <= 4096]
        if not wide_recs:
            if final_pass:
                return ("none",)
            return ("want", 1024, "capturing a full NEC infrared frame")

        saw_repeat_or_lead = False
        for mark_lvl in (0, 1):
            space_lvl = 1 - mark_lvl
            frames = []
            repeats = 0
            lead_marks = []
            lead_spaces = []
            unit_marks = []
            zero_spaces = []
            one_spaces = []

            for clocks, _, runs in wide_recs:
                n = len(runs)
                i = 1
                while i < n - 1:
                    lvl, _, length = runs[i]
                    dur = length * clocks
                    # Leader mark: ~9.0 ms (420,000 .. 660,000 clocks).
                    if lvl == mark_lvl and 420_000.0 <= dur <= 660_000.0 and i + 2 < n:
                        saw_repeat_or_lead = True
                        sp_lvl, _, sp_len = runs[i + 1]
                        sp_dur = sp_len * clocks
                        # Repeat code: ~2.25 ms space + 1 short mark + long idle.
                        if sp_lvl == space_lvl and 100_000.0 <= sp_dur <= 180_000.0:
                            m_lvl, _, m_len = runs[i + 2]
                            m_dur = m_len * clocks
                            if m_lvl == mark_lvl and 20_000.0 <= m_dur <= 52_000.0:
                                if i + 3 >= n or runs[i + 3][2] * clocks >= 300_000.0:
                                    repeats += 1
                                    i += 3
                                    continue
                        # Data frame: ~4.5 ms space + 32 (mark, space) + stop mark.
                        if sp_lvl == space_lvl and 210_000.0 <= sp_dur <= 330_000.0 and i + 66 < n:
                            m_durs = [runs[i + 2 + 2 * k][2] * clocks for k in range(33)]
                            s_durs = [runs[i + 3 + 2 * k][2] * clocks for k in range(32)]
                            t_u = _median(m_durs)
                            m_tol = 0.30 * t_u + clocks
                            if 20_000.0 <= t_u <= 52_000.0 and all(abs(m - t_u) <= m_tol for m in m_durs):
                                bits = []
                                ok = True
                                z_sp = []
                                o_sp = []
                                for s in s_durs:
                                    if (0.58 * t_u - clocks) <= s <= (1.52 * t_u + clocks):
                                        bits.append(0)
                                        z_sp.append(s)
                                    elif (2.1 * t_u - clocks) <= s <= (3.9 * t_u + clocks):
                                        bits.append(1)
                                        o_sp.append(s)
                                    else:
                                        ok = False
                                        break
                                # After the 33rd mark, expect idle >= 5 ms (or end of recording).
                                after_ok = (i + 67 >= n) or (runs[i + 67][2] * clocks >= 300_000.0)
                                if ok and after_ok and z_sp and o_sp:
                                    b = _bits_to_bytes_lsb(bits)
                                    frames.append(b)
                                    lead_marks.append(dur)
                                    lead_spaces.append(sp_dur)
                                    unit_marks.extend(m_durs)
                                    zero_spaces.extend(z_sp)
                                    one_spaces.extend(o_sp)
                                    i += 67
                                    continue
                    i += 1

            if frames:
                std_addr = all((b[0] ^ b[1]) == 0xFF for b in frames)
                std_cmd = all((b[2] ^ b[3]) == 0xFF for b in frames)
                unit_us = (sum(unit_marks) / len(unit_marks)) * CLOCK_NS / 1e3
                lm_ms = (sum(lead_marks) / len(lead_marks)) * CLOCK_NS / 1e6
                ls_ms = (sum(lead_spaces) / len(lead_spaces)) * CLOCK_NS / 1e6
                zs_us = (sum(zero_spaces) / len(zero_spaces)) * CLOCK_NS / 1e3
                os_us = (sum(one_spaces) / len(one_spaces)) * CLOCK_NS / 1e3
                pol = "active-low" if mark_lvl == 0 else "active-high"
                extended = (not std_addr) and std_cmd
                info = {
                    "name": "NEC",
                    "measured": {
                        "unit_us": round(unit_us, 1),
                        "leader_mark_ms": round(lm_ms, 2),
                        "leader_space_ms": round(ls_ms, 2),
                        "zero_space_us": round(zs_us, 1),
                        "one_space_us": round(os_us, 1),
                        "bits": 32,
                        "polarity": pol,
                        "extended": extended,
                        "frames": len(frames),
                        "repeats": repeats,
                    },
                    "unknown": [
                        "carrier frequency and duty cycle (removed by the demodulator)",
                        "bit order and zero/one mapping (byte complements hold under bit reversal and inversion)",
                    ],
                }
                kind = "extended" if extended else ("standard" if std_addr and std_cmd else "32-bit")
                why = (
                    f"NEC infrared ({pol}, {kind}) at {unit_us:.0f} us unit "
                    f"({lm_ms:.1f} ms leader, {ls_ms:.1f} ms space), {len(frames)} frame(s)"
                )
                if len(frames) >= 2 or final_pass or len(wide_recs) >= 3:
                    return ("found", info, why)
                return ("partial", info, why, 2048)

        # Widen up to 2048 (480 ms) then 4096 (961 ms) to catch a full NEC frame even with long intervals or repeats.
        if not final_pass:
            n_2048 = sum(1 for c, _, _ in self._recs if c == 2048)
            n_4096 = sum(1 for c, _, _ in self._recs if c == 4096)
            if n_2048 == 0:
                return ("want", 2048, "capturing a full NEC infrared frame")
            if n_4096 < (2 if saw_repeat_or_lead else 1):
                return ("want", 4096, "capturing a full NEC infrared frame")
        return ("none",)

    def _try_uart(self, interior, final_pass):
        """Recognizes asynchronous UART and measures baud rate, parity and stop bits."""
        zero_durs = sorted(dur for lvl, dur, _ in interior if lvl == 0)
        one_durs = sorted(dur for lvl, dur, _ in interior if lvl == 1)
        if not zero_durs or not one_durs:
            return ("none",)

        all_durs = sorted(zero_durs + one_durs)
        d_min = all_durs[0]
        if d_min < 14.0 or d_min > 65_000.0:
            return ("none",)

        c1 = [d for d in all_durs if d <= 1.45 * d_min]
        u = _median(c1)
        c1 = [d for d in all_durs if 0.72 * u <= d <= 1.32 * u]
        if c1:
            u = _median(c1)
        if u < 16.0 or u > 60_000.0:
            return ("none",)

        opt_clocks = _power_of_two_clocks(u, min_samples=10.0, max_clocks=4096)
        if len(zero_durs) < 25 and not final_pass and not any(c == opt_clocks for c, _, _ in self._recs):
            if max(zero_durs) <= 11.5 * u:
                return ("want", opt_clocks, "capturing more UART characters")

        # UART low runs cannot exceed 10 bits (start + 8 zero data + 1 zero parity).
        if max(zero_durs) > 10.7 * u:
            return ("none",)

        # Refine T_bit using fine-resolution 0-runs; also check u/2 in case an early snippet missed 1-bit runs.
        fine_z = [dur for lvl, dur, c in interior if lvl == 0 and (u / c) >= 6.0]
        use_z = fine_z if len(fine_z) >= 12 else zero_durs
        t_bit = None
        for u_try in (u, u / 2.0):
            if u_try < 16.0 or max(zero_durs) > 10.7 * u_try:
                continue
            tb = u_try
            ok_tb = True
            for _ in range(2):
                k_sum = 0
                d_sum = 0.0
                bad_z = 0
                for d in use_z:
                    k = max(1, round(d / tb))
                    if k > 10 or abs(d / tb - k) > 0.30:
                        bad_z += 1
                    else:
                        k_sum += k
                        d_sum += d
                if bad_z > 0.05 * len(use_z) or k_sum == 0:
                    ok_tb = False
                    break
                tb = d_sum / k_sum
            if ok_tb:
                t_bit = tb
                break
        if t_bit is None:
            return ("none",)

        opt_clocks = _power_of_two_clocks(t_bit, min_samples=10.0, max_clocks=4096)
        # Include all recordings wide enough to guarantee a complete byte (>= 26 bits) and >= 4 samples/bit.
        usable_recs = [
            (c, ns, r)
            for c, ns, r in self._recs
            if (t_bit / c) >= 4.0 and (ns * c) >= 26.0 * t_bit and len(r) >= 8
        ]
        long_recs = [rec for rec in usable_recs if (rec[1] * rec[0]) >= 60.0 * t_bit and len(rec[2]) >= 20]
        if not long_recs:
            if final_pass:
                return ("none",)
            return ("want", opt_clocks, "capturing more UART characters")

        # Require at least one recording at or near opt_clocks so we have high-resolution long captures.
        if not any(c == opt_clocks for c, _, _ in self._recs) and not final_pass and len(self._recs) < 12:
            if not any((t_bit / c) >= 8.0 and (ns * c) >= 400.0 * t_bit for c, ns, _ in usable_recs):
                return ("want", opt_clocks, "capturing more UART characters")

        formats = (
            (8, "even"),
            (8, "odd"),
            (8, "none"),
            (7, "even"),
            (7, "odd"),
        )
        clean_results = {}
        best_faulty = None
        for data_bits, parity in formats:
            parsed = self._parse_uart_format(usable_recs, t_bit, data_bits, parity)
            if parsed is None:
                continue
            if parsed["faults"] == 0:
                if parity == "none" or parsed["parity_varies"]:
                    clean_results[(data_bits, parity)] = parsed
            else:
                total_b = parsed["count"] + parsed["faults"]
                if self._uart_bytes_plausible(parsed["bytes"], data_bits):
                    if parsed["frame_faults"] == 0 and parsed["par_faults"] > 0 and parsed["count"] >= 10:
                        if best_faulty is None or parsed["faults"] < best_faulty[0]:
                            best_faulty = (parsed["faults"], total_b, parsed["t_bit"], data_bits, parity)
                    elif parsed["faults"] <= 0.25 * total_b and parsed["count"] >= 15:
                        if best_faulty is None or parsed["faults"] < best_faulty[0]:
                            best_faulty = (parsed["faults"], total_b, parsed["t_bit"], data_bits, parity)

        if not clean_results:
            if best_faulty is not None:
                faults, total_b, tf, db, par = best_faulty
                baud_f = CLOCK_HZ / tf
                p_ch = {"none": "N", "even": "E", "odd": "O"}[par]
                return (
                    "reject",
                    f"UART-like signal at {baud_f:.0f} baud ({db}{p_ch}), "
                    f"but {faults} of {total_b} bytes failed parity or framing checks",
                )
            if not final_pass and not any(c == opt_clocks for c, _, _ in self._recs) and len(self._recs) < 12:
                return ("want", opt_clocks, "measuring UART framing")
            return ("none",)

        # Check pulse-distance / IR-remote anti-spoofing (e.g. Samsung IR at ~1780 baud).
        # Real UART has abundant 2..5-bit 0-runs and 2-bit 1-runs, unlike pulse-distance remotes.
        q_zeros = [max(1, round(d / t_bit)) for d in zero_durs]
        q_ones_short = [max(1, round(d / t_bit)) for d in one_durs if d <= 5.5 * t_bit]
        z_mid = sum(2 <= k <= 5 for k in q_zeros)
        o_two = sum(k == 2 for k in q_ones_short)
        if len(q_zeros) >= 20 and (z_mid < 0.12 * len(q_zeros) or o_two < 2):
            return ("none",)

        # Require enough bytes (>= 55) so damaged streams (e.g. 1 in 10 parity errors) and 7E1 vs 8N1 are separated.
        best_count = max(v["count"] for v in clean_results.values())
        if best_count < 55 and not final_pass:
            return ("want", opt_clocks, "collecting more UART bytes to confirm parity and stop bits")

        # Filter clean formats by byte diversity and bit-position variation.
        viable = {}
        for fmt, res in clean_results.items():
            if self._uart_bytes_plausible(res["bytes"], fmt[0]):
                viable[fmt] = res
        if not viable:
            return ("none",)

        # Resolve single vs multiple fitting formats (e.g. 7E1 also formally matches 8N1).
        fmts = sorted(viable.keys())
        open_format = False
        if len(fmts) == 1:
            winner = fmts[0]
            # Guard against damaged 7E/7O (e.g. 1 in 10 parity bits wrong) masquerading as clean 8N.
            if winner == (8, "none"):
                bvals = viable[winner]["bytes"]
                if len(bvals) >= 40:
                    even_cnt = sum((bin(b).count("1") & 1) == 0 for b in bvals)
                    even_frac = even_cnt / len(bvals)
                    if even_frac >= 0.80 or even_frac <= 0.20:
                        faults = min(even_cnt, len(bvals) - even_cnt)
                        baud_f = CLOCK_HZ / viable[winner]["t_bit"]
                        return (
                            "reject",
                            f"UART-like 10-bit signal at {baud_f:.0f} baud, but {len(bvals) - faults} of "
                            f"{len(bvals)} bytes share one parity (looks like damaged 7-bit parity rather than 8N)",
                        )
        elif len(fmts) == 2 and (8, "none") in viable and ((7, "even") in viable or (7, "odd") in viable):
            par_fmt = (7, "even") if (7, "even") in viable else (7, "odd")
            if viable[par_fmt]["count"] >= 32:
                winner = par_fmt
            elif not final_pass:
                return ("want", opt_clocks, "collecting more UART bytes to separate 7-bit parity from 8N")
            else:
                winner = par_fmt
                open_format = True
        else:
            if not final_pass and best_count < 80:
                return ("want", opt_clocks, "collecting more UART bytes to separate fitting formats")
            winner = fmts[0]
            open_format = True

        res = viable[winner]
        t_refined = res["t_bit"]
        baud = CLOCK_HZ / t_refined
        bit_ns = t_refined * CLOCK_NS

        # Determine stop bits strictly: never guess 2 stop bits from sparse random gaps.
        gaps = res["gaps"]
        stop_bits = None
        unknown = ["bit order (cannot be proved from data alone; standard UART is LSB first)"]
        if gaps:
            min_gap = min(gaps)
            n_g = len(gaps)
            near_1 = sum(0.78 <= g <= 1.24 for g in gaps)
            near_15_tight = sum(1.36 <= g <= 1.64 for g in gaps)
            just_above_15 = sum(1.64 < g <= 2.15 for g in gaps)
            near_2_tight = sum(1.84 <= g <= 2.16 for g in gaps)
            just_above_2 = sum(2.16 < g <= 2.75 for g in gaps)
            if near_1 >= 2 and min_gap >= 0.72:
                stop_bits = 1
            elif near_15_tight >= 10 and near_15_tight >= 0.50 * n_g and just_above_15 <= 0.05 * near_15_tight and min_gap >= 1.30:
                stop_bits = 1.5
            elif near_2_tight >= 10 and near_2_tight >= 0.50 * n_g and just_above_2 <= 0.05 * near_2_tight and min_gap >= 1.78:
                stop_bits = 2
                unknown.append("2 stop bits back-to-back cannot be told from 1 stop bit with 1 idle bit")
            else:
                stop_bits = None
                unknown.append("stop bits (every gap was longer than 1 bit, so 1 and 2 stop bits cannot be told apart)")
        else:
            unknown.append("stop bits (too few consecutive bytes to measure inter-byte gap)")

        if open_format:
            p_map = {"none": "N", "even": "E", "odd": "O"}
            cand_names = [f"{d}{p_map[p]}" for d, p in fmts]
            unknown.append(f"data bits and parity (all of {', '.join(cand_names)} fit these bytes)")
            info = {
                "name": "UART",
                "measured": {
                    "baud": round(baud, 1),
                    "bit_ns": round(bit_ns, 1),
                    "data_bits": None,
                    "parity": None,
                    "stop_bits": stop_bits,
                    "bytes": res["count"],
                    "candidates": cand_names,
                },
                "unknown": unknown,
            }
            why = f"UART at {baud:.0f} baud ({', '.join(cand_names)} all fit across {res['count']} bytes)"
            return ("found", info, why)

        data_bits, parity = winner
        if parity == "none":
            unknown.append("framing beyond bytes (no parity or check sum on the wire)")
        elif data_bits == 7:
            unknown.append("8N with parity-encoded bytes puts the exact same bits on the wire")

        p_ch = {"none": "N", "even": "E", "odd": "O"}[parity]
        s_str = "?" if stop_bits is None else str(stop_bits)
        info = {
            "name": "UART",
            "measured": {
                "baud": round(baud, 1),
                "bit_ns": round(bit_ns, 1),
                "data_bits": data_bits,
                "parity": parity,
                "stop_bits": stop_bits,
                "bytes": res["count"],
            },
            "unknown": unknown,
        }
        why = f"UART at {baud:.0f} baud, {data_bits}{p_ch}{s_str} verified across {res['count']} bytes"
        return ("found", info, why)

    @staticmethod
    def _uart_bytes_plausible(bvals, data_bits):
        """Checks byte and bit diversity to reject IR remotes and periodic non-UART waveforms."""
        n = len(bvals)
        if n < 12 or len(set(bvals)) < 8:
            return False
        # Bit 0 (immediately after start bit 0) must be 0 on at least 10% of bytes.
        bit0_zeros = sum((b & 1) == 0 for b in bvals)
        if bit0_zeros < max(3, int(0.10 * n)):
            return False
        varying = 0
        for bit in range(data_bits):
            ones = sum((b >> bit) & 1 for b in bvals)
            # No data bit should be stuck at 1 across every byte (warning of pulse-distance codes).
            if ones == n:
                return False
            if ones >= 2 and (n - ones) >= 2:
                varying += 1
        # Allow at most 1 constant-0 bit (e.g. bit 7 in 7-bit ASCII over 8N1).
        return varying >= data_bits - 1

    def _parse_uart_format(self, recs, t_bit, data_bits, parity):
        """Parses UART bytes across all usable recordings, counting both good and faulty bytes."""
        has_par = parity != "none"
        payload = data_bits + (1 if has_par else 0)
        want_par = 0 if parity == "even" else 1
        need_end = (1 + payload + 1) * t_bit

        all_bytes = []
        all_gaps = []
        par_bits = set()
        ols_num = 0.0
        ols_den = 0.0
        total_par_faults = 0
        total_frame_faults = 0
        total_rec_ok = 0

        for clocks, nsamples, runs in recs:
            win_end = nsamples * clocks
            # Only accept an idle start that leaves room for at least one full byte.
            idle_starts = []
            for i in range(1, len(runs) - 1):
                if runs[i][0] == 0 and runs[i - 1][0] == 1 and runs[i - 1][2] * clocks >= 10.5 * t_bit:
                    if (runs[i][1] - 0.5) * clocks + need_end < win_end - clocks:
                        idle_starts.append(i)
                        break
            idle_synced = bool(idle_starts)
            if idle_synced:
                cand_starts = idle_starts
            else:
                cand_starts = [
                    i
                    for i in range(1, min(len(runs) - 1, 30))
                    if runs[i][0] == 0 and (runs[i][1] - 0.5) * clocks + need_end < win_end - clocks
                ][:14]
            if not cand_starts:
                continue

            best_rec = None
            for start_i in cand_starts:
                parsed = self._walk_uart_rec(
                    runs, clocks, win_end, start_i, t_bit, data_bits, payload, has_par, want_par
                )
                if parsed is None:
                    continue
                good_c, p_err, f_err = parsed[0], parsed[6], parsed[7]
                # Prefer alignments with 0 faults, then fewest faults, then most good bytes.
                score = (f_err + p_err, -good_c)
                if best_rec is None or score < best_rec[0]:
                    best_rec = (score, parsed)
            if best_rec is None:
                return None

            _, (cnt, bvals, gaps, pbits, num, den, p_err, f_err) = best_rec
            if cnt == 0 and (p_err + f_err) == 0:
                continue
            if not idle_synced and len(gaps) > 4:
                gaps = gaps[2:]
            total_rec_ok += 1
            all_bytes.extend(bvals)
            all_gaps.extend(gaps)
            par_bits.update(pbits)
            ols_num += num
            ols_den += den
            total_par_faults += p_err
            total_frame_faults += f_err

        if total_rec_ok == 0 or (len(all_bytes) + total_par_faults + total_frame_faults) < 6:
            return None
        t_ref = ols_num / ols_den if ols_den > 0.0 else t_bit
        if abs(t_ref - t_bit) > 0.05 * t_bit:
            t_ref = t_bit
        return {
            "count": len(all_bytes),
            "bytes": all_bytes,
            "distinct": len(set(all_bytes)),
            "gaps": all_gaps,
            "parity_varies": len(par_bits) == 2,
            "t_bit": t_ref,
            "par_faults": total_par_faults,
            "frame_faults": total_frame_faults,
            "faults": total_par_faults + total_frame_faults,
        }

    def _walk_uart_rec(self, runs, clocks, win_end, start_i, t_bit, data_bits, payload, has_par, want_par):
        """Walks one recording from falling edge start_i, counting valid bytes and faults."""
        bvals = []
        gaps = []
        par_bits = set()
        ols_num = 0.0
        ols_den = 0.0
        par_faults = 0
        frame_faults = 0
        n_runs = len(runs)
        idx = start_i
        t_start = (runs[idx][1] - 0.5) * clocks
        need_end = (1 + payload + 1) * t_bit
        edge_tol = min(0.36, 0.25 + 0.6 * clocks / t_bit)

        while t_start + need_end < win_end - clocks:
            # Sample start bit, payload bits, and center of first stop bit.
            if _level_at_runs(runs, clocks, t_start + 0.5 * t_bit) != 0:
                frame_faults += 1
                nxt = _next_falling_edge(runs, clocks, idx + 1, t_start + 1.0 * t_bit)
                if nxt is None:
                    break
                idx, t_start = nxt
                continue

            bits = [_level_at_runs(runs, clocks, t_start + (k + 0.5) * t_bit) for k in range(1, payload + 1)]
            stop_mid = _level_at_runs(runs, clocks, t_start + (1 + payload + 0.5) * t_bit)

            # Verify interior edges sit on the bit grid.
            byte_end = t_start + (1 + payload + 0.35) * t_bit
            edge_ks = [0]
            edge_ts = [t_start]
            j = idx + 1
            bad_edge = False
            while j < n_runs:
                tj = (runs[j][1] - 0.5) * clocks
                if tj > byte_end:
                    break
                kj = round((tj - t_start) / t_bit)
                if kj < 1 or kj > 1 + payload or abs((tj - t_start) / t_bit - kj) > edge_tol:
                    bad_edge = True
                    break
                edge_ks.append(kj)
                edge_ts.append(tj)
                j += 1

            if stop_mid != 1 or bad_edge:
                frame_faults += 1
                if frame_faults > 25 and frame_faults > len(bvals):
                    return None
                nxt = _next_falling_edge(runs, clocks, idx + 1, t_start + (1 + payload + 0.5) * t_bit)
                if nxt is None:
                    break
                idx, t_start = nxt
                continue

            if has_par and (sum(bits) & 1) != want_par:
                par_faults += 1
                nxt = _next_falling_edge(runs, clocks, idx + 1, t_start + (1 + payload + 0.7) * t_bit)
                if nxt is None:
                    break
                idx, t_start = nxt
                continue

            if has_par:
                par_bits.add(bits[-1])
            if len(edge_ks) >= 2:
                mk = sum(edge_ks) / len(edge_ks)
                mt = sum(edge_ts) / len(edge_ts)
                for kj, tj in zip(edge_ks, edge_ts):
                    dk = kj - mk
                    ols_num += dk * (tj - mt)
                    ols_den += dk * dk

            val = 0
            for k in range(data_bits):
                if bits[k]:
                    val |= 1 << k
            bvals.append(val)

            nxt = _next_falling_edge(runs, clocks, idx + 1, t_start + (1 + payload + 0.7) * t_bit)
            if nxt is None:
                break
            idx, t_next = nxt
            gap = (t_next - (t_start + (1 + payload) * t_bit)) / t_bit
            if gap < 0.72:
                frame_faults += 1
                t_start = t_next
                continue
            gaps.append(gap)
            t_start = t_next

        if not bvals and (par_faults + frame_faults) == 0:
            return None
        return len(bvals), bvals, gaps, par_bits, ols_num, ols_den, par_faults, frame_faults

    @staticmethod
    def _bits_to_int(bits):
        v = 0
        for b in bits:
            v = (v << 1) | b
        return v

    @staticmethod
    def _diff(syms, first_flip):
        out = [syms[0] ^ first_flip]
        for k in range(1, len(syms)):
            out.append(syms[k] ^ syms[k - 1])
        return out
