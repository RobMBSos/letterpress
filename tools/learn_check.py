#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Checks tools/learn.py on drawn protocols, arbitrary rates, and non-family wires.

    python3 tools/learn_check.py --seed dev-1 --count 100
    python3 tools/learn_check.py --seed dev-1 --count 300 --any-rate
"""

import argparse
from bisect import bisect_right
from collections import Counter
from math import gcd
from pathlib import Path
import random
import subprocess
import sys
import time
import types
import zlib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "test"))

import drawn
import learn
import standards

REQUIRED_KEYS = (
    "cells", "ticks", "rate", "idle", "zero", "one", "start", "end",
    "code", "crc_bits", "crc", "words",
)


def is_plain_ambiguous(protocol):
    """True when plain code and G(x) divides (x^L - 1)/(x - 1), so zero and one cannot be told apart."""
    if protocol["code"] != "plain":
        return False
    length = 16 * protocol["words"] + protocol["crc_bits"]
    g = (1 << protocol["crc_bits"]) | protocol["crc"]
    rem = (1 << length) - 1
    deg = protocol["crc_bits"]
    while rem.bit_length() - 1 >= deg:
        rem ^= g << (rem.bit_length() - 1 - deg)
    return rem == 0


def draw_any_rate(rng):
    """Draws a protocol from the family with any continuous rate in [2.5, 25] clocks/tick."""
    p = drawn.draw(rng)
    cells, ticks = p["cells"], p["ticks"]
    min_clocks = max(2.5, 24.0 / (cells * ticks))
    # Log-uniform over [min_clocks, 25.0] to cover fast and slow rates evenly.
    clocks = min_clocks * ((25.0 / min_clocks) ** rng.random())
    p["rate"] = round(65536.0 / clocks)
    return p


class DrawnWire:
    """Simulates an endless drawn-family wire with random data and non-integer-tick rests."""

    def __init__(self, protocol, rng, gap_range=(3.0, 10.0)):
        self.protocol = protocol
        self.rng = rng
        self.gap_range = gap_range
        self.tick_clocks = (65536.0 / protocol["rate"]) * (1.0 + protocol["offset"])
        self.cell_clocks = self.tick_clocks * protocol["ticks"]
        self.letter_clocks = self.cell_clocks * protocol["cells"]
        self.shake_clocks = protocol["shake"] * self.tick_clocks

    def record(self, clocks, word_count=880):
        """Records word_count 16-bit words starting at an arbitrary moment on the wire."""
        nsamples = word_count * 16
        window = nsamples * clocks
        p = self.protocol
        idle = p["idle"]
        frame_letters = 2 + 16 * p["words"] + p["crc_bits"]
        frame_clocks = frame_letters * self.letter_clocks

        # Start one frame+rest before t = 0 so t = 0 lands at a completely arbitrary phase.
        t = -self.rng.uniform(0.0, frame_clocks + self.gap_range[1] * self.letter_clocks)
        times = []
        levels = []
        cur = idle

        while t < window + self.letter_clocks:
            words = [self.rng.getrandbits(16) for _ in range(p["words"])]
            letters = drawn.letters_of(p, words)
            cell_seq = [int(c) for name in letters for c in p[name]]
            for k, lvl in enumerate(cell_seq):
                if lvl != cur:
                    et = t + k * self.cell_clocks + self.rng.uniform(-1.0, 1.0) * self.shake_clocks
                    if times and et <= times[-1]:
                        et = times[-1] + 1e-6
                    times.append(et)
                    levels.append(lvl)
                    cur = lvl
            if cur != idle:
                et = t + len(cell_seq) * self.cell_clocks + self.rng.uniform(-1.0, 1.0) * self.shake_clocks
                if times and et <= times[-1]:
                    et = times[-1] + 1e-6
                times.append(et)
                levels.append(idle)
                cur = idle
            gap_letters = self.rng.uniform(*self.gap_range)
            t += (len(cell_seq) / p["cells"] + gap_letters) * self.letter_clocks

        return sample_trace(times, levels, idle, clocks, word_count)


def sample_trace(times, levels, init_level, clocks, word_count=880):
    """Samples a continuous edge trace (times in clocks, levels) every `clocks` clocks."""
    nsamples = word_count * 16
    # Advance through edges in O(nsamples + len(times)) instead of binary search per sample.
    out = [0] * word_count
    n_edges = len(times)
    idx = bisect_right(times, 0.0)
    lvl = levels[idx - 1] if idx > 0 else init_level
    next_t = times[idx] if idx < n_edges else float("inf")
    t = 0.0
    step = float(clocks)
    for w_i in range(word_count):
        word = 0
        for b in range(16):
            while t >= next_t:
                lvl = levels[idx]
                idx += 1
                next_t = times[idx] if idx < n_edges else float("inf")
            if lvl:
                word |= 1 << b
            t += step
        out[w_i] = word
    return out


def expand_pattern(pat, factor):
    return "".join(c * factor for c in pat)


def drawings_equivalent(learned, truth):
    """Checks whether `learned` puts the exact same levels on the wire as `truth` at its measured rate.

    Returns (ok, reason, rate_err).
    """
    if not isinstance(learned, dict):
        return False, "not a dict", 0.0
    for k in REQUIRED_KEYS:
        if k not in learned:
            return False, f"missing key {k}", 0.0
    if (learned["cells"], learned["ticks"]) not in drawn.SHAPES:
        return False, f"invalid shape ({learned['cells']}, {learned['ticks']})", 0.0
    if learned["idle"] != truth["idle"]:
        return False, f"wrong idle {learned['idle']} != {truth['idle']}", 0.0
    if learned["code"] != truth["code"]:
        return False, f"wrong code {learned['code']} != {truth['code']}", 0.0
    if learned["words"] != truth["words"]:
        return False, f"wrong words {learned['words']} != {truth['words']}", 0.0
    if learned["crc_bits"] != truth["crc_bits"]:
        return False, f"wrong crc_bits {learned['crc_bits']} != {truth['crc_bits']}", 0.0
    if learned["crc"] != truth["crc"]:
        return False, f"wrong crc 0x{learned['crc']:x} != 0x{truth['crc']:x}", 0.0

    # Compare letter waveforms at their least common multiple of cells.
    c1, c2 = learned["cells"], truth["cells"]
    lcm = c1 * c2 // gcd(c1, c2)
    f1, f2 = lcm // c1, lcm // c2
    for name in drawn.NAMES:
        if expand_pattern(learned[name], f1) != expand_pattern(truth[name], f2):
            return False, f"wrong {name}: {learned[name]} vs {truth[name]}", 0.0

    # Compare measured letter duration against true sender letter duration.
    true_letter = truth["cells"] * truth["ticks"] * (65536.0 / truth["rate"]) * (1.0 + truth["offset"])
    got_letter = learned["cells"] * learned["ticks"] * (65536.0 / learned["rate"])
    rate_err = abs(got_letter - true_letter) / true_letter
    if rate_err > 0.005:
        return False, f"rate error {rate_err * 100:.3f}%", rate_err

    # Verify waveform, code, and CRC with drawn.read using truth's tick grid
    # (rate accuracy is already verified above; drawn.read has no clock tracking over 3 frames).
    check_rng = random.Random(12345)
    test_frames = [[check_rng.getrandbits(16) for _ in range(truth["words"])] for _ in range(3)]
    cells_seq = drawn.cells_of(learned, test_frames, gap=3)
    cell_ps = drawn.tick_ps(truth) * truth["ticks"] * truth["cells"] / learned["cells"]
    trace = [(0, learned["idle"])]
    cur = learned["idle"]
    lead = 4 * learned["cells"] * cell_ps
    for k, lvl in enumerate(cells_seq):
        if lvl != cur:
            trace.append((round(lead + k * cell_ps), lvl))
            cur = lvl
    res = drawn.read(truth, trace, test_frames, gap=3)
    if res["frames"] != len(test_frames) or res["wrong_ticks"] != 0:
        return False, f"drawn.read rejected learned frames: {res}", rate_err
    return True, "ok", rate_err


def run_ear(wire_fn):
    """Runs learn.Ear() against wire_fn(clocks) -> words. Returns (drawing, named, why, recs, elapsed)."""
    t0 = time.perf_counter()
    ear = learn.Ear()
    recs = 0
    while (clocks := ear.wants()) is not None:
        if not isinstance(clocks, int) or not 2 <= clocks <= 4096:
            raise AssertionError(f"invalid clocks {clocks!r} (must be integer 2..4096)")
        recs += 1
        if recs > 40:
            raise AssertionError("ear requested more than 40 recordings")
        words = wire_fn(clocks)
        ear.hear(clocks, words)
    if not isinstance(ear.why, str) or not ear.why.strip():
        raise AssertionError(f"missing or empty ear.why: {ear.why!r}")
    return ear.answer(), ear.name(), ear.why, recs, time.perf_counter() - t0


def negative_tests(seed="neg-1"):
    """Runs wires that MUST return None: flat, noise, square waves, and out-of-family codes."""
    rng = random.Random(seed)
    cases = []

    # 1. Flat wires
    cases.append(("flat_low", lambda c: [0x0000] * 880))
    cases.append(("flat_high", lambda c: [0xFFFF] * 880))

    # 2. Random bit noise
    cases.append(("random_bits", lambda c: [rng.getrandbits(16) for _ in range(880)]))

    # 3. Poisson edge noise at several average rates
    for mean_clocks in (15.0, 40.0, 120.0):
        def make_poisson(mc):
            def rec(clocks):
                window = 880 * 16 * clocks
                t, lvl = 0.0, rng.randrange(2)
                times, levels = [], []
                while t < window:
                    t += rng.expovariate(1.0 / mc)
                    lvl ^= 1
                    times.append(t)
                    levels.append(lvl)
                return sample_trace(times, levels, 0, clocks)
            return rec
        cases.append((f"poisson_{int(mean_clocks)}", make_poisson(mean_clocks)))

    # 4. Plain square waves (50% and asymmetric duty, multiple frequencies including 10BASE-T/WS2812 rates)
    for half_a, half_b in (
        (10.0, 10.0), (25.0, 25.0), (80.0, 80.0), (15.0, 45.0), (200.0, 200.0),
        (4.0, 4.0), (3.0, 3.0), (6.0, 6.0), (24.0, 51.0), (48.0, 27.0),
    ):
        def make_sq(a, b):
            def rec(clocks):
                window = 880 * 16 * clocks
                t = -rng.uniform(0.0, a + b)
                lvl = 0
                times, levels = [], []
                while t < window:
                    t += a if lvl == 0 else b
                    lvl ^= 1
                    times.append(t)
                    levels.append(lvl)
                return sample_trace(times, levels, 0, clocks)
            return rec
        cases.append((f"square_{int(half_a)}_{int(half_b)}", make_sq(half_a, half_b)))

    # 5. Out-of-family wires
    # 5a. Drawn wire with random bits instead of CRC
    base = drawn.draw(rng)
    def no_crc_rec(clocks):
        p = base
        tick_c = (65536.0 / p["rate"]) * (1.0 + p["offset"])
        cell_c = tick_c * p["ticks"]
        let_c = cell_c * p["cells"]
        window = 880 * 16 * clocks
        t, cur = -rng.uniform(0.0, 40 * let_c), p["idle"]
        times, levels = [], []
        n_bits = 16 * p["words"] + p["crc_bits"]
        while t < window + let_c:
            bits = [rng.randrange(2) for _ in range(n_bits)]
            out, last = ["start"], 0
            for bit in bits:
                last = last ^ bit if p["code"] == "change" else bit
                out.append(drawn.NAMES[last])
            out.append("end")
            cell_seq = [int(c) for name in out for c in p[name]]
            for k, lvl in enumerate(cell_seq):
                if lvl != cur:
                    times.append(t + k * cell_c)
                    levels.append(lvl)
                    cur = lvl
            if cur != p["idle"]:
                times.append(t + len(cell_seq) * cell_c)
                levels.append(p["idle"])
                cur = p["idle"]
            t += (len(cell_seq) / p["cells"] + rng.uniform(3.0, 10.0)) * let_c
        return sample_trace(times, levels, p["idle"], clocks)
    cases.append(("no_crc", no_crc_rec))

    # 5b. Non-zero CRC init (all ones)
    base2 = drawn.draw(rng)
    def ones_crc_rec(clocks):
        p = base2
        tick_c = (65536.0 / p["rate"]) * (1.0 + p["offset"])
        cell_c = tick_c * p["ticks"]
        let_c = cell_c * p["cells"]
        window = 880 * 16 * clocks
        t, cur = -rng.uniform(0.0, 40 * let_c), p["idle"]
        times, levels = [], []
        while t < window + let_c:
            bits = [rng.randrange(2) for _ in range(16 * p["words"])]
            size = p["crc_bits"]
            r = (1 << size) - 1
            for bit in bits:
                top = bit ^ r >> size - 1
                r = r << 1 & (1 << size) - 1
                if top:
                    r ^= p["crc"]
            bits += [r >> k & 1 for k in range(size - 1, -1, -1)]
            out, last = ["start"], 0
            for bit in bits:
                last = last ^ bit if p["code"] == "change" else bit
                out.append(drawn.NAMES[last])
            out.append("end")
            cell_seq = [int(c) for name in out for c in p[name]]
            for k, lvl in enumerate(cell_seq):
                if lvl != cur:
                    times.append(t + k * cell_c)
                    levels.append(lvl)
                    cur = lvl
            if cur != p["idle"]:
                times.append(t + len(cell_seq) * cell_c)
                levels.append(p["idle"])
                cur = p["idle"]
            t += (len(cell_seq) / p["cells"] + rng.uniform(3.0, 10.0)) * let_c
        return sample_trace(times, levels, p["idle"], clocks)
    cases.append(("nonzero_crc_init", ones_crc_rec))

    # 5c. Varying frame lengths (words alternates between 1 and 2)
    base3 = drawn.draw(rng)
    def var_len_rec(clocks):
        p = dict(base3)
        tick_c = (65536.0 / p["rate"]) * (1.0 + p["offset"])
        cell_c = tick_c * p["ticks"]
        let_c = cell_c * p["cells"]
        window = 880 * 16 * clocks
        t, cur = -rng.uniform(0.0, 40 * let_c), p["idle"]
        times, levels = [], []
        while t < window + let_c:
            w = rng.choice([1, 2])
            words = [rng.getrandbits(16) for _ in range(w)]
            letters = drawn.letters_of(p, words)
            cell_seq = [int(c) for name in letters for c in p[name]]
            for k, lvl in enumerate(cell_seq):
                if lvl != cur:
                    times.append(t + k * cell_c)
                    levels.append(lvl)
                    cur = lvl
            if cur != p["idle"]:
                times.append(t + len(cell_seq) * cell_c)
                levels.append(p["idle"])
                cur = p["idle"]
            t += (len(cell_seq) / p["cells"] + rng.uniform(3.0, 10.0)) * let_c
        return sample_trace(times, levels, p["idle"], clocks)
    cases.append(("varying_frame_len", var_len_rec))

    # 5d. Rate too fast (< 2.5 clocks/tick on cells=4, ticks=4 -> cell=8 clocks)
    fast = dict(drawn.draw(rng), cells=4, ticks=4, rate=round(65536 / 2.0),
                idle=0, zero="0101", one="1010", start="1100", end="0000")
    cases.append(("rate_too_fast", DrawnWire(fast, rng).record))

    # 5e. Rate too slow (> 25 clocks/tick on cells=2, ticks=8 -> cell=240 clocks)
    slow = dict(drawn.draw(rng), cells=2, ticks=8, rate=round(65536 / 30.0),
                idle=0, zero="01", one="10", start="11", end="00")
    cases.append(("rate_too_slow", DrawnWire(slow, rng).record))

    # 5f. Letter too short (< 24 clocks: cells=2, ticks=4, clocks=2.5 -> 20 clocks)
    short_let = dict(drawn.draw(rng), cells=2, ticks=4, rate=round(65536 / 2.5),
                     idle=0, zero="01", one="10", start="11", end="00")
    cases.append(("letter_under_24", DrawnWire(short_let, rng).record))

    # 5g. Out-of-family cells=5
    c5 = dict(drawn.draw(rng), cells=5, ticks=4, rate=round(65536 / 5.0),
              idle=0, zero="01010", one="10101", start="11100", end="00000")
    cases.append(("cells_5", DrawnWire(c5, rng).record))

    # 5h. Out-of-family crc_bits=10
    crc10 = dict(drawn.draw(rng), crc_bits=10, crc=(rng.getrandbits(10) | 1))
    cases.append(("crc_10", DrawnWire(crc10, rng).record))

    # 5i. Out-of-family words=5
    w5 = dict(drawn.draw(rng), words=5)
    cases.append(("words_5", DrawnWire(w5, rng).record))

    # 5j. Repeating identical frame (not random data)
    rep_p = drawn.draw(rng)
    fixed_words = [rng.getrandbits(16) for _ in range(rep_p["words"])]
    def rep_rec(clocks):
        p = rep_p
        tick_c = (65536.0 / p["rate"]) * (1.0 + p["offset"])
        cell_c = tick_c * p["ticks"]
        let_c = cell_c * p["cells"]
        window = 880 * 16 * clocks
        t, cur = -rng.uniform(0.0, 40 * let_c), p["idle"]
        times, levels = [], []
        letters = drawn.letters_of(p, fixed_words)
        cell_seq = [int(c) for name in letters for c in p[name]]
        while t < window + let_c:
            for k, lvl in enumerate(cell_seq):
                if lvl != cur:
                    times.append(t + k * cell_c)
                    levels.append(lvl)
                    cur = lvl
            if cur != p["idle"]:
                times.append(t + len(cell_seq) * cell_c)
                levels.append(p["idle"])
                cur = p["idle"]
            t += (len(cell_seq) / p["cells"] + rng.uniform(3.0, 10.0)) * let_c
        return sample_trace(times, levels, p["idle"], clocks)
    cases.append(("repeating_single_frame", rep_rec))

    wrong = 0
    for name, fn in cases:
        ans, named, why, recs, dt = run_ear(fn)
        ok = ans is None and named is None
        if not ok:
            wrong += 1
            print(f"  FAIL negative {name}: answer={ans} name={named} ({why})")
        else:
            print(f"  ok   negative {name:24s} recs={recs:2d} {dt*1e3:5.1f} ms  why={why}")
    print(f"Negative tests: {len(cases) - wrong}/{len(cases)} returned None (answer and name), {wrong} wrong")
    return wrong


# ---- Real one-wire signal generators and checks -------------------------------------------------

CLOCK_HZ = 60_000_000.0
NS_PER_CLOCK = 1e9 / CLOCK_HZ


def make_uart_wire(
    rng, baud, data_bits=8, parity="none", stop_bits=1, gap_bits=(0.0, 0.0),
    ppm=0.0, jitter_frac=0.02, ascii_only=False, parity_fault_rate=0.0,
    stop_fault_rate=0.0, invert=False,
):
    """Endless UART wire with random bytes, optional parity, stop bits, idle gaps and optional faults."""
    bit_clocks = (CLOCK_HZ / baud) * (1.0 + ppm / 1e6)
    idle_lvl = 0 if invert else 1

    def rec(clocks, word_count=880):
        window = word_count * 16 * clocks
        frame_bits = 1 + data_bits + (parity != "none") + stop_bits
        t = -rng.uniform(0.0, (frame_bits + gap_bits[1]) * bit_clocks)
        times, levels = [], []
        cur = idle_lvl
        while t < window + frame_bits * bit_clocks:
            if ascii_only:
                byte = rng.randrange(0x20, 0x7F)
            else:
                byte = rng.randrange(1 << data_bits)
            bits = [0] + [(byte >> k) & 1 for k in range(data_bits)]
            if parity == "even":
                pb = sum(bits[1:]) & 1
                if parity_fault_rate > 0 and rng.random() < parity_fault_rate:
                    pb ^= 1
                bits.append(pb)
            elif parity == "odd":
                pb = (sum(bits[1:]) & 1) ^ 1
                if parity_fault_rate > 0 and rng.random() < parity_fault_rate:
                    pb ^= 1
                bits.append(pb)
            stop_bit = 0 if (stop_fault_rate > 0 and rng.random() < stop_fault_rate) else 1
            bits.append(stop_bit)
            if stop_bit == 0:
                bits.append(1)
            for k, raw_lvl in enumerate(bits):
                lvl = (1 - raw_lvl) if invert else raw_lvl
                if lvl != cur:
                    et = t + k * bit_clocks + rng.uniform(-jitter_frac, jitter_frac) * bit_clocks
                    if times and et <= times[-1]:
                        et = times[-1] + 1e-6
                    times.append(et)
                    levels.append(lvl)
                    cur = lvl
            extra = rng.uniform(*gap_bits)
            t += (1 + data_bits + (parity != "none") + stop_bits + extra) * bit_clocks
        return sample_trace(times, levels, idle_lvl, clocks, word_count)

    return rec


def make_ethernet_wire(rng, payload_len=64, ifg_us=12.0, ppm=0.0, jitter_ns=4.0, invert=False, idle_high=False, bad_crc=False):
    """Endless 10BASE-T Manchester wire using test/standards.py ethernet_wave."""
    def rec(clocks, word_count=880):
        window = word_count * 16 * clocks
        approx = ((8 + payload_len + 4) * 8 * 100.0 + 300.0 + ifg_us * 1e3) / NS_PER_CLOCK
        t = -rng.uniform(0.0, approx)
        times, levels = [], []
        idle_lvl = 1 if (invert ^ idle_high) else 0
        cur = idle_lvl
        while t < window + 1000:
            payload = bytes(rng.randrange(256) for _ in range(payload_len))
            wave = standards.ethernet_wave(payload, ppm=ppm, jitter=lambda: rng.uniform(-jitter_ns, jitter_ns))
            if bad_crc:
                # Corrupt the last 4 bytes by inverting a bit in the CRC region.
                body = bytes([0x55] * 7 + [0xD5]) + payload + (zlib.crc32(payload) ^ 1).to_bytes(4, "little")
                half, wt, wave, last = 50.0 * (1 + ppm / 1e6), 0.0, [], 0
                for bit in standards.bits_of(body):
                    for lv in ((-1, 1) if bit else (1, -1)):
                        if lv != last:
                            wave.append((wt + (rng.uniform(-jitter_ns, jitter_ns) if wave else 0.0), lv))
                            last = lv
                        wt += half
                if last != 1:
                    wave.append((wt, 1))
                wave.append((wt + 6 * half, 0))
            for t_ns, raw in wave:
                if raw == 0:
                    lvl = idle_lvl
                else:
                    lvl = (0 if raw == 1 else 1) if invert else (1 if raw == 1 else 0)
                if lvl != cur:
                    et = t + t_ns / NS_PER_CLOCK
                    if times and et <= times[-1]:
                        et = times[-1] + 1e-6
                    times.append(et)
                    levels.append(lvl)
                    cur = lvl
            t += (wave[-1][0] + ifg_us * 1e3) / NS_PER_CLOCK
        return sample_trace(times, levels, idle_lvl, clocks, word_count)

    return rec


def make_raw_manchester_wire(rng, bit_rate=10e6, burst_bits=None, ifg_us=12.0, ppm=0.0, jitter_ns=3.0):
    """Raw Manchester code WITHOUT Ethernet preamble or CRC-32 (at 10 Mb/s or any other rate)."""
    half_ns = (0.5e9 / bit_rate) * (1.0 + ppm / 1e6)

    def rec(clocks, word_count=880):
        window_ns = word_count * 16 * clocks * NS_PER_CLOCK
        period_ns = (burst_bits * 2 * half_ns + ifg_us * 1e3) if burst_bits else (200 * 2 * half_ns)
        t = -rng.uniform(0.0, period_ns)
        times, levels = [], []
        cur = 0
        while t < window_ns + 4 * half_ns:
            n_bits = burst_bits if burst_bits else 256
            for _ in range(n_bits):
                bit = rng.randrange(2)
                for lv in ((0, 1) if bit else (1, 0)):
                    if lv != cur:
                        et = (t + rng.uniform(-jitter_ns, jitter_ns)) / NS_PER_CLOCK
                        if times and et <= times[-1]:
                            et = times[-1] + 1e-6
                        times.append(et)
                        levels.append(lv)
                        cur = lv
                    t += half_ns
            if burst_bits:
                if cur != 0:
                    times.append(t / NS_PER_CLOCK)
                    levels.append(0)
                    cur = 0
                t += ifg_us * 1e3
        return sample_trace(times, levels, 0, clocks, word_count)

    return rec


def make_samsung_ir_wire(rng, repeat_same=True, ppm=0.0, jitter_us=15.0):
    """Samsung IR remote: 4.5 ms mark, 4.5 ms space, 32 pulse-distance bits (560 us marks)."""
    unit_us = 560.0 * (1.0 + ppm / 1e6)
    fixed_bits = [rng.randrange(2) for _ in range(32)]

    def rec(clocks, word_count=880):
        window_us = word_count * 16 * clocks * NS_PER_CLOCK / 1e3
        t = -rng.uniform(0.0, 108_000.0)
        times, levels = [], []

        def pulse(dur_us, lvl):
            nonlocal t
            et = (t + rng.uniform(-jitter_us, jitter_us)) * 1e3 / NS_PER_CLOCK
            if times and et <= times[-1]:
                et = times[-1] + 1e-6
            times.append(et)
            levels.append(lvl)
            t += dur_us

        while t < window_us + 2000.0:
            t0 = t
            bits = fixed_bits if repeat_same else [rng.randrange(2) for _ in range(32)]
            pulse(4500.0 * (1.0 + ppm / 1e6), 0)
            pulse(4500.0 * (1.0 + ppm / 1e6), 1)
            for b in bits:
                pulse(unit_us, 0)
                pulse((3 if b else 1) * unit_us, 1)
            pulse(unit_us, 0)
            pulse(max(25_000.0, 108_000.0 - (t - t0)), 1)
        return sample_trace(times, levels, 1, clocks, word_count)

    return rec


def make_sirc_ir_wire(rng, n_bits=12, ppm=0.0, jitter_us=15.0):
    """Sony SIRC IR remote: 2.4 ms mark, 600 us space, pulse-width 600/1200 us marks."""
    unit_us = 600.0 * (1.0 + ppm / 1e6)

    def rec(clocks, word_count=880):
        window_us = word_count * 16 * clocks * NS_PER_CLOCK / 1e3
        t = -rng.uniform(0.0, 45_000.0)
        times, levels = [], []

        def pulse(dur_us, lvl):
            nonlocal t
            et = (t + rng.uniform(-jitter_us, jitter_us)) * 1e3 / NS_PER_CLOCK
            if times and et <= times[-1]:
                et = times[-1] + 1e-6
            times.append(et)
            levels.append(lvl)
            t += dur_us

        while t < window_us + 2000.0:
            t0 = t
            pulse(4 * unit_us, 0)
            pulse(unit_us, 1)
            for _ in range(n_bits):
                b = rng.randrange(2)
                pulse((2 if b else 1) * unit_us, 0)
                pulse(unit_us, 1)
            pulse(max(15_000.0, 45_000.0 - (t - t0)), 1)
        return sample_trace(times, levels, 1, clocks, word_count)

    return rec


def make_jvc_ir_wire(rng, ppm=0.0, jitter_us=15.0):
    """JVC IR remote: 8.4 ms mark, 4.2 ms space, 16 pulse-distance bits (526 us marks)."""
    unit_us = 526.0 * (1.0 + ppm / 1e6)

    def rec(clocks, word_count=880):
        window_us = word_count * 16 * clocks * NS_PER_CLOCK / 1e3
        t = -rng.uniform(0.0, 60_000.0)
        times, levels = [], []

        def pulse(dur_us, lvl):
            nonlocal t
            et = (t + rng.uniform(-jitter_us, jitter_us)) * 1e3 / NS_PER_CLOCK
            if times and et <= times[-1]:
                et = times[-1] + 1e-6
            times.append(et)
            levels.append(lvl)
            t += dur_us

        while t < window_us + 2000.0:
            t0 = t
            pulse(16 * unit_us, 0)
            pulse(8 * unit_us, 1)
            for _ in range(16):
                b = rng.randrange(2)
                pulse(unit_us, 0)
                pulse((3 if b else 1) * unit_us, 1)
            pulse(unit_us, 0)
            pulse(max(20_000.0, 60_000.0 - (t - t0)), 1)
        return sample_trace(times, levels, 1, clocks, word_count)

    return rec


def make_rc5_ir_wire(rng, ppm=0.0, jitter_us=20.0):
    """Philips RC-5 IR remote: Manchester at 889 us half-bit, 14 bits, 114 ms period."""
    half_us = 889.0 * (1.0 + ppm / 1e6)

    def rec(clocks, word_count=880):
        window_us = word_count * 16 * clocks * NS_PER_CLOCK / 1e3
        t = -rng.uniform(0.0, 114_000.0)
        times, levels = [], []
        cur = 1
        while t < window_us + 2000.0:
            t0 = t
            bits = [1, 1] + [rng.randrange(2) for _ in range(12)]
            for b in bits:
                for lv in ((1, 0) if b else (0, 1)):
                    if lv != cur:
                        et = (t + rng.uniform(-jitter_us, jitter_us)) * 1e3 / NS_PER_CLOCK
                        if times and et <= times[-1]:
                            et = times[-1] + 1e-6
                        times.append(et)
                        levels.append(lv)
                        cur = lv
                    t += half_us
            if cur != 1:
                times.append(t * 1e3 / NS_PER_CLOCK)
                levels.append(1)
                cur = 1
            t = t0 + 114_000.0
        return sample_trace(times, levels, 1, clocks, word_count)

    return rec


def make_dshot_wire(rng, kbps=600, gap_us=100.0, jitter_ns=15.0):
    """DShot ESC protocol: 16-bit PWM frame (37.5% vs 75% duty) at 150/300/600/800/1200 kb/s."""
    bit_ns = 1e6 / kbps
    t0h = 0.375 * bit_ns
    t1h = 0.75 * bit_ns

    def rec(clocks, word_count=880):
        window_ns = word_count * 16 * clocks * NS_PER_CLOCK
        frame_ns = 16 * bit_ns + gap_us * 1e3
        t = -rng.uniform(0.0, frame_ns)
        times, levels = [], []
        while t < window_ns + bit_ns:
            val = rng.randrange(2048)
            frame12 = (val << 1) | rng.randrange(2)
            crc = (frame12 ^ (frame12 >> 4) ^ (frame12 >> 8)) & 0xF
            word = (frame12 << 4) | crc
            for k in range(15, -1, -1):
                bit = (word >> k) & 1
                hi = (t1h if bit else t0h) + rng.uniform(-jitter_ns, jitter_ns)
                tr = (t + rng.uniform(-jitter_ns, jitter_ns)) / NS_PER_CLOCK
                tf = (t + hi) / NS_PER_CLOCK
                if times and tr <= times[-1]:
                    tr = times[-1] + 1e-6
                if tf <= tr:
                    tf = tr + 1e-6
                times.append(tr)
                levels.append(1)
                times.append(tf)
                levels.append(0)
                t += bit_ns
            t += gap_us * 1e3
        return sample_trace(times, levels, 0, clocks, word_count)

    return rec


def make_spdif_wire(rng, sample_rate=48000, ppm=0.0, jitter_ns=5.0):
    """S/PDIF Biphase Mark Code (64 UI per sample -> 3.072 Mb/s at 48 kHz, 2.8224 Mb/s at 44.1 kHz)."""
    ui_ns = (1e9 / (64.0 * sample_rate)) * (1.0 + ppm / 1e6)
    # Preambles B, M, W as run lengths in UI (3-UI pulses break pure BMC).
    preambles = ((3, 1, 1, 3), (3, 3, 1, 1), (3, 2, 1, 2))

    def rec(clocks, word_count=880):
        window_ns = word_count * 16 * clocks * NS_PER_CLOCK
        t = -rng.uniform(0.0, 64 * ui_ns)
        times, levels = [], []
        cur = 0
        sub = 0
        while t < window_ns + 4 * ui_ns:
            pre = preambles[0 if sub % 384 == 0 else (1 if sub % 2 == 0 else 2)]
            for run_ui in pre:
                cur ^= 1
                et = (t + rng.uniform(-jitter_ns, jitter_ns)) / NS_PER_CLOCK
                if times and et <= times[-1]:
                    et = times[-1] + 1e-6
                times.append(et)
                levels.append(cur)
                t += run_ui * ui_ns
            for _ in range(28):
                b = rng.randrange(2)
                cur ^= 1
                et = (t + rng.uniform(-jitter_ns, jitter_ns)) / NS_PER_CLOCK
                if times and et <= times[-1]:
                    et = times[-1] + 1e-6
                times.append(et)
                levels.append(cur)
                if b:
                    t += ui_ns
                    cur ^= 1
                    et = (t + rng.uniform(-jitter_ns, jitter_ns)) / NS_PER_CLOCK
                    if times and et <= times[-1]:
                        et = times[-1] + 1e-6
                    times.append(et)
                    levels.append(cur)
                    t += ui_ns
                else:
                    t += 2 * ui_ns
            sub += 1
        return sample_trace(times, levels, 0, clocks, word_count)

    return rec


def make_ws2812_wire(rng, leds=8, reset_us=300.0, t0h_ns=400.0, t1h_ns=800.0, bit_ns=1250.0, jitter_ns=20.0):
    """Endless WS2812 LED strip wire."""
    def rec(clocks, word_count=880):
        window_ns = word_count * 16 * clocks * NS_PER_CLOCK
        frame_ns = leds * 24 * bit_ns + reset_us * 1e3
        t = -rng.uniform(0.0, frame_ns)
        times, levels = [], []
        while t < window_ns + bit_ns:
            for _ in range(leds * 24):
                bit = rng.randrange(2)
                hi = (t1h_ns if bit else t0h_ns) + rng.uniform(-jitter_ns, jitter_ns)
                t_rise = t + rng.uniform(-jitter_ns, jitter_ns)
                t_fall = t + hi
                tr_c = t_rise / NS_PER_CLOCK
                tf_c = t_fall / NS_PER_CLOCK
                if times and tr_c <= times[-1]:
                    tr_c = times[-1] + 1e-6
                if tf_c <= tr_c:
                    tf_c = tr_c + 1e-6
                times.append(tr_c)
                levels.append(1)
                times.append(tf_c)
                levels.append(0)
                t += bit_ns
            t += reset_us * 1e3
        return sample_trace(times, levels, 0, clocks, word_count)

    return rec


def make_nec_wire(rng, extended=False, with_repeat=False, active_high=False, ppm=0.0, jitter_us=15.0):
    """Endless NEC infrared wire after the demodulator (active-low by default)."""
    unit_us = 562.5 * (1.0 + ppm / 1e6)
    mark_lvl = 1 if active_high else 0
    space_lvl = 1 - mark_lvl

    def rec(clocks, word_count=880):
        window_us = word_count * 16 * clocks * NS_PER_CLOCK / 1e3
        t = -rng.uniform(0.0, 108_000.0)
        times, levels = [], []

        def pulse(dur_us, lvl):
            nonlocal t
            et = (t + rng.uniform(-jitter_us, jitter_us)) * 1e3 / NS_PER_CLOCK
            if times and et <= times[-1]:
                et = times[-1] + 1e-6
            times.append(et)
            levels.append(lvl)
            t += dur_us

        frame_num = 0
        while t < window_us + 2000.0:
            t_frame_start = t
            if with_repeat and (frame_num % 2 == 1):
                pulse(16 * unit_us, mark_lvl)
                pulse(4 * unit_us, space_lvl)
                pulse(unit_us, mark_lvl)
                pulse(108_000.0 - (t - t_frame_start), space_lvl)
            else:
                addr = rng.randrange(256)
                addr2 = rng.randrange(256) if extended else (addr ^ 0xFF)
                cmd = rng.randrange(256)
                cmd2 = cmd ^ 0xFF
                bits = [(b >> k) & 1 for b in (addr, addr2, cmd, cmd2) for k in range(8)]
                pulse(16 * unit_us, mark_lvl)
                pulse(8 * unit_us, space_lvl)
                for bit in bits:
                    pulse(unit_us, mark_lvl)
                    pulse((3 if bit else 1) * unit_us, space_lvl)
                pulse(unit_us, mark_lvl)
                rem = max(20_000.0, 108_000.0 - (t - t_frame_start))
                pulse(rem, space_lvl)
            frame_num += 1
        return sample_trace(times, levels, space_lvl, clocks, word_count)

    return rec


def real_signal_tests(seed="real-1"):
    """Checks ear.name() on UART, 10BASE-T Manchester, WS2812 and NEC infrared."""
    rng = random.Random(seed)
    cases = [
        ("uart_115200_8N1", make_uart_wire(rng, 115200, 8, "none", 1, (0.0, 0.5), ppm=2000),
         lambda m: m["name"] == "UART" and abs(m["measured"]["baud"] / 115200 - 1) < 0.01 and m["measured"]["parity"] == "none" and m["measured"]["stop_bits"] == 1),
        ("uart_9600_8E1", make_uart_wire(rng, 9600, 8, "even", 1, (0.0, 0.2), ppm=-3000),
         lambda m: m["name"] == "UART" and abs(m["measured"]["baud"] / 9600 - 1) < 0.01 and m["measured"]["parity"] == "even" and m["measured"]["stop_bits"] == 1),
        ("uart_57600_8O1", make_uart_wire(rng, 57600, 8, "odd", 1, (0.0, 0.0), ppm=1500),
         lambda m: m["name"] == "UART" and abs(m["measured"]["baud"] / 57600 - 1) < 0.01 and m["measured"]["parity"] == "odd" and m["measured"]["stop_bits"] == 1),
        ("uart_38400_8N2", make_uart_wire(rng, 38400, 8, "none", 2, (0.0, 0.0)),
         lambda m: m["name"] == "UART" and abs(m["measured"]["baud"] / 38400 - 1) < 0.01 and m["measured"]["parity"] == "none" and m["measured"]["stop_bits"] == 2),
        ("uart_19200_8E2", make_uart_wire(rng, 19200, 8, "even", 2, (0.0, 0.0)),
         lambda m: m["name"] == "UART" and abs(m["measured"]["baud"] / 19200 - 1) < 0.01 and m["measured"]["parity"] == "even" and m["measured"]["stop_bits"] == 2),
        ("uart_1M_8N1", make_uart_wire(rng, 1_000_000, 8, "none", 1, (0.0, 1.0)),
         lambda m: m["name"] == "UART" and abs(m["measured"]["baud"] / 1_000_000 - 1) < 0.01 and m["measured"]["parity"] == "none" and m["measured"]["stop_bits"] == 1),
        ("uart_115200_8N_gapped", make_uart_wire(rng, 115200, 8, "none", 1, (4.0, 12.0)),
         lambda m: m["name"] == "UART" and abs(m["measured"]["baud"] / 115200 - 1) < 0.01 and m["measured"]["parity"] == "none" and m["measured"]["stop_bits"] is None),
        ("eth_10baset_64B", make_ethernet_wire(rng, payload_len=64, ppm=100, jitter_ns=4.0),
         lambda m: m["name"] == "10BASE-T" and abs(m["measured"]["bit_rate"] / 10e6 - 1) < 0.01 and m["measured"]["crc_verified"] and m["measured"]["polarity"] == "standard"),
        ("eth_10baset_inv", make_ethernet_wire(rng, payload_len=80, ppm=-100, jitter_ns=4.0, invert=True),
         lambda m: m["name"] == "10BASE-T" and abs(m["measured"]["bit_rate"] / 10e6 - 1) < 0.01 and m["measured"]["crc_verified"] and m["measured"]["polarity"] == "inverted"),
        ("eth_10baset_300B", make_ethernet_wire(rng, payload_len=300, ppm=50, jitter_ns=5.0),
         lambda m: m["name"] == "10BASE-T" and abs(m["measured"]["bit_rate"] / 10e6 - 1) < 0.01 and m["measured"]["crc_verified"]),
        ("ws2812_8leds", make_ws2812_wire(rng, leds=8, reset_us=300.0),
         lambda m: m["name"] == "WS2812" and abs(m["measured"]["bit_rate"] / 800e3 - 1) < 0.05 and m["measured"]["leds"] == 8),
        ("ws2812_24leds", make_ws2812_wire(rng, leds=24, reset_us=300.0, t0h_ns=350.0, t1h_ns=850.0),
         lambda m: m["name"] == "WS2812" and abs(m["measured"]["bit_rate"] / 800e3 - 1) < 0.05 and m["measured"]["leds"] == 24),
        ("ws2812_long_pause", make_ws2812_wire(rng, leds=10, reset_us=2000.0),
         lambda m: m["name"] == "WS2812" and abs(m["measured"]["bit_rate"] / 800e3 - 1) < 0.05),
        ("nec_standard", make_nec_wire(rng, extended=False, with_repeat=False),
         lambda m: m["name"] == "NEC" and abs(m["measured"]["unit_us"] - 562.5) < 30 and not m["measured"]["extended"] and m["measured"]["polarity"] == "active-low"),
        ("nec_extended_rep", make_nec_wire(rng, extended=True, with_repeat=True, ppm=5000),
         lambda m: m["name"] == "NEC" and abs(m["measured"]["unit_us"] - 562.5) < 30 and m["measured"]["extended"]),
    ]

    passed = 0
    wrong = 0
    for label, fn, check in cases:
        ans, named, why, recs, dt = run_ear(fn)
        if ans is not None:
            wrong += 1
            print(f"  WRONG real {label:22s}: answer() returned {ans} instead of None!")
        elif named is None:
            print(f"  MISS  real {label:22s}: name() returned None (recs={recs}, {dt*1e3:.1f} ms) why={why}")
        elif not check(named):
            wrong += 1
            print(f"  WRONG real {label:22s}: got {named} ({why})")
        else:
            passed += 1
            print(f"  ok    real {label:22s} recs={recs:2d} {dt*1e3:5.1f} ms  {why}")
    print(f"Real signal tests: {passed}/{len(cases)} right, {wrong} wrong")
    return len(cases) - passed, wrong


def real_bench(seed, total=1000, verbose=False):
    """Tests Ear.name() on `total` randomized real one-wire signals (UART, 10BASE-T, WS2812, NEC)."""
    rng = random.Random(seed)
    per = total // 4
    counts = {"UART": per, "10BASE-T": per, "WS2812": per, "NEC": total - 3 * per}
    stats = {k: [0, 0, 0] for k in counts}  # [right, miss, wrong]
    miss_whys = Counter()
    wrong_details = []
    times = []

    # UART
    bauds = [1200, 2400, 4800, 9600, 14400, 19200, 38400, 57600, 115200, 230400, 460800, 921600, 1_000_000, 2_000_000, 3_000_000]
    uart_fmts = [(8, "none"), (8, "even"), (8, "odd"), (7, "even"), (7, "odd")]
    for i in range(counts["UART"]):
        baud = rng.choice(bauds)
        db, par = rng.choice(uart_fmts)
        stop = rng.choice([1, 2])
        mode = rng.choice(["b2b", "small_gap", "large_gap"])
        if mode == "b2b":
            gap = (0.0, 0.0)
        elif mode == "small_gap":
            gap = (0.0, 0.5) if stop == 1 else (0.0, 0.0)
        else:
            gap = (rng.uniform(1.5, 4.0), rng.uniform(5.0, 12.0))
        ppm = rng.uniform(-10000, 10000)
        jit = rng.uniform(0.0, 0.035)
        ascii_only = (db == 8 and par == "none" and rng.random() < 0.2)
        w = make_uart_wire(rng, baud, db, par, stop, gap, ppm=ppm, jitter_frac=jit, ascii_only=ascii_only)
        ans, named, why, recs, dt = run_ear(w)
        times.append(dt)
        if ans is not None:
            stats["UART"][2] += 1
            wrong_details.append(("UART", i, f"answer()={ans}", why))
        elif named is None:
            stats["UART"][1] += 1
            miss_whys[f"UART: {why}"] += 1
            if verbose:
                print(f"  MISS UART #{i} ({baud} {db}{par[0]} stop={stop} {mode}): recs={recs} {why}")
        else:
            m = named["measured"]
            baud_ok = abs(m["baud"] / (baud / (1.0 + ppm / 1e6)) - 1.0) < 0.015
            fmt_ok = (m["data_bits"] == db and m["parity"] == par) or (m["data_bits"] is None and m["parity"] is None)
            if mode == "large_gap":
                stop_ok = m["stop_bits"] is None
            elif stop == 2:
                stop_ok = m["stop_bits"] in (2, None)
            else:
                stop_ok = m["stop_bits"] in (1, None)
            if named["name"] == "UART" and baud_ok and fmt_ok and stop_ok:
                stats["UART"][0] += 1
            else:
                stats["UART"][2] += 1
                wrong_details.append(("UART", i, f"truth=({baud},{db},{par},{stop},{mode}) got={named}", why))
                if verbose:
                    print(f"  WRONG UART #{i}: truth=({baud},{db},{par},{stop},{mode}) got={named}")

    # 10BASE-T (frames up to 480 B fit completely inside a 469 us clocks=2 recording)
    for i in range(counts["10BASE-T"]):
        plen = rng.choice([64, 80, 100, 128, 180, 256, 320, 420, 480])
        ifg = rng.uniform(9.6, 80.0)
        ppm = rng.uniform(-150, 150)
        jit = rng.uniform(0.0, 7.0)
        inv = rng.choice([False, True])
        ih = rng.choice([False, True])
        w = make_ethernet_wire(rng, payload_len=plen, ifg_us=ifg, ppm=ppm, jitter_ns=jit, invert=inv, idle_high=ih)
        ans, named, why, recs, dt = run_ear(w)
        times.append(dt)
        if ans is not None:
            stats["10BASE-T"][2] += 1
            wrong_details.append(("10BASE-T", i, f"answer()={ans}", why))
        elif named is None:
            stats["10BASE-T"][1] += 1
            miss_whys[f"10BASE-T: {why}"] += 1
            if verbose:
                print(f"  MISS 10BASE-T #{i} (plen={plen} ifg={ifg:.1f} jit={jit:.1f} inv={inv} ih={ih}): recs={recs} {why}")
        else:
            m = named["measured"]
            ok = (
                named["name"] == "10BASE-T"
                and m.get("crc_verified") is True
                and m.get("frames", 0) >= 1
                and abs(m["bit_rate"] / 10e6 - 1.0) < 0.01
                and m["polarity"] == ("inverted" if inv else "standard")
            )
            if ok:
                stats["10BASE-T"][0] += 1
            else:
                stats["10BASE-T"][2] += 1
                wrong_details.append(("10BASE-T", i, f"truth=(inv={inv}) got={named}", why))
                if verbose:
                    print(f"  WRONG 10BASE-T #{i}: got={named}")

    # WS2812
    for i in range(counts["WS2812"]):
        leds = rng.choice([2, 4, 8, 12, 16, 24, 30, 60])
        rst = rng.choice([60.0, 100.0, 280.0, 350.0, 800.0, 1500.0])
        bit_ns = rng.uniform(1120.0, 1380.0)
        t0h = rng.uniform(300.0, 460.0)
        t1h = rng.uniform(700.0, 900.0)
        jit = rng.uniform(0.0, 80.0)
        w = make_ws2812_wire(rng, leds=leds, reset_us=rst, t0h_ns=t0h, t1h_ns=t1h, bit_ns=bit_ns, jitter_ns=jit)
        ans, named, why, recs, dt = run_ear(w)
        times.append(dt)
        if ans is not None:
            stats["WS2812"][2] += 1
            wrong_details.append(("WS2812", i, f"answer()={ans}", why))
        elif named is None:
            stats["WS2812"][1] += 1
            miss_whys[f"WS2812: {why}"] += 1
            if verbose:
                print(f"  MISS WS2812 #{i} (leds={leds} rst={rst} bit={bit_ns:.0f} t0h={t0h:.0f} t1h={t1h:.0f} jit={jit:.0f}): recs={recs} {why}")
        else:
            m = named["measured"]
            ok = (
                named["name"] == "WS2812"
                and abs(m["bit_rate"] / (1e9 / bit_ns) - 1.0) < 0.05
                and (m["leds"] is None or m["leds"] == leds)
            )
            if ok:
                stats["WS2812"][0] += 1
            else:
                stats["WS2812"][2] += 1
                wrong_details.append(("WS2812", i, f"truth=(leds={leds},bit={bit_ns:.0f}) got={named}", why))
                if verbose:
                    print(f"  WRONG WS2812 #{i}: got={named}")

    # NEC IR
    for i in range(counts["NEC"]):
        ext = rng.choice([False, True])
        rep = rng.choice([False, True])
        ah = rng.random() < 0.1
        ppm = rng.uniform(-15000, 15000)
        jit = rng.uniform(0.0, 35.0)
        w = make_nec_wire(rng, extended=ext, with_repeat=rep, active_high=ah, ppm=ppm, jitter_us=jit)
        ans, named, why, recs, dt = run_ear(w)
        times.append(dt)
        if ans is not None:
            stats["NEC"][2] += 1
            wrong_details.append(("NEC", i, f"answer()={ans}", why))
        elif named is None:
            stats["NEC"][1] += 1
            miss_whys[f"NEC: {why}"] += 1
            if verbose:
                print(f"  MISS NEC #{i} (ext={ext} rep={rep} ah={ah} ppm={ppm:.0f} jit={jit:.0f}): recs={recs} {why}")
        else:
            m = named["measured"]
            want_pol = "active-high" if ah else "active-low"
            ok = (
                named["name"] == "NEC"
                and abs(m["unit_us"] - 562.5 * (1.0 + ppm / 1e6)) < 45.0
                and m["polarity"] == want_pol
                and m["bits"] == 32
            )
            if ok:
                stats["NEC"][0] += 1
            else:
                stats["NEC"][2] += 1
                wrong_details.append(("NEC", i, f"truth=(ext={ext},pol={want_pol}) got={named}", why))
                if verbose:
                    print(f"  WRONG NEC #{i}: got={named}")

    tot_r = sum(v[0] for v in stats.values())
    tot_m = sum(v[1] for v in stats.values())
    tot_w = sum(v[2] for v in stats.values())
    print(f"\nReal-signal benchmark '{seed}' ({total} signals):")
    for k, (r, m, w) in stats.items():
        n = counts[k]
        print(f"  {k:10s}: right={r:4d}/{n} ({100*r/n:5.1f}%), miss={m:3d}, wrong={w:3d}")
    print(f"  TOTAL     : right={tot_r:4d}/{total} ({100*tot_r/total:5.2f}%), miss={tot_m:3d}, wrong={tot_w:3d}")
    print(f"  Time/wire : mean {sum(times)/len(times)*1e3:.1f} ms, max {max(times)*1e3:.1f} ms")
    if miss_whys:
        print("  Misses by kind:")
        for k, cnt in miss_whys.most_common():
            print(f"    {cnt:4d}  {k}")
    if wrong_details:
        print("  WRONG DETAILS:")
        for d in wrong_details[:15]:
            print(f"    {d}")
    return tot_r, tot_m, tot_w


def near_relative_bench(seed, total=500, verbose=False):
    """Tests `total` near-relative signals that MUST ALL return None for answer() and name()."""
    rng = random.Random(seed)
    kinds = [
        "samsung_ir", "sirc_ir", "jvc_ir", "rc5_ir",
        "manchester_10m_raw", "eth_bad_crc", "manchester_other_rate",
        "dshot", "spdif", "uart_parity_fault", "uart_stop_fault", "uart_inverted",
    ]
    counts = {k: 0 for k in kinds}
    wrongs = {k: 0 for k in kinds}
    wrong_details = []
    times = []

    for i in range(total):
        kind = kinds[i % len(kinds)]
        counts[kind] += 1
        if kind == "samsung_ir":
            w = make_samsung_ir_wire(rng, repeat_same=rng.choice([True, False]), ppm=rng.uniform(-10000, 10000))
        elif kind == "sirc_ir":
            w = make_sirc_ir_wire(rng, n_bits=rng.choice([12, 15, 20]), ppm=rng.uniform(-10000, 10000))
        elif kind == "jvc_ir":
            w = make_jvc_ir_wire(rng, ppm=rng.uniform(-10000, 10000))
        elif kind == "rc5_ir":
            w = make_rc5_ir_wire(rng, ppm=rng.uniform(-10000, 10000))
        elif kind == "manchester_10m_raw":
            burst = rng.choice([None, 128, 512])
            w = make_raw_manchester_wire(rng, bit_rate=10e6, burst_bits=burst, ppm=rng.uniform(-200, 200), jitter_ns=rng.uniform(0.0, 5.0))
        elif kind == "eth_bad_crc":
            w = make_ethernet_wire(rng, payload_len=rng.choice([64, 128, 256]), ppm=rng.uniform(-100, 100), jitter_ns=rng.uniform(0.0, 5.0), bad_crc=True)
        elif kind == "manchester_other_rate":
            rate = rng.choice([100e3, 250e3, 500e3, 1e6, 2e6, 5e6])
            w = make_raw_manchester_wire(rng, bit_rate=rate, burst_bits=rng.choice([None, 128]), jitter_ns=rng.uniform(0.0, 10.0))
        elif kind == "dshot":
            kbps = rng.choice([150, 300, 600, 800, 1200])
            w = make_dshot_wire(rng, kbps=kbps, gap_us=rng.uniform(50.0, 400.0))
        elif kind == "spdif":
            sr = rng.choice([44100, 48000])
            w = make_spdif_wire(rng, sample_rate=sr, ppm=rng.uniform(-1000, 1000))
        elif kind == "uart_parity_fault":
            baud = rng.choice([9600, 19200, 38400, 57600, 115200, 230400, 1_000_000])
            db, par = rng.choice([(8, "even"), (8, "odd"), (7, "even"), (7, "odd")])
            w = make_uart_wire(rng, baud, db, par, 1, (0.0, 0.5), parity_fault_rate=0.10)
        elif kind == "uart_stop_fault":
            baud = rng.choice([9600, 38400, 115200, 460800])
            w = make_uart_wire(rng, baud, 8, "none", 1, (0.0, 0.5), stop_fault_rate=0.10)
        else:  # uart_inverted
            baud = rng.choice([9600, 57600, 115200, 1_000_000])
            w = make_uart_wire(rng, baud, 8, rng.choice(["none", "even"]), 1, (0.0, 0.5), invert=True)

        ans, named, why, recs, dt = run_ear(w)
        times.append(dt)
        if ans is not None or named is not None:
            wrongs[kind] += 1
            wrong_details.append((kind, i, ans, named, why))
            if verbose:
                print(f"  WRONG near {kind} #{i}: ans={ans} name={named} why={why}")

    tot_w = sum(wrongs.values())
    print(f"\nNear-relative benchmark '{seed}' ({total} signals, all must return None):")
    for k in kinds:
        print(f"  {k:22s}: {counts[k] - wrongs[k]:3d}/{counts[k]:3d} None, {wrongs[k]:2d} wrong")
    print(f"  TOTAL                 : {total - tot_w:3d}/{total:3d} None, {tot_w:2d} wrong")
    print(f"  Time/wire             : mean {sum(times)/len(times)*1e3:.1f} ms, max {max(times)*1e3:.1f} ms")
    if wrong_details:
        print("  WRONG DETAILS:")
        for d in wrong_details[:15]:
            print(f"    {d}")
    return tot_w


def verify_against_base(base_rev, seed, count=1000):
    """Verifies recording-by-recording identical wants(), answer() and why vs git revision `base_rev`."""
    src = subprocess.check_output(["git", "show", f"{base_rev}:tools/learn.py"], cwd=ROOT, text=True)
    base_mod = types.ModuleType("learn_base")
    exec(compile(src, f"{base_rev}:tools/learn.py", "exec"), base_mod.__dict__)

    rng = random.Random(seed)
    diffs = 0
    right = 0
    ambig = 0
    for i in range(count):
        proto = draw_any_rate(rng) if (i % 2 == 1) else drawn.draw(rng)
        wire_seed = rng.getrandbits(64)

        def run_mod(mod):
            wire = DrawnWire(proto, random.Random(wire_seed))
            ear = mod.Ear()
            trace = []
            while (clocks := ear.wants()) is not None:
                trace.append(clocks)
                words = wire.record(clocks)
                ear.hear(clocks, words)
            return trace, ear.answer(), ear.why

        t_base, a_base, w_base = run_mod(base_mod)
        t_cur, a_cur, w_cur = run_mod(learn)
        if t_base != t_cur or a_base != a_cur or w_base != w_cur:
            diffs += 1
            if diffs <= 5:
                print(f"  DIFF #{i+1}: base=({t_base}, {a_base}, {w_base}) cur=({t_cur}, {a_cur}, {w_cur})")
        if a_cur is not None:
            right += 1
        elif is_plain_ambiguous(proto):
            ambig += 1
    print(f"\nBase equivalence vs {base_rev} (seed '{seed}', {count} drawn wires):")
    print(f"  Exact recording-by-recording matches: {count - diffs} / {count} ({diffs} diffs)")
    print(f"  Outcomes: {right} learned, {ambig} ambiguous plain CRC, {count - right - ambig} other None")
    return diffs


def main():
    ap = argparse.ArgumentParser(description="Benchmark and verify tools/learn.py")
    ap.add_argument("--seed", default="dev-1", help="RNG seed for drawing protocols")
    ap.add_argument("--count", type=int, default=100, help="Number of protocols to test")
    ap.add_argument("--any-rate", action="store_true", help="Draw continuous rates in [2.5, 25] clocks/tick")
    ap.add_argument("--skip-neg", action="store_true", help="Skip negative tests")
    ap.add_argument("--skip-real", action="store_true", help="Skip quick real-signal tests")
    ap.add_argument("--real-only", action="store_true", help="Run only negative and real-signal tests")
    ap.add_argument("--real-bench", type=int, default=0, help="Run N randomized real signals (UART/10BASE-T/WS2812/NEC)")
    ap.add_argument("--near-bench", type=int, default=0, help="Run N near-relative signals (all must return None)")
    ap.add_argument("--verify-base", default="", help="Git rev to verify recording-by-recording equivalence on drawn wires")
    ap.add_argument("--verbose", action="store_true", help="Print misses and wrong answers")
    args = ap.parse_args()

    if args.verify_base:
        diffs = verify_against_base(args.verify_base, args.seed, args.count)
        if diffs:
            sys.exit(1)
        return

    if args.real_bench or args.near_bench:
        fail = False
        if args.real_bench:
            _, _, rw = real_bench(args.seed + "-real", args.real_bench, args.verbose)
            if rw:
                fail = True
        if args.near_bench:
            nw = near_relative_bench(args.seed + "-near", args.near_bench, args.verbose)
            if nw:
                fail = True
        if fail:
            sys.exit(1)
        return

    neg_wrong = 0 if args.skip_neg else negative_tests()
    real_miss, real_wrong = (0, 0) if args.skip_real else real_signal_tests()
    if args.real_only:
        if neg_wrong or real_wrong or real_miss:
            sys.exit(1)
        return

    rng = random.Random(args.seed)
    right = 0
    wrong = 0
    none_ambig = 0
    none_miss = 0
    miss_kinds = Counter()
    wrong_details = []
    times = []
    rec_counts = []
    worst_rate_err = 0.0

    for i in range(args.count):
        proto = draw_any_rate(rng) if args.any_rate else drawn.draw(rng)
        wire_rng = random.Random(rng.getrandbits(64))
        wire = DrawnWire(proto, wire_rng)
        ans, named, why, recs, dt = run_ear(wire.record)
        times.append(dt)
        rec_counts.append(recs)
        ambig = is_plain_ambiguous(proto)

        if named is not None:
            wrong += 1
            wrong_details.append((i + 1, f"name() returned {named} on drawn protocol", drawn.describe(proto), ans, why))
        elif ans is None:
            if ambig:
                none_ambig += 1
                miss_kinds[why] += 1
            else:
                none_miss += 1
                miss_kinds[why] += 1
                if args.verbose:
                    print(f"  MISS #{i+1}: {drawn.describe(proto)} | recs={recs} why={why}")
        else:
            ok, reason, rate_err = drawings_equivalent(ans, proto)
            if ok:
                right += 1
                if rate_err > worst_rate_err:
                    worst_rate_err = rate_err
            else:
                wrong += 1
                wrong_details.append((i + 1, reason, drawn.describe(proto), ans, why))
                if args.verbose:
                    print(f"  WRONG #{i+1}: {reason} | {drawn.describe(proto)} | got={ans}")

    mode = "any-rate" if args.any_rate else "drawn.CLOCKS"
    print(f"\nSeed '{args.seed}' ({mode}, {args.count} protocols):")
    print(f"  Fully right:      {right:4d} / {args.count} ({100 * right / args.count:.2f}%)")
    print(f"  Wrong answers:    {wrong:4d}")
    print(f"  None (ambiguous): {none_ambig:4d} (plain CRC divides all-ones)")
    print(f"  None (missed):    {none_miss:4d}")
    print(f"  Recordings:       mean {sum(rec_counts)/len(rec_counts):.1f}, max {max(rec_counts)}")
    print(f"  Time per wire:    mean {sum(times)/len(times)*1e3:.1f} ms, max {max(times)*1e3:.1f} ms")
    print(f"  Worst rate error: {worst_rate_err * 100:.4f}%")
    if miss_kinds:
        print("  Misses by kind:")
        for kind, cnt in miss_kinds.most_common():
            print(f"    {cnt:4d}  {kind}")
    if wrong_details:
        print("  WRONG DETAILS:")
        for idx, reason, desc, ans, why in wrong_details[:10]:
            print(f"    #{idx}: {reason} | {desc}")
    if wrong or neg_wrong or real_wrong:
        sys.exit(1)


if __name__ == "__main__":
    main()
