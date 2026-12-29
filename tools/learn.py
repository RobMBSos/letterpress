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
    """Attempts to lock a 10BASE-T half-bit grid (~3.0 clocks) onto runs[start_i:end_i].

    Returns (t_half, halves, bit_phase, start_lvl) or None.
    """
    edges = [(runs[j][1] - 0.5) * clocks for j in range(start_i, end_i + 1)]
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
            ks = [round((t - t0) / th_try) for t in probe]
            k0 = ks[0]
            if k0:
                ks = [x - k0 for x in ks]
            dks = [ks[j] - ks[j - 1] for j in range(1, len(ks))]
            if any(d not in (1, 2) for d in dks):
                continue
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
            if best_cand is None or span < best_cand[0]:
                best_cand = (span, t0_mid, th_f)
    if best_cand is None:
        return None

    _, t0, _ = best_cand
    th = 3.0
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

    if repairs > 0.02 * len(edges):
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
    # Try both polarities: standard (0->1 is 1) and inverted (1->0 is 1).
    for polarity, one_end in (("standard", 1), ("inverted", 0)):
        seq = list(halves[bit_phase:])
        # If frame ended on a bit whose second half merged with TP_IDL, append one final half-bit.
        if has_tail_idle and len(seq) % 2 == 1:
            seq.append(1 - seq[-1])
        nbits = len(seq) // 2
        if nbits < 30:
            continue
        bits = [1 if seq[2 * m + 1] == one_end else 0 for m in range(nbits)]

        # Search for >= 16 alternating 1,0 bits ending with 1,1 (SFD).
        for idx in range(16, min(nbits - 1, 90)):
            if bits[idx] == 1 and bits[idx - 1] == 1:
                alt = 0
                k = idx - 1
                while k >= 1 and bits[k - 1] == (1 - bits[k]):
                    alt += 1
                    k -= 1
                if alt >= 16:
                    body_bits = bits[idx + 1 :]
                    # Complete frame check with CRC-32.
                    if has_tail_idle and len(body_bits) >= 64 * 8 and len(body_bits) % 8 == 0:
                        body = _bits_to_bytes_lsb(body_bits)
                        if zlib.crc32(body[:-4]).to_bytes(4, "little") == body[-4:]:
                            return "crc", polarity, nbits
                    # Even without CRC (frame cut off), SFD confirms polarity.
                    return "sfd", polarity, nbits
    return None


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
        final_pass = len(self._recs) >= MAX_RECORDINGS or self._real_recs >= 10

        wants = []
        partial = None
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
        self.why = self._drawn_why

    def _try_ethernet(self, interior, final_pass):
        """Recognizes 10BASE-T Manchester (10 Mb/s, IEEE 802.3)."""
        fine_recs = [(c, ns, r) for c, ns, r in self._recs if c == 2 and len(r) > 30]
        if not fine_recs:
            return ("none",)

        ths = []
        total_bits = 0
        crc_frames = 0
        polarities = set()
        good_bursts = 0
        bad_bursts = 0

        for clocks, _, runs in fine_recs:
            # Split into active bursts separated by steady runs >= 12 clocks (>= 6 samples).
            idle_idx = [i for i, (_, _, length) in enumerate(runs) if length * clocks >= 12]
            bounds = [-1] + idle_idx + [len(runs)]
            for a, b in zip(bounds, bounds[1:]):
                s_i = a + 1
                e_i = b - 1
                # Skip leading/trailing runs that are cut by recording edges (start at s_i+1 if s_i==0).
                if s_i == 0:
                    s_i = 1
                if e_i >= len(runs) - 1:
                    e_i = len(runs) - 2
                if e_i - s_i < 29:
                    continue
                dec = _decode_manchester_burst(runs, clocks, s_i, e_i)
                if dec is None:
                    bad_bursts += 1
                    continue
                good_bursts += 1
                th, halves, bit_phase, _ = dec
                ths.append(th)
                total_bits += (len(halves) - bit_phase) // 2
                has_tail_idle = b < len(runs)
                chk = _check_ethernet_frame(halves, bit_phase, has_tail_idle)
                if chk is not None:
                    kind, pol, _ = chk
                    polarities.add(pol)
                    if kind == "crc":
                        crc_frames += 1

        if good_bursts == 0 or bad_bursts > good_bursts:
            return ("none",)

        half_clk = _median(ths)
        bit_rate = CLOCK_HZ / (2.0 * half_clk)
        half_ns = half_clk * CLOCK_NS
        pol = next(iter(polarities)) if len(polarities) == 1 else None
        unknown = []
        if crc_frames > 0:
            unknown.append("differential voltage and link integrity pulses (not seen on a 1-bit wire)")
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
                "unknown": unknown,
            }
            why = (
                f"10BASE-T Manchester at {bit_rate / 1e6:.3f} Mb/s ({half_ns:.1f} ns half-bit), "
                f"preamble, SFD and CRC-32 verified across {crc_frames} frame(s)"
            )
            return ("found", info, why)

        if pol is None:
            unknown.append("bit polarity (rising edge could be 0 or 1 without preamble or CRC-32)")
        unknown.append("frame boundaries and CRC-32 (no complete frame fit inside one recording)")
        info = {
            "name": "10BASE-T",
            "measured": {
                "bit_rate": round(bit_rate, 1),
                "half_bit_ns": round(half_ns, 2),
                "frames": 0,
                "crc_verified": False,
                "polarity": pol,
                "bits_seen": total_bits,
            },
            "unknown": unknown,
        }
        why = f"10BASE-T Manchester at {bit_rate / 1e6:.3f} Mb/s ({total_bits} bits, no complete frame seen)"
        # Try up to 4 fine recordings to catch a full frame with preamble and CRC-32.
        if len(fine_recs) < 4 and not final_pass:
            return ("partial", info, why, 2)
        if total_bits >= 200:
            return ("found", info, why)
        return ("none",)

    def _try_ws2812(self, interior, final_pass):
        """Recognizes WS2812 800 kb/s single-wire LED strip signalling."""
        usable = [(c, ns, r) for c, ns, r in self._recs if c <= 8 and len(r) > 8]
        if not usable:
            return ("none",)

        highs = []
        periods = []
        pairs = []       # (high_clk, low_clk) for non-reset bits
        resets = []
        frame_bits = []
        bad_long_high = 0
        bad_mid_low = 0

        for clocks, _, runs in usable:
            # Examine interior runs (1 .. len-2). Also track boundary low runs >= 2700 clocks as resets.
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
                    if dur > 68.0 or dur < 10.0:
                        bad_long_high += 1
                    else:
                        highs.append(dur)
                        if i + 1 < len(runs) - 1:
                            low_dur = runs[i + 1][2] * clocks
                            if low_dur >= 2700.0:
                                pass
                            elif low_dur > 110.0:
                                bad_mid_low += 1
                            else:
                                periods.append(dur + low_dur)
                                pairs.append((dur, low_dur))
            # Complete frames between two reset pauses.
            for a, b in zip(reset_positions, reset_positions[1:]):
                n_high = sum(1 for k in range(a + 1, b) if runs[k][0] == 1)
                if n_high >= 24:
                    frame_bits.append(n_high)

        if len(periods) < 20 or bad_long_high > 0 or bad_mid_low > 0:
            return ("none",)

        t_bit = _median(periods)
        if not (58.0 <= t_bit <= 92.0):
            return ("none",)
        if sum(abs(p - t_bit) <= 0.22 * t_bit for p in periods) < 0.98 * len(periods):
            return ("none",)

        c0, c1, g0, g1 = _cluster_two(highs)
        has_both = len(g0) >= 3 and len(g1) >= 3 and (c1 - c0) >= 0.22 * t_bit
        if has_both:
            if not (0.18 * t_bit <= c0 <= 0.44 * t_bit and 0.54 * t_bit <= c1 <= 0.82 * t_bit):
                return ("none",)
            tight = sum(min(abs(h - c0), abs(h - c1)) <= 0.16 * t_bit for h in highs)
            if tight < 0.98 * len(highs):
                return ("none",)
            # Verify low times complement high times (constant period, not pulse-distance).
            low0 = [lo for hi, lo in pairs if abs(hi - c0) <= abs(hi - c1)]
            low1 = [lo for hi, lo in pairs if abs(hi - c1) < abs(hi - c0)]
            if not low0 or not low1:
                return ("none",)
            t0l = sum(low0) / len(low0)
            t1l = sum(low1) / len(low1)
            if t0l <= t1l + 0.15 * t_bit:
                return ("none",)
            t0h, t1h = c0, c1
        else:
            # Uniform bits (e.g. all-black or all-white) only accepted with clear reset pauses and 24-bit frames.
            if not (resets and frame_bits and all(nb % 24 == 0 for nb in frame_bits)):
                return ("none",)
            mean_h = sum(highs) / len(highs)
            if 0.18 * t_bit <= mean_h <= 0.44 * t_bit:
                t0h, t0l, t1h, t1l = mean_h, t_bit - mean_h, None, None
            elif 0.54 * t_bit <= mean_h <= 0.82 * t_bit:
                t0h, t0l, t1h, t1l = None, None, mean_h, t_bit - mean_h
            else:
                return ("none",)

        # Refine bit period across contiguous pulse trains by OLS on rising edges.
        num = 0.0
        den = 0.0
        for clocks, _, runs in usable:
            rises = []
            for i in range(1, len(runs) - 1):
                lvl, start, length = runs[i]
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
        have_clocks = {c for c, _, _ in usable}
        if not final_pass and 8 not in have_clocks:
            nxt = 8 if 4 in have_clocks else 4
            return ("partial", info, why, nxt)
        return ("found", info, why)

    def _try_nec(self, interior, final_pass):
        """Recognizes NEC infrared after the demodulator (9 ms leader, 4.5 ms space, 32 bits)."""
        # Check if runs are in the NEC timescale (~562.5 us mark or ~9 ms leader).
        durs = [dur for _, dur, _ in interior]
        nec_marks = [d for d in durs if 22_000.0 <= d <= 48_000.0]
        nec_leads = [d for d in durs if 420_000.0 <= d <= 660_000.0]
        if not nec_marks and not nec_leads:
            return ("none",)

        # Need a recording long enough to hold a full 67.5 ms NEC frame (>= 100 ms = 6,000,000 clocks).
        wide_recs = [(c, ns, r) for c, ns, r in self._recs if ns * c >= 5_500_000 and c <= 2048]
        if not wide_recs:
            if final_pass:
                return ("none",)
            return ("want", 1024, "capturing a full NEC infrared frame")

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
                        sp_lvl, _, sp_len = runs[i + 1]
                        sp_dur = sp_len * clocks
                        # Repeat code: ~2.25 ms space + 1 short mark + long idle.
                        if sp_lvl == space_lvl and 100_000.0 <= sp_dur <= 175_000.0:
                            m_lvl, _, m_len = runs[i + 2]
                            m_dur = m_len * clocks
                            if m_lvl == mark_lvl and 22_000.0 <= m_dur <= 48_000.0:
                                if i + 3 >= n or runs[i + 3][2] * clocks >= 300_000.0:
                                    repeats += 1
                                    i += 3
                                    continue
                        # Data frame: ~4.5 ms space + 32 (mark, space) + stop mark.
                        if sp_lvl == space_lvl and 210_000.0 <= sp_dur <= 330_000.0 and i + 66 < n:
                            m_durs = [runs[i + 2 + 2 * k][2] * clocks for k in range(33)]
                            s_durs = [runs[i + 3 + 2 * k][2] * clocks for k in range(32)]
                            t_u = _median(m_durs)
                            if 22_000.0 <= t_u <= 48_000.0 and all(abs(m - t_u) <= 0.25 * t_u for m in m_durs):
                                bits = []
                                ok = True
                                z_sp = []
                                o_sp = []
                                for s in s_durs:
                                    if 0.65 * t_u <= s <= 1.45 * t_u:
                                        bits.append(0)
                                        z_sp.append(s)
                                    elif 2.2 * t_u <= s <= 3.8 * t_u:
                                        bits.append(1)
                                        o_sp.append(s)
                                    else:
                                        ok = False
                                        break
                                # After the 33rd mark, expect idle >= 5 ms (or end of recording).
                                after_ok = (i + 67 >= n) or (runs[i + 67][2] * clocks >= 300_000.0)
                                if ok and after_ok:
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
                zs_us = (sum(zero_spaces) / len(zero_spaces)) * CLOCK_NS / 1e3 if zero_spaces else unit_us
                os_us = (sum(one_spaces) / len(one_spaces)) * CLOCK_NS / 1e3 if one_spaces else 3.0 * unit_us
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
                return ("partial", info, why, 1024)

        # If we saw a repeat code or leader marks without a full frame yet, widen to 480 ms (clocks=2048).
        if not final_pass and not any(c == 2048 for c, _, _ in self._recs):
            return ("want", 2048, "capturing a full NEC infrared frame")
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

        # Use median of the shortest cluster to avoid bias from slightly wider runs.
        c1 = [d for d in all_durs if d <= 1.45 * d_min]
        u = _median(c1)
        c1 = [d for d in all_durs if 0.72 * u <= d <= 1.32 * u]
        if c1:
            u = _median(c1)
        if u < 16.0 or u > 60_000.0:
            return ("none",)

        opt_clocks = _power_of_two_clocks(u, min_samples=10.0, max_clocks=4096)
        # If we have very few runs so far (e.g. slow baud at clocks=2), capture a wider window first.
        if len(zero_durs) < 25 and not final_pass and not any(c == opt_clocks for c, _, _ in self._recs):
            if max(zero_durs) <= 11.5 * u:
                return ("want", opt_clocks, "capturing more UART characters")

        # UART low runs cannot exceed 10 bits (start + 8 zero data + 1 zero parity).
        if max(zero_durs) > 10.7 * u:
            return ("none",)

        # Refine T_bit using fine-resolution 0-runs (each is an exact integer multiple 1..10 of T_bit).
        fine_z = [dur for lvl, dur, c in interior if lvl == 0 and (u / c) >= 6.0]
        use_z = fine_z if len(fine_z) >= 12 else zero_durs
        t_bit = u
        for _ in range(2):
            k_sum = 0
            d_sum = 0.0
            bad_z = 0
            for d in use_z:
                k = max(1, round(d / t_bit))
                if k > 10 or abs(d / t_bit - k) > 0.30:
                    bad_z += 1
                else:
                    k_sum += k
                    d_sum += d
            if bad_z > 0.05 * len(use_z) or k_sum == 0:
                return ("none",)
            t_bit = d_sum / k_sum

        opt_clocks = _power_of_two_clocks(t_bit, min_samples=10.0, max_clocks=4096)
        fine_recs = [
            (c, ns, r)
            for c, ns, r in self._recs
            if (t_bit / c) >= 6.0 and (ns * c) >= 60.0 * t_bit and len(r) >= 20
        ]
        good_recs = fine_recs or [
            (c, ns, r)
            for c, ns, r in self._recs
            if (t_bit / c) >= 4.0 and (ns * c) >= 35.0 * t_bit and len(r) >= 14
        ]
        if not good_recs:
            if final_pass:
                return ("none",)
            return ("want", opt_clocks, "capturing more UART characters")

        # Try all 5 standard (data_bits, parity) formats.
        formats = (
            (8, "even"),
            (8, "odd"),
            (8, "none"),
            (7, "even"),
            (7, "odd"),
        )
        results = {}
        for data_bits, parity in formats:
            parsed = self._parse_uart_format(good_recs, t_bit, data_bits, parity)
            if parsed is not None:
                results[(data_bits, parity)] = parsed

        if not results:
            # If we haven't sampled at opt_clocks yet (e.g. window was too short for sync), try once.
            if not final_pass and not any(c == opt_clocks for c, _, _ in self._recs) and len(self._recs) < 12:
                return ("want", opt_clocks, "measuring UART framing")
            return ("none",)

        # Check if we need more bytes to reliably distinguish parity and stop bits.
        best_count = max(v["count"] for v in results.values())
        if best_count < 16 and not final_pass:
            return ("want", opt_clocks, "collecting more UART bytes to confirm parity and stop bits")

        # Select winning (data_bits, parity).
        winner = None
        for fmt in ((8, "even"), (8, "odd")):
            if fmt in results and results[fmt]["count"] >= 12 and results[fmt]["parity_varies"]:
                winner = fmt
                break
        if winner is None:
            for fmt in ((7, "even"), (7, "odd")):
                if fmt in results and results[fmt]["count"] >= 20 and results[fmt]["parity_varies"]:
                    winner = fmt
                    break
        if winner is None and (8, "none") in results and results[(8, "none")]["count"] >= 12:
            winner = (8, "none")
        if winner is None:
            return ("none",)

        res = results[winner]
        data_bits, parity = winner
        # Reject plain square waves / constant characters.
        if res["distinct"] < 4:
            return ("none",)

        t_refined = res["t_bit"]
        baud = CLOCK_HZ / t_refined
        bit_ns = t_refined * CLOCK_NS

        # Determine stop bits from measured high gaps after payload.
        gaps = res["gaps"]
        stop_bits = None
        unknown = ["bit order (cannot be proved from data alone; standard UART is LSB first)"]
        if gaps:
            min_gap = min(gaps)
            near_1 = sum(0.78 <= g <= 1.25 for g in gaps)
            near_15 = sum(1.30 <= g <= 1.75 for g in gaps)
            near_2 = sum(1.78 <= g <= 2.25 for g in gaps)
            if near_1 >= 2 and min_gap >= 0.72:
                stop_bits = 1
            elif near_1 == 1 and near_2 == 0 and len(gaps) <= 6 and min_gap >= 0.72:
                stop_bits = 1
            elif near_15 >= 3 and min_gap >= 1.25:
                stop_bits = 1.5
            elif near_2 >= 3 and min_gap >= 1.72:
                stop_bits = 2
                unknown.append("2 stop bits back-to-back cannot be told from 1 stop bit with 1 idle bit")
            else:
                stop_bits = None
                unknown.append("stop bits (all gaps were longer than 2 bits, so 1 and 2 stop bits look the same)")
        else:
            unknown.append("stop bits (too few consecutive bytes to measure inter-byte gap)")

        if parity == "none":
            unknown.append("framing beyond bytes (no parity or check sum on the wire)")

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
        if stop_bits is None and res["count"] < 24 and not final_pass:
            return ("partial", info, why, opt_clocks)
        return ("found", info, why)

    def _parse_uart_format(self, recs, t_bit, data_bits, parity):
        """Parses UART bytes across recordings for one (data_bits, parity) format.

        Returns dict with count, distinct, gaps, parity_varies, t_bit; or None if framing fails.
        """
        has_par = parity != "none"
        payload = data_bits + (1 if has_par else 0)
        want_par = 0 if parity == "even" else 1

        all_bytes = []
        all_gaps = []
        par_bits = set()
        ols_num = 0.0
        ols_den = 0.0
        total_rec_ok = 0

        for clocks, nsamples, runs in recs:
            win_end = nsamples * clocks
            # Find candidate starting falling edges (either after a >= 10.5-bit idle, or first 14 falling edges).
            idle_starts = []
            for i in range(1, len(runs) - 1):
                if runs[i][0] == 0 and runs[i - 1][0] == 1 and runs[i - 1][2] * clocks >= 10.5 * t_bit:
                    idle_starts.append(i)
                    break
            idle_synced = bool(idle_starts)
            if idle_synced:
                cand_starts = idle_starts
            else:
                cand_starts = [i for i in range(1, min(len(runs) - 1, 30)) if runs[i][0] == 0][:14]

            best_rec = None
            for start_i in cand_starts:
                parsed = self._walk_uart_rec(runs, clocks, win_end, start_i, t_bit, data_bits, payload, has_par, want_par)
                if parsed is not None:
                    if best_rec is None or parsed[0] > best_rec[0]:
                        best_rec = parsed
            if best_rec is None:
                return None
            cnt, bvals, gaps, pbits, num, den = best_rec
            if cnt == 0:
                continue
            # When synced inside a continuous stream without an idle pause, drop the first 2 gaps
            # in case the first candidate edge started mid-byte before re-syncing.
            if not idle_synced and len(gaps) > 4:
                gaps = gaps[2:]
            total_rec_ok += 1
            all_bytes.extend(bvals)
            all_gaps.extend(gaps)
            par_bits.update(pbits)
            ols_num += num
            ols_den += den

        if total_rec_ok == 0 or len(all_bytes) < 6:
            return None
        t_ref = ols_num / ols_den if ols_den > 0.0 else t_bit
        if abs(t_ref - t_bit) > 0.05 * t_bit:
            t_ref = t_bit
        return {
            "count": len(all_bytes),
            "distinct": len(set(all_bytes)),
            "gaps": all_gaps,
            "parity_varies": len(par_bits) == 2,
            "t_bit": t_ref,
        }

    def _walk_uart_rec(self, runs, clocks, win_end, start_i, t_bit, data_bits, payload, has_par, want_par):
        """Walks one recording from falling edge start_i. Returns (count, bytes, gaps, par_bits, num, den) or None."""
        bvals = []
        gaps = []
        par_bits = set()
        ols_num = 0.0
        ols_den = 0.0
        n_runs = len(runs)
        idx = start_i
        t_start = (runs[idx][1] - 0.5) * clocks
        need_end = (1 + payload + 1) * t_bit

        while t_start + need_end < win_end - clocks:
            # Sample start bit, payload bits, and first stop bit.
            if _level_at_runs(runs, clocks, t_start + 0.5 * t_bit) != 0:
                return None
            bits = []
            for k in range(1, payload + 1):
                bits.append(_level_at_runs(runs, clocks, t_start + (k + 0.5) * t_bit))
            # Stop bit must stay high across its center.
            stop_t0 = t_start + (1 + payload + 0.2) * t_bit
            stop_t1 = t_start + (1 + payload + 0.8) * t_bit
            if _level_at_runs(runs, clocks, stop_t0) != 1 or _level_at_runs(runs, clocks, stop_t1) != 1:
                return None

            if has_par:
                if (sum(bits) & 1) != want_par:
                    return None
                par_bits.add(bits[-1])

            # Verify every edge inside [t_start, t_start + (1 + payload) * t_bit] sits on the bit grid.
            edge_tol = min(0.36, 0.25 + 0.6 * clocks / t_bit)
            byte_end = t_start + (1 + payload + 0.35) * t_bit
            edge_ks = [0]
            edge_ts = [t_start]
            j = idx + 1
            while j < n_runs:
                tj = (runs[j][1] - 0.5) * clocks
                if tj > byte_end:
                    break
                kj = round((tj - t_start) / t_bit)
                if kj < 1 or kj > 1 + payload or abs((tj - t_start) / t_bit - kj) > edge_tol:
                    return None
                edge_ks.append(kj)
                edge_ts.append(tj)
                j += 1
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

            # Advance to next falling edge at or after t_start + (1 + payload + 0.7) * t_bit.
            nxt = _next_falling_edge(runs, clocks, idx + 1, t_start + (1 + payload + 0.7) * t_bit)
            if nxt is None:
                break
            idx, t_next = nxt
            gap = (t_next - (t_start + (1 + payload) * t_bit)) / t_bit
            if gap < 0.72:
                return None
            gaps.append(gap)
            t_start = t_next

        if not bvals:
            return None
        return len(bvals), bvals, gaps, par_bits, ols_num, ols_den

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
