#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Learns an unknown line code by listening to recordings made by the chip.

    ear = learn.Ear()
    while (clocks := ear.wants()) is not None:
        ear.hear(clocks, words)
    drawing = ear.answer()
    print(ear.why)

Pure Python, standard library only. Never guesses when it cannot be sure:
a wrong answer is worse than None.
"""

MAX_RECORDINGS = 40
# (cells, allowed ticks in descending order) from the line-code family.
TICKS_FOR_CELLS = {
    2: (8, 6, 5, 4),
    3: (5, 4),
    4: (4,),
}
# Valid total bit counts L = 16 * words + crc_bits (words 1..4, crc_bits 8/12/16).
VALID_L = (24, 28, 32, 40, 44, 48, 56, 60, 64, 72, 76, 80)

# Precomputed LSB-first run-length table for every byte 0..255.
def _make_byte_runs():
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


def _power_of_two_clocks(cell_clocks, min_samples=8.0, max_clocks=32):
    """Largest power of two (at least 2) that keeps at least min_samples samples per cell."""
    target = cell_clocks / min_samples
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
                        if len(good) >= len(vals) - 1 and len(good) / len(vals) >= 0.96 and len(set(good)) >= min_distinct:
                            return "exact", cand ^ (1 << crc_bits), len(good)
    return "none", deg, 0


class Ear:
    """Listens to chip recordings of an unknown wire and works out its line code."""

    def __init__(self):
        self._recs = []          # list of (clocks, nsamples, runs)
        self._next_clocks = 2
        self._done = False
        self._drawing = None
        self.why = "no recordings yet"
        self._silent_probes = [16, 128, 1024, 8192]
        self._cell_hint = None
        self._no_rest_recs = 0
        self._failed_frame_recs = 0

    def wants(self):
        """Clocks between two samples for the next recording, or None when finished."""
        if self._done or len(self._recs) >= MAX_RECORDINGS:
            return None
        return self._next_clocks

    def hear(self, clocks, words):
        """Takes one recording: `clocks` between samples, `words` of 16 samples each."""
        runs = _runs_from_words(words)
        nsamples = len(words) * 16
        self._recs.append((clocks, nsamples, runs))
        self._analyse()

    def answer(self):
        """The learned drawing dict, or None when the ear is not sure."""
        return dict(self._drawing) if self._drawing is not None else None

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
            if len(self._recs) >= 6:
                self._done = True
                self.why = "too few edges on the wire"
            else:
                self._next_clocks = min(self._next_clocks * 2, 1024)
                self.why = "waiting for more edges"
            return

        durs = sorted(dur for _, dur, _ in interior)
        # Reject high-rate noise or signals much faster than the family (min cell 10 clocks).
        fine_durs = sorted(dur for _, dur, c in interior if c == 2)
        if fine_durs and len(fine_durs) >= 30:
            p5 = fine_durs[max(0, len(fine_durs) // 20)]
            if p5 < 6.0:
                self._done = True
                self.why = "transitions are faster than any protocol in the family"
                return

        cands = self._candidate_cells(durs)
        if not cands:
            if len(self._recs) >= 4:
                self._done = True
                self.why = "run lengths are outside the family rate range"
            else:
                self._next_clocks = 2
                self.why = "measuring run lengths"
            return

        if self._cell_hint is None:
            self._cell_hint = cands[0]

        # Try solving with each candidate cell duration.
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
                return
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
            return

        if len(self._recs) >= MAX_RECORDINGS:
            self._done = True
            self._drawing = None
            if need_rests:
                self.why = "no inter-frame rests found on the wire"
            elif viable_frames >= 0 and viable_frames < 6:
                self.why = "too few complete frames to be sure"
            else:
                self.why = "the wire does not fit any protocol in the family"
            return

        # Decide next sample spacing or stop early on clear non-family wires.
        if need_rests:
            self._no_rest_recs += 1
            # A drawn.py frame is at most 32,800 clocks; a 16-clock recording covers 225,280 clocks.
            longest_win = max(ns * c for c, ns, _ in self._recs)
            max_possible_frame = min(36_000.0, 360.0 * self._cell_hint)
            if longest_win >= 2.5 * max_possible_frame and self._no_rest_recs >= 2:
                self._done = True
                self.why = "no inter-frame rests found (looks like a steady wave or unframed signal)"
                return
            # Step up clocks so a recording easily spans multiple full frames while keeping >= 7 samples/cell.
            target = _power_of_two_clocks(self._cell_hint, min_samples=7.0, max_clocks=32)
            if target <= self._next_clocks and self._cell_hint / (self._next_clocks * 2) >= 4.0:
                target = min(self._next_clocks * 2, 32)
            self._next_clocks = max(2, target)
            self.why = "looking for inter-frame rests"
            return

        if need_more or viable_frames >= 0:
            target = _power_of_two_clocks(self._cell_hint, min_samples=7.0, max_clocks=32)
            # If no complete frames fit in the last window, step up clocks while keeping >= 5 samples/cell.
            last_c, _, _ = self._recs[-1]
            if viable_frames == 0 and self._cell_hint / (last_c * 2) >= 5.0:
                target = max(target, min(last_c * 2, 32))
            self._next_clocks = target
            self.why = "collecting more frames to confirm the check sum"
            return

        # We have complete frames, and every candidate failed to fit the family.
        self._failed_frame_recs += 1
        if failed_frames >= 24 or (failed_frames >= 12 and self._failed_frame_recs >= 3) or self._failed_frame_recs >= 6:
            self._done = True
            self.why = "the wire does not fit any protocol in the family"
            return
        self._next_clocks = _power_of_two_clocks(self._cell_hint, min_samples=7.0, max_clocks=32)
        self.why = "checking more frames"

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
        # Handle cells=4 with zero="0011", one="1100" where the shortest run may be 2 cells.
        if 9.0 <= u / 2.0 <= 105.0:
            out.append(u / 2.0)
        # Also check a secondary cluster near the 5th percentile in case of a rare short pulse.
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

        # Pass 1: individual frame fits to find a clean global cell duration.
        fits = []
        for clocks, edges in raw_frames:
            fit = _fit_frame(edges, c_est)
            if fit is not None and fit[3] < 0.35:
                fits.append((clocks, edges, fit))
        if not fits:
            return "bad_grid", len(raw_frames), 0.0, []

        c_vals = sorted(f[2][1] for f in fits)
        c_med = c_vals[len(c_vals) // 2]

        # Pass 2: pooled OLS for c_global across clean frames, weighted by sampling precision.
        c_global = self._pooled_cell_clocks(fits, c_med)
        if c_global is None:
            return "bad_grid", len(raw_frames), 0.0, []

        # Pass 3: snap every frame onto c_global and decode its cell string.
        snapped = []
        for clocks, edges in raw_frames:
            snap = _snap_frame(edges, c_global)
            if snap is not None and snap[2] < 0.32:
                t0, ks, max_err = snap
                snapped.append((clocks, edges, t0, ks, max_err))

        if len(snapped) < 0.9 * len(raw_frames):
            return "bad_grid", len(raw_frames), c_global, []

        # Final pooled OLS on snapped frames for maximum rate accuracy.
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

        # Build cell strings starting from cell 0 (first non-idle cell of start).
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

        # Check start letter (position 0): must be consistent across frames.
        start_counts = {}
        for letters, _ in frames:
            st = letters[0]
            start_counts[st] = start_counts.get(st, 0) + 1
        start, st_cnt = max(start_counts.items(), key=lambda kv: kv[1])
        if st_cnt < 0.95 * len(frames) or not _start_ok(start, quiet):
            return ("none",)

        # Identify the two data letters from positions 1..23 (always inside data+CRC).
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
            # Check that matching frames have start, length letters in {A, B}, constant end, then idle.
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

            # End letter at position length + 1 must be constant and distinct from start, A, B.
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

            # Verify positions 1..length-1 vary (not a constant pattern).
            varying = 0
            for p in range(1, length):
                seen_p = {letters[p] for letters, _ in matched}
                if len(seen_p) == 2:
                    varying += 1
            if varying < length // 2:
                continue

            # Convert each frame to binary symbols (0 for pat_a, 1 for pat_b).
            syms = [[0 if letters[p] == pat_a else 1 for p in range(1, length + 1)] for letters, _ in matched]
            errs = [err for _, err in matched]

            # Test all 4 (code, zero, one) interpretations.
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

            # Check algebraic ambiguity for plain mode: G(x) divides (x^L - 1)/(x - 1).
            for code, zero, one, poly, _, _ in exact:
                if code == "plain":
                    g_full = (1 << crc_bits) | poly
                    if _gf2_mod((1 << length) - 1, g_full) == 0:
                        return (
                            "ambiguous",
                            "zero and one cannot be told apart because the check sum accepts inverted frames",
                        )

            if pending > 0:
                need_more = True
                continue

            if len(exact) > 1:
                ambiguous_why = "more than one code or polarity fits the frames"
                continue

            if len(exact) == 1:
                code, zero, one, poly, vals, cnt = exact[0]
                # Reject degenerate repeating streams with very low linear rank.
                if _gf2_rank(vals) < min(len(set(vals)), 8):
                    continue

                out_cells, out_ticks, out_c = cells, ticks, c_global
                out_z, out_o, out_s, out_e = zero, one, start, end
                # Reduce doubled cells=4 drawings to equivalent cells=2 drawings.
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
