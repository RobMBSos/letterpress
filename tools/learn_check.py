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
import sys
import time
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


def make_uart_wire(rng, baud, data_bits=8, parity="none", stop_bits=1, gap_bits=(0.0, 0.0), ppm=0.0, jitter_frac=0.02):
    """Endless UART wire with random bytes, optional parity, stop bits, idle gaps and clock offset."""
    bit_clocks = (CLOCK_HZ / baud) * (1.0 + ppm / 1e6)

    def rec(clocks, word_count=880):
        window = word_count * 16 * clocks
        frame_bits = 1 + data_bits + (parity != "none") + stop_bits
        t = -rng.uniform(0.0, (frame_bits + gap_bits[1]) * bit_clocks)
        times, levels = [], []
        cur = 1
        while t < window + frame_bits * bit_clocks:
            byte = rng.randrange(1 << data_bits)
            bits = [0] + [(byte >> k) & 1 for k in range(data_bits)]
            if parity == "even":
                bits.append(sum(bits[1:]) & 1)
            elif parity == "odd":
                bits.append((sum(bits[1:]) & 1) ^ 1)
            bits.append(1)
            for k, lvl in enumerate(bits):
                if lvl != cur:
                    et = t + k * bit_clocks + rng.uniform(-jitter_frac, jitter_frac) * bit_clocks
                    if times and et <= times[-1]:
                        et = times[-1] + 1e-6
                    times.append(et)
                    levels.append(lvl)
                    cur = lvl
            extra = rng.uniform(*gap_bits)
            t += (len(bits) - 1 + stop_bits + extra) * bit_clocks
        return sample_trace(times, levels, 1, clocks, word_count)

    return rec


def make_ethernet_wire(rng, payload_len=64, ifg_us=12.0, ppm=0.0, jitter_ns=4.0, invert=False):
    """Endless 10BASE-T Manchester wire using test/standards.py ethernet_wave."""
    def rec(clocks, word_count=880):
        window = word_count * 16 * clocks
        # Approximate total frame + IFG duration in clocks to pick an arbitrary start phase.
        approx = ((8 + payload_len + 4) * 8 * 100.0 + 300.0 + ifg_us * 1e3) / NS_PER_CLOCK
        t = -rng.uniform(0.0, approx)
        times, levels = [], []
        idle_lvl = 1 if invert else 0
        cur = idle_lvl
        while t < window + 1000:
            payload = bytes(rng.randrange(256) for _ in range(payload_len))
            wave = standards.ethernet_wave(payload, ppm=ppm, jitter=lambda: rng.uniform(-jitter_ns, jitter_ns))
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
        ("eth_10baset_1500B", make_ethernet_wire(rng, payload_len=1500, ppm=50, jitter_ns=4.0),
         lambda m: m["name"] == "10BASE-T" and abs(m["measured"]["bit_rate"] / 10e6 - 1) < 0.01),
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


def main():
    ap = argparse.ArgumentParser(description="Benchmark and verify tools/learn.py")
    ap.add_argument("--seed", default="dev-1", help="RNG seed for drawing protocols")
    ap.add_argument("--count", type=int, default=100, help="Number of protocols to test")
    ap.add_argument("--any-rate", action="store_true", help="Draw continuous rates in [2.5, 25] clocks/tick")
    ap.add_argument("--skip-neg", action="store_true", help="Skip negative tests")
    ap.add_argument("--skip-real", action="store_true", help="Skip real-signal tests")
    ap.add_argument("--real-only", action="store_true", help="Run only negative and real-signal tests")
    ap.add_argument("--verbose", action="store_true", help="Print misses and wrong answers")
    args = ap.parse_args()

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
