# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The models of dcf77, lpc, avr_pdi, tdm_audio and graycode must accept right signals up to the edge of the tolerance and
refuse wrong ones.

    python3 test/drawn_round/check_models_opus.py            some seconds, no simulator

The class Sigrok gives the same signals to the decoders of the sigrok project, which are not ours. It needs the docker image
letterpress-sigrok (tools/sigrok.Dockerfile) and says "skipped" without it. The signals that a decoder cannot read, although
they follow the standard, are kept there under the names test_fault_..., with what the decoder says about them."""

import random
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import avr_pdi_model as pdi
import dcf77_model as dcf
import graycode_model as gray
import lpc_model as lpc
import tdm_audio_model as tdm
from standards import Wrong

NS, US = 1000, 1_000_000
TICK = 1e12 / 60e6                                         # the chip can only place an edge on a clock of 60 MHz


def grid(trace):
    """The same signal with every edge on the next clock of the chip."""
    return [(round(round(ps / TICK) * TICK), level) for ps, level in trace]


class Case(unittest.TestCase):
    def refuse(self, text, call, *args, **options):
        with self.assertRaisesRegex(Wrong, text):
            call(*args, **options)

    def told(self, text, device):
        self.assertTrue(any(re.search(text, error) for error in device.errors), f"{text!r} is not in {device.errors}")


# ---- DCF77 -------------------------------------------------------------------------------------------

SPRING, LEAP = datetime(2027, 3, 28, 0, 57), datetime(2016, 12, 31, 23, 57)


class Dcf77(Case):
    def test_by_hand(self):
        """Wednesday 2026-12-30 19:01 CET, written out by hand from figure 4. It is sent from 18:00 UTC on."""
        want = [0] + [0] * 14 + [0, 0, 0, 1, 0, 1] + [1, 0, 0, 0, 0, 0, 0, 1] + [1, 0, 0, 1, 1, 0, 1]
        want += [0, 0, 0, 0, 1, 1] + [1, 1, 0] + [0, 1, 0, 0, 1] + [0, 1, 1, 0, 0, 1, 0, 0] + [1]
        self.assertEqual(dcf.minute(datetime(2026, 12, 30, 18, 0)), want)

    def test_good(self):
        for seed in range(30):
            rng = random.Random(seed)
            when = datetime(2000, 1, 1) + timedelta(minutes=rng.randrange(99 * 365 * 1440))
            minutes = dcf.minutes_of(when, 3, rng)
            for late in (-dcf.SLACK, 0, dcf.SLACK):
                self.assertEqual(dcf.read(dcf.wave(minutes, late=late)), minutes)
            self.assertEqual(dcf.read(dcf.wave(minutes, shake=dcf.SLACK // 2 - 1, rng=rng)), minutes)
            self.assertEqual(dcf.read(grid(dcf.wave(minutes))), minutes)

    def test_changes(self):
        for start in (SPRING, datetime(2027, 10, 31, 0, 57), datetime(2027, 12, 31, 22, 57), datetime(2028, 2, 28, 22, 57)):
            minutes = dcf.minutes_of(start, 65)
            self.assertEqual(dcf.read(dcf.wave(minutes)), minutes)
        self.assertEqual([m.bits[16] for m in dcf.minutes_of(SPRING - timedelta(minutes=58), 63)], [0] + [1] * 60 + [0, 0])
        minutes = dcf.minutes_of(LEAP, 5, leap=date(2016, 12, 31))
        self.assertEqual([len(m.bits) for m in minutes], [59, 59, 60, 59, 59])
        self.assertEqual(dcf.read(dcf.wave(minutes)), minutes)

    def test_refused(self):
        good = dcf.minutes_of(datetime(2027, 5, 6, 7, 8), 3, random.Random(1))
        for spoil, text in {"length": "a mark of", "half": "a mark of", "place": "beside its place", "mark 59": "minute with|no silent",
                            "missing": "minute with|wrong parity|marks"}.items():  # fmt: skip
            self.refuse(text, dcf.read, dcf.wave(good, spoil=spoil))
        self.refuse("a mark of", dcf.read, dcf.wave(good, late=dcf.SLACK + 1000))
        self.refuse("the time goes on by", dcf.read, dcf.wave([good[0], good[2]]))
        for bit, text in ((0, "second 0"), (20, "second 20"), (17, "time zones"), (25, "parity of the minute"), (30, "of the hour"),
                          (50, "of the date"), (16, "A1"), (19, "A2")):  # fmt: skip
            bits = list(good[1].bits)
            bits[bit] ^= 1
            self.refuse(text, dcf.read, dcf.wave([good[0].bits, bits, good[2].bits]))
        bits = list(good[1].bits)
        bits[17], bits[18] = 0, 1
        self.refuse("time zone", dcf.read, dcf.wave([good[0].bits, bits]))
        bits = list(good[1].bits)
        bits[42], bits[43] = 1 - bits[42], 1 - bits[43]
        self.refuse("of the week", dcf.read, dcf.wave([good[0].bits, bits]))
        upside = [(ps, 1 - level) for ps, level in dcf.wave(good)]
        self.refuse("a mark of|begins", dcf.read, upside)


    def test_limits(self):
        """The limits written out again, so that a wrong constant in the model shows."""
        good = dcf.minutes_of(datetime(2027, 5, 6, 7, 8), 2, random.Random(4))
        for late in (-12.8, 12.8):
            dcf.read(dcf.wave(good, late=late * US))
        for late in (-13.0, 13.0):
            self.refuse("a mark of", dcf.read, dcf.wave(good, late=late * US))
        trace = dcf.wave(good)
        for us, text in ((12.8, None), (13.0, "beside its place")):
            moved = [(ps + us * US if k in (41, 42) else ps, level) for k, (ps, level) in enumerate(trace)]
            self.refuse(text, dcf.read, moved) if text else dcf.read(moved)


# ---- Gray code ---------------------------------------------------------------------------------------

class Graycode(Case):
    def test_code(self):
        self.assertEqual([gray.code(p) for p in range(8)], [0b000, 0b001, 0b011, 0b010, 0b110, 0b111, 0b101, 0b100])
        self.assertTrue(all(gray.position(gray.code(p)) == p for p in range(256)))

    def test_good(self):
        for n in range(2, 9):
            for seed in range(8):
                rng = random.Random(seed)
                path = gray.walk(rng, n, 400 if n < 7 else 1200)
                steps = gray.read(gray.wave(path, n, shake=1 / 3, rng=rng, pause=0.05), n)
                self.assertEqual([s.position for s in steps], path)
                self.assertGreater(max(s.count for s in steps), (1 << n) // 2)
            turn = [p % (1 << n) for p in range(600)]
            for path in (turn, turn[::-1]):
                trace = gray.wave(path, n, shake=1 / 3, rng=rng)
                self.assertEqual(len(gray.steady(trace, n, gray.STATE)), 600)
                self.assertEqual(gray.read(grid(gray.wave(path, n)), n)[-1].count, 599 if path is turn else -599)

    def test_refused(self):
        rng = random.Random(3)
        for n in range(2, 9):
            path = [p % (1 << n) for p in range(100)]
            self.refuse("wires change", gray.read, gray.wave(path, n, spoil="jump"), n)
            self.refuse("wires change", gray.read, gray.wave(path, n, spoil="binary"), n)
            self.refuse("a state of", gray.read, gray.wave(path, n, spoil="short"), n)
            self.refuse("is no step|wires change|a state of", gray.read, gray.wave(path, n, spoil="wire"), n)
            self.refuse("a state of", gray.read, gray.wave(path, n, state=gray.STATE * 0.6), n)
            self.refuse("faster than", gray.steady, gray.wave(path, n), n, gray.STATE * 0.9)
            self.refuse("degrees", gray.steady, gray.wave(path, n, state=4 * gray.STATE, shake=0.5, rng=rng), n, 4 * gray.STATE)
        path = [p % 4 for p in range(50)]                  # the shortest state is 60 degrees at 100 kHz, 1.667 us
        gray.read(gray.wave(path, 2, state=1.667 * US), 2)
        self.refuse("a state of", gray.read, gray.wave(path, 2, state=1.66 * US), 2)
        self.refuse("a word of", gray.read, [(0, 0), (gray.STATE, 4)], 2)


# ---- TDM ---------------------------------------------------------------------------------------------

FORMS = [tdm.Format(slots, width, bits, delay) for slots, width, bits in
         ((8, 32, 24), (4, 32, 24), (16, 16, 16), (4, 16, 16), (8, 24, 24), (16, 32, 32)) for delay in (1, 0)]  # fmt: skip


def period_of(form, rate):
    return 1e12 / (form.slots * form.width * rate)


def samples(form, count, seed):
    rng = random.Random(seed)
    return [[rng.getrandbits(form.bits) for _ in range(form.slots)] for _ in range(count)]


class TdmAudio(Case):
    def test_good(self):
        for form in FORMS:
            size, frames = form.slots * form.width, samples(form, 6, 1)
            for rate in (4000, 44100, 48000, 96000, 192000):
                period = period_of(form, rate)
                if not tdm.FAST - 1 <= period <= tdm.SLOW + 1:
                    continue
                for high in (1, size // 2, size - 1):
                    self.assertEqual(tdm.read(tdm.wave(form, frames, period, high=high), form), frames)
                share = tdm.HALF / period
                for duty in (share, 1 - share):            # BCK at its shortest, and all changes as late as they may come
                    late = period * (1 - duty) - tdm.SETUP
                    self.assertEqual(tdm.read(tdm.wave(form, frames, period, duty=duty, lag=late), form), frames)
                    early = -(period * duty - tdm.HOLD)
                    self.assertEqual(tdm.read(tdm.wave(form, frames, period, duty=duty, lag=early), form), frames)
            slow = tdm.wave(form, frames, 5 * TICK, high=1, lag=0) if size <= 256 else None
            if slow:
                self.assertEqual(tdm.read({name: grid(trace) for name, trace in slow.items()}, form), frames)

    def test_talker(self):
        for form in FORMS:
            frames = samples(form, 6, 2)
            period = max(period_of(form, 48000), 80 * NS)
            for lag in (0, tdm.LATE - 1):
                for late in (0, -period / 2 + 12 * NS, period / 2 - 12 * NS if form.delay else 5 * NS):
                    if not form.delay and late + lag > period / 2 - tdm.SETUP:
                        continue
                    wires = tdm.clock(form, 5, period, high=3, lag=late)
                    talker, data = tdm.Talker(form, frames, lag), [(-(10**9), 0)]
                    events = sorted({ps for name in wires for ps, _ in wires[name]})
                    while events or talker.due is not None:
                        ps = min([t for t in (events[0] if events else None, talker.due) if t is not None])
                        if events and events[0] == ps:
                            events.pop(0)
                        out = talker.step(ps, *(tdm.level(wires[name], ps) for name in ("bck", "lrck")))
                        if out != data[-1][1]:
                            data.append((ps, out))
                    self.assertEqual(tdm.read(wires | {"data": data}, form)[:5], frames[:5], (form, lag, late))

    def test_refused(self):
        for form in FORMS:
            size, frames, period = form.slots * form.width, samples(form, 6, 3), max(period_of(form, 48000), 80 * NS)
            self.refuse("before BCK rises", tdm.read, tdm.wave(form, frames, period, spoil="setup"), form)
            self.refuse("after BCK rose", tdm.read, tdm.wave(form, frames, period, spoil="hold"), form)
            self.refuse("a frame of", tdm.read, tdm.wave(form, frames, period, spoil="frame"), form)
            self.refuse("18 are needed", tdm.read, tdm.wave(form, frames, period, duty=17 * NS / period), form)
            self.refuse("a period of BCK", tdm.read, tdm.wave(form, frames, 38 * NS), form)
            self.refuse("a period of BCK|frames in a second", tdm.read, tdm.wave(form, frames, period_of(form, 3990)), form)
            self.refuse("never rises", tdm.read, tdm.wave(form, frames, period, high=0), form)
            for spoil in ("shift", "low bit first"):
                self.assertNotEqual(tdm.read(tdm.wave(form, frames, period, spoil=spoil), form), frames)
            other = form._replace(delay=1 - form.delay)
            self.assertNotEqual(tdm.read(tdm.wave(form, frames, period, high=size // 2), other), frames)


    def test_limits(self):
        """10 ns around the rising edge, 18 ns for half a period, written out again."""
        form = FORMS[0]
        frames = samples(form, 4, 4)
        for name in ("data", "lrck"):
            for ns, text in ((10.1, None), (9.9, "10 are needed")):
                for side in (-ns, ns):                     # the rising edge is 50 ns after the falling one
                    wires = tdm.wave(form, frames, 100 * NS, high=5)
                    wires[name] = [wires[name][0]] + [(ps + (50 + side) * NS, level) for ps, level in wires[name][1:]]
                    self.refuse(text, tdm.read, wires, form) if text else tdm.read(wires, form)
        for ns, text in ((18.1, None), (17.9, "18 are needed")):
            for duty in (ns / 50, 1 - ns / 50):
                wires = tdm.wave(form, frames, 50 * NS, duty=duty, lag=0 if duty < 0.5 else -20 * NS)
                self.refuse(text, tdm.read, wires, form) if text else tdm.read(wires, form)


# ---- PDI ---------------------------------------------------------------------------------------------

def session(seed, breaks=True, guard=7):
    """All instructions with all sizes, on random addresses and data. Gives the ops and what must come back."""
    rng, ops, want, memory = random.Random(seed), [("key",)], [None], {}

    def add(op, result=None):
        ops.append(op)
        want.append(result)

    base = rng.randrange(1 << 32) & 0xFFFF0000             # LDS and STS with short addresses keep the high bytes
    add(("stcs", 2, guard))
    add(("ldcs", 2), guard)
    add(("ldcs", 0), 2)
    add(("st", "ptr", 4, base))
    for asize in (1, 2, 3, 4):
        for dsize in (1, 2, 3, 4):
            address = base & ~0xFF | rng.randrange(0x40)
            value = rng.getrandbits(8 * dsize)
            add(("sts", asize, dsize, address & (1 << 8 * asize) - 1, value))
            add(("lds", asize, dsize, address & (1 << 8 * asize) - 1), value)
    for size in (1, 2, 3, 4):
        for count in (0, 1, 7):
            values = [rng.getrandbits(8 * size) for _ in range(count + 1)]
            start = base + rng.randrange(0x8000)
            add(("st", "ptr", 4, start))
            add(("repeat", size, count))
            add(("st", "*++", size, values))
            add(("ld", "ptr", 4), start + size * (count + 1))
            add(("st", "ptr", 4, start))
            add(("repeat", 1, count))
            add(("ld", "*++", size), values if count else values[0])
            add(("st", "ptr", 4, start))
            add(("st", "*", size, values[0]))
            add(("ld", "*", size), values[0])
            add(("ld", "ptr", size), start & (1 << 8 * size) - 1)
        if breaks:
            add(("bad", rng.randrange(256), ("parity", "stop", "stop 2")[size % 3]))
            add(("break", 12))
            add(("break", rng.randrange(12, 40)))
            add(("ldcs", 2), guard)
    add(("stcs", 1, 0x59))
    add(("ldcs", 1), 1)
    add(("stcs", 1, 0))
    add(("ldcs", 1), 0)
    return ops, want


class AvrPdi(Case):
    def test_by_hand(self):
        """LDCS of register 2 after 16 clocks, and an answer 0x07 after 128 idle bits, from figures 32-4 and 32-14."""
        clk, data, programmer, _ = pdi.wave([("ldcs", 2)], US)
        bits = "".join(map(str, pdi.sample(clk, data)))
        self.assertTrue(bits.startswith("1" * 16 + "0" + "01000001" + "0" + "11" + "1" * 128 + "0" + "00000000" + "0" + "11"), bits)
        self.assertEqual(pdi.frame(0x07), [0, 1, 1, 1, 0, 0, 0, 0, 0, 1, 1, 1])
        self.assertEqual(programmer.results, [0])

    def test_good(self):
        for seed, (guard, period, idle) in enumerate(((7, US, 0), (0, US, 0), (5, 100 * NS, 3), (3, 10 * US, 1), (6, 200 * NS, 5))):
            ops, want = session(seed, guard=guard)
            rng = random.Random(seed)
            target = pdi.Target({}, lag=10 * NS, idle=idle, rng=rng)
            clk, data, programmer, target = pdi.wave(ops, period, target=target, idle=idle, rng=rng)
            self.assertEqual(programmer.errors, [])
            self.assertEqual(target.errors, [])
            self.assertEqual(programmer.results, want)
            self.assertEqual((target.wakes, target.state, target.breaks, len(target.faults)), (1, "on", 8, 4))
            self.assertEqual(len(target.heard), len(ops) - 4)

    def test_heard(self):
        ops, _ = session(9, breaks=False)
        clk, data, _, target = pdi.wave(ops, US)
        said = pdi.read(clk, data)
        self.assertEqual(len(said), len(ops))
        self.assertEqual([text.split()[0] for text in said], [name.split()[0] for name, *_ in target.heard])
        self.assertEqual(said[0], "KEY 0x1289ab45cdd888ff")

    def test_slowest(self):
        _, _, programmer, target = pdi.wave([("stcs", 2, 7), ("ldcs", 2)], pdi.SLOWEST, before=99 * US)
        self.assertEqual((programmer.errors, target.errors, programmer.results), ([], [], [None, 7]))

    def test_break_in_an_answer(self):
        """A BREAK while the target sends is a collision. The second one, after a bit of 1, brings it back, 32.3.6."""
        ldcs, bits = pdi.frame(0x82), [1] * 16 + pdi.frame(0xC2) + pdi.frame(7)
        bits += ldcs + [None] * 5                          # 2 idle bits, then the target is in its answer
        first, second = bits + [0] * 12 + [1], [0] * 12 + [1]
        for sent, breaks, state, heard in ((first, 0, "error", 2), (first + second + ldcs, 1, "on", 4)):
            target, ps = pdi.Target({}, lag=10 * NS), 0
            target.step(0, 1, 1)
            for k, bit in enumerate(sent):
                ps = (2 + k) * US
                for at, clk in ((ps, 0), (ps + 10 * NS, 0), (ps + 500 * NS, 1)):
                    target.step(at, clk, bit)
            self.assertEqual((target.breaks, target.state, len(target.heard)), (breaks, state, heard), target.heard)
            self.assertIn("collision", target.faults[0])

    def test_refused_by_target(self):
        def run(ops, period=US, **options):
            return pdi.wave(ops, period, **options)[3]

        self.told("before the key", run([("sts", 1, 1, 0, 0)]))
        self.told("not judged", run([("key",), ("repeat", 1, 2), ("sts", 1, 1, 0, 0)]))
        self.told("1000 are needed", run([("idle", 1)], before=900 * NS))
        self.told("first clock comes", run([("idle", 1)], before=102 * US))
        self.told("the clock is high", run([("idle", 3), ("key",)], lag=0.6 * US))
        self.assertNotEqual(run([("key",)], spoil="wake").heard, [("KEY", pdi.KEY)])
        self.assertEqual(run([("key",)], period=101 * US, spoil="slow").heard, [])
        for fault in ("parity", "stop", "stop 2"):
            target = run([("bad", 0x82, fault), ("ldcs", 2)])
            self.assertEqual((target.state, target.heard, len(target.faults)), ("error", [], 1))
        self.assertEqual(run([("bad", 0x82, "parity"), ("break", 11), ("key",)]).heard, [])
        self.assertEqual(len(run([("bad", 0x82, "parity"), ("break", 12), ("key",)]).heard), 2)

    def test_refused_by_programmer(self):
        for fault in ("parity", "stop", "stop 2"):
            tool = pdi.wave([("ldcs", 2)], US, target=pdi.Target(spoil=[fault]))[2]
            self.told("parity" if fault == "parity" else "stop bit", tool)
        target = pdi.Target()
        tool = pdi.wave([("stcs", 2, 6), ("ldcs", 2)], US, target=target)[2]
        self.assertEqual(tool.errors, [])
        self.told("no answer", pdi.wave([("ldcs", 2)], US, target=pdi.Target(idle=1000))[2])

        class Quick(pdi.Target):
            def reply(self, ps):
                super().reply(ps)
                del self.queue[:1]

        self.told("begins after 127", pdi.wave([("ldcs", 2)], US, target=Quick())[2])

        class Late(pdi.Target):
            def fail(self, ps, why):
                pass

        self.told("the clock is high", pdi.wave([("ldcs", 2)], US, target=Late(lag=0.7 * US))[2])

    def test_refused_by_ear(self):
        clk, data, _, _ = pdi.wave([("stcs", 2, 7)], US)
        self.refuse("while the clock is high", pdi.read, clk, [(ps + 0.4 * US, v) for ps, v in data])
        self.refuse("switches PDI off", pdi.read, *([(ps + (101 * US if ps > clk[60][0] else 0), v) for ps, v in trace] for trace in (clk, data)))
        clk, data, _, _ = pdi.wave([("bad", 0xC2, "parity")], US)
        self.refuse("wrong parity", pdi.read, clk, data)
        self.refuse("16 clocks", pdi.read, *pdi.wave([("ldcs", 2)], US, spoil="wake")[:2])
        self.refuse("against each other", pdi.join, 1, 0, 1)
        self.refuse("reserved", pdi.shape, 0x2C)
        self.refuse("bit 4", pdi.shape, 0x90)


# ---- LPC ---------------------------------------------------------------------------------------------

def bus_cycles(seed, count=40, waits=True, kinds=tuple(lpc.KINDS)):
    rng, out = random.Random(seed), []
    for k in range(count):
        kind = kinds[k % len(kinds)]
        size = rng.choice((1, 2, 4)) if kind.startswith("firmware") else 1
        address = rng.randrange(1 << 4 * lpc.KINDS[kind][2]) // size * size
        some = rng.choice(("", "5", "5" * 8, "6", "6" * 30)) if waits else ""
        out.append(lpc.Cycle(kind, address, rng.randbytes(size), some, rng.choice((0, 0, 0, 10)) if waits else 0))
    return out


def lpc_meet(host, peripheral, period, count, high=None, wrap=None):
    """Both devices on one bus. wrap changes what the peripheral drives."""
    clk = lpc.clock(period, count, high=high)
    up, lframe, mine, yours = clk[0][1], 1, None, None
    events = clk[1:]
    ps = 0
    while events:
        times = [t for t in (events[0][0], host.due, peripheral.due) if t is not None]
        if min(times) < ps:
            raise RuntimeError(f"time runs back at {ps}")
        ps = min(times)
        if events[0][0] == ps:
            up = events.pop(0)[1]
        for _ in range(3):
            lframe, mine = host.step(ps, up, yours)
            yours = peripheral.step(ps, up, lframe, mine)
        if host.finished:
            break


class Lpc(Case):
    def test_by_hand(self):
        """Memory read of 0x89ABCDEF with one short wait and data 0xA7, by hand from table 6."""
        host, other = lpc.head(lpc.Cycle("memory read", 0x89ABCDEF, b"\xa7", "5"))
        self.assertEqual(host, [0, 4, 8, 9, 10, 11, 12, 13, 14, 15, 15])
        self.assertEqual(other, [5, 0, 7, 10, 15])
        host, other = lpc.head(lpc.Cycle("io write", 0x3F8, b"\x41"))
        self.assertEqual((host, other), ([0, 2, 0, 3, 15, 8, 1, 4, 15], [0, 15]))

    def test_good(self):
        for seed in range(10):
            cycles = bus_cycles(seed)
            for valid, high in ((2 * NS, 11 * NS), (11 * NS, 19 * NS), (6 * NS, None)):
                for low, gap in ((1, 0), (3, 2)):
                    wires = lpc.wave(cycles, high=high, valid=valid, low=low, gap=gap)
                    self.assertEqual(lpc.read(wires), cycles)
            self.assertEqual(lpc.read(lpc.wave(cycles, 200 * NS), 200 * NS), cycles)

    def test_devices(self):
        for seed in range(6):
            for period, valid, off in ((30 * NS, 11 * NS, 28 * NS), (30 * NS, 2 * NS, 2 * NS), (200 * NS, 5 * NS, 20 * NS)):
                want = bus_cycles(seed)
                memory = {(c.kind.split()[0], c.address + k): b for c in want if c.kind.endswith("read") for k, b in enumerate(c.data)}
                keep = {}
                for c in want:                             # a later write may change what an earlier read gave
                    for k, b in enumerate(c.data):
                        keep.setdefault((c.kind.split()[0], c.address + k), b)
                self.assertTrue(memory)
                host = lpc.Host([c._replace(data=bytes(len(c.data))) if c.kind.endswith("read") else c for c in want], valid, off, gap=seed % 3)
                other = lpc.Peripheral(memory, [(c.waits, c.sync) for c in want], valid, off)
                lpc_meet(host, other, period, 4000)
                self.assertEqual((host.errors, other.errors), ([], []))
                self.assertEqual(host.results, want)
                self.assertEqual(other.heard, want)

    def test_abort(self):
        cycles = bus_cycles(1, 6)
        host, other = lpc.Host(cycles, low=2), lpc.Peripheral({}, [None, ("5" * 9, 0), None, ("5" * 8, 0), ("", 0), ("6" * 50, 10)])
        lpc_meet(host, other, 30 * NS, 1000)
        self.assertEqual((host.errors, other.errors), ([], []))
        self.assertEqual([r if isinstance(r, str) else "ok" for r in host.results], ["silent", "slow", "silent", "ok", "ok", "ok"])
        self.assertEqual(other.aborts, 3)

    def test_refused(self):
        cycles = bus_cycles(2, 12, waits=False)
        texts = {"early": "after LCLK rose", "late": "before LCLK rises", "turn": "turn-around|type|START", "cut": "ends inside|turn-around|SYNC"}
        for spoil, text in texts.items():
            self.refuse(text, lpc.read, lpc.wave(cycles, spoil=spoil))
        for spoil in ("address", "data"):
            self.assertNotEqual(lpc.read(lpc.wave(cycles[2:3] * 3, spoil=spoil)), cycles[2:3] * 3)
        self.refuse("a period", lpc.read, lpc.wave(cycles, 29 * NS))
        self.refuse("LCLK is high", lpc.read, lpc.wave(cycles, high=10 * NS))
        self.refuse("LCLK is low", lpc.read, lpc.wave(cycles, high=20 * NS))
        self.refuse("after LCLK rose", lpc.read, lpc.wave(cycles, valid=12 * NS))
        self.refuse("after LCLK rose", lpc.read, lpc.wave(cycles, valid=1 * NS))
        self.refuse("clocks of 0101", lpc.read, lpc.wave([cycles[0]._replace(waits="5" * 9)]))
        self.refuse("in one SYNC", lpc.read, lpc.wave([cycles[0]._replace(waits="56")]))
        self.refuse("is reserved", lpc.read, lpc.wave([cycles[0]._replace(sync=3)]))

    def test_refused_by_devices(self):
        def play(slots, valid=6 * NS):
            """A host made of (LFRAME#, what it drives) for each clock."""
            other = lpc.Peripheral({}, valid=2 * NS, off=2 * NS)
            lframe, lad = 1, None
            events = {ps: up for ps, up in lpc.clock(30 * NS, len(slots) + 4)}
            changes = {round(k * 30 * NS + valid): slot for k, slot in enumerate(slots)}
            todo = sorted([*events, *changes])
            up = 0
            while todo:
                ps = todo.pop(0)
                if other.due is not None and other.due < ps:
                    todo.insert(0, ps)
                    ps = other.due
                up = events.get(ps, up)
                lframe, lad = changes.get(ps, (lframe, lad))
                other.step(ps, up, lframe, lad)
            return other

        read = [(1, None), (0, 0), (1, 0), (1, 1), (1, 2), (1, 3), (1, 4), (1, 15)]
        self.assertEqual(play(read + [(1, None)] * 9).errors, [])
        self.assertEqual(play(read + [(1, None)] * 9).heard[0].address, 0x1234)
        self.told("in the time of the other side", play(read + [(1, 15)] * 6))
        self.told("not 1111 in the turn-around", play(read[:-1] + [(1, 0)] + [(1, None)] * 9))
        self.told("nobody drives 1111", play(read[:-1] + [(1, None)] * 9))
        self.told("cycle type", play([(1, None), (0, 0), (1, 12), (1, None)]))
        self.told("START", play([(1, None), (0, 7), (1, 0), (1, None)]))
        self.told("after LCLK rose", play(read + [(1, None)] * 9, valid=12 * NS))
        self.told("4 are needed", play(read + [(1, None)] * 2 + [(0, 15), (1, None)] + [(1, None)] * 9))
        host = lpc.Host([lpc.Cycle("io read", 0x1234, b"\0")])
        lpc_meet(host, lpc.Peripheral({}, [("56", 0)]), 30 * NS, 60)
        self.told("in one SYNC", host)
        host = lpc.Host([lpc.Cycle("io read", 0x1234, b"\0")])
        lpc_meet(host, lpc.Peripheral({}, [("", 3)]), 30 * NS, 60)
        self.told("is reserved", host)
        late = lpc.Peripheral({})
        late.valid = 15 * NS
        host = lpc.Host([lpc.Cycle("io read", 0x1234, b"\0")])
        lpc_meet(host, late, 30 * NS, 60)
        self.told("after LCLK rose", host)
        keeps = lpc.Peripheral({})
        keeps.off = 60 * NS
        host = lpc.Host([lpc.Cycle("io read", 0x1234, b"\0")] * 2)
        lpc_meet(host, keeps, 30 * NS, 60)
        self.told("in the time of the other side|still drives", host)


    def test_limits(self):
        """7 ns before the edge, 2 and 11 ns after it, 3 silent clocks, 8 short waits, 4 clocks of abort, written out again."""
        cycles = bus_cycles(3, 6, waits=False)
        for valid, strict, text in ((2.0, True, None), (1.9, True, "2 to 11"), (11.0, True, None), (11.1, True, "2 to 11"),
                                    (23.0, False, None), (23.1, False, "7 are needed")):  # fmt: skip
            wires = lpc.wave(cycles, 30 * NS, valid=valid * NS)
            self.refuse(text, lpc.read, wires, strict=strict) if text else lpc.read(wires, strict=strict)
        self.assertEqual((lpc.SHORT, lpc.SILENT, lpc.ABORT, lpc.OFF), (8, 3, 4, 28_000))


# ---- The decoders of sigrok --------------------------------------------------------------------------

class Sigrok(Case):
    """One call of the image for all signals. Every test takes its own result out of it."""

    jobs = {}

    @classmethod
    def add(cls, name, rate, traces, until, stack, shown):
        """traces: one for each channel, or one trace of words."""
        step, data, at = 1e12 / rate, bytearray(), [0] * len(traces)
        begin = min(trace[0][0] for trace in traces)
        for k in range(int((until - begin) / step)):
            ps, byte = begin + (k + 0.5) * step, 0
            for c, trace in enumerate(traces):
                while at[c] + 1 < len(trace) and trace[at[c] + 1][0] <= ps:
                    at[c] += 1
                byte |= trace[at[c]][1] << c
            data.append(byte)
        cls.jobs[name] = (rate, bytes(data), stack, shown)

    @classmethod
    def setUpClass(cls):
        if subprocess.run(["docker", "image", "inspect", "letterpress-sigrok"], capture_output=True).returncode:
            raise unittest.SkipTest("no docker image letterpress-sigrok")
        rng = random.Random(7)
        cls.minutes = dcf.minutes_of(datetime(2027, 7, 14, 21, 58), 4, rng)
        cls.leap = dcf.minutes_of(LEAP, 5, rng, date(2016, 12, 31))
        for name, minutes in (("dcf", cls.minutes), ("dcf_leap", cls.leap)):
            trace = dcf.wave(minutes)
            cls.add(name, 1000, [trace], trace[-1][0] + 10**12, "dcf77:data=0", "dcf77")
        cls.paths = {}
        for n in range(2, 9):
            cls.paths[n] = gray.wave(gray.walk(random.Random(n), n, 700), n, shake=1 / 3, rng=rng, pause=0.03)
            pins = ":".join(f"d{k}={k}" for k in range(n))
            for row in ("phase", "count"):
                cls.add(f"gray{n}{row}", 2_000_000, [cls.paths[n]], cls.paths[n][-1][0] + 10 * US, f"graycode:{pins}", f"graycode={row}")
        cls.sounds = {}
        for k, form in enumerate(FORMS):
            cls.sounds[k] = samples(form, 5, 50 + k)
            wires = tdm.wave(form, cls.sounds[k], 80 * NS, high=(1, form.width)[k % 3 == 0])
            stack = f"tdm_audio:clock=0:frame=1:data=2:bps={form.width}"
            cls.add(f"tdm{k}", 100_000_000, [wires[w] for w in ("bck", "lrck", "data")], wires["bck"][-1][0], stack, "tdm_audio")
        cls.pdi = {}
        for name, breaks in (("pdi", False), ("pdi_break", True)):
            ops, _ = session(5, breaks)
            ops = [op for op in ops if op[0] != "bad"]
            clk, data, _, _ = pdi.wave(ops, US)
            cls.pdi[name] = pdi.read(clk, data)
            cls.add(name, 10_000_000, [clk, data], clk[-1][0] + US, "avr_pdi:reset=0:data=1", "avr_pdi=cmd-data")
        stack = "lpc:lframe=0:lclk=1:lad0=2:lad1=3:lad2=4:lad3=5"
        cls.bus = {
            "reads": bus_cycles(4, 20, False, ("memory read", "io read")), "waits": [lpc.Cycle("memory read", 0x12345678, b"\xa7", "55")],
            "writes": [lpc.Cycle("memory write", 0x12345678, b"\xa7")], "usual": [lpc.Cycle("memory read", 0x12345678, b"\xa7")],
        }  # fmt: skip
        for name, cycles in cls.bus.items():
            corner = {"valid": 6 * NS} if name == "usual" else {"valid": 11 * NS, "frame": 5 * NS, "high": 11 * NS}
            wires = lpc.wave(cycles, **corner)
            if lpc.read(wires) != cycles:
                raise AssertionError("the signal for the decoder is not a right one")
            cls.add("lpc_" + name, 1_000_000_000, [wires["lframe"], wires["lclk"], wires["lad"]], wires["lclk"][-1][0], stack, "lpc")
        with tempfile.TemporaryDirectory() as folder:
            script = []
            for name, (rate, data, stack, shown) in cls.jobs.items():
                Path(folder, name + ".bin").write_bytes(data)
                script.append(f"sigrok-cli -I binary:numchannels=8:samplerate={rate} -i {name}.bin -P {stack} -A {shown} > {name}.txt 2>&1 &")
            Path(folder, "run.sh").write_text("\n".join(script + ["wait"]))
            subprocess.run(["docker", "run", "--rm", "-v", f"{folder}:/w", "-w", "/w", "letterpress-sigrok", "sh", "run.sh"], check=True)
            cls.text = {name: Path(folder, name + ".txt").read_text() for name in cls.jobs}

    def lines(self, name):
        self.assertNotIn("Traceback", self.text[name])
        return [re.sub(r"^[a-z0-9_]+-\d+: ", "", line) for line in self.text[name].splitlines()]

    def test_dcf77(self):
        got = [line for line in self.lines("dcf") if not re.match(r"Bit \d+|Unknown bit", line)]
        want = [text for one in self.minutes for text in dcf.lines(one.bits)] + ["Start of minute (always 0)"]
        self.assertEqual(got, want)
        raw = [int(m[1]) for m in re.finditer(r": Bit \d+: (\d)", self.text["dcf"])]
        self.assertEqual(raw, [b for one in self.minutes for b in one.bits] + [0])

    def test_dcf77_leap_second(self):
        """It says "Invalid DCF77 bit: 59", but reads the long minute and the next ones."""
        got = [line for line in self.lines("dcf_leap") if not re.match(r"Bit \d+|Unknown bit", line)]
        want = [text for one in self.leap for text in dcf.lines(one.bits)] + ["Start of minute (always 0)"]
        self.assertEqual(got, want)
        self.assertEqual(got.count("Invalid DCF77 bit: 59"), 1)

    def test_graycode(self):
        for n, trace in self.paths.items():
            phases, counts = gray.printed(trace, n)
            self.assertEqual((self.lines(f"gray{n}phase"), self.lines(f"gray{n}count")), (phases, counts))
            self.assertGreater(len(phases), 500)

    def test_tdm_audio(self):
        for k, form in enumerate(FORMS):
            want = tdm.printed(self.sounds[k], form)
            if form.delay:
                self.assertEqual(self.lines(f"tdm{k}")[: len(want)], want)

    def test_limit_tdm_audio_left_justified(self):
        """There is no option for data that begin with LRCK: every sample comes one bit late."""
        for k, form in enumerate(FORMS):
            if not form.delay:
                want = tdm.printed(self.sounds[k], form)
                got = self.lines(f"tdm{k}")
                self.assertNotEqual(got[: len(want)], want)
                first, second = (int(line.split(": ")[1], 16) for line in want[:2])
                late = (first << 1 | second >> form.width - 1) & (1 << form.width) - 1
                self.assertEqual(int(got[0].split(": ")[1], 16), late)

    def test_avr_pdi(self):
        self.assertEqual(self.lines("pdi"), self.pdi["pdi"])

    def test_fault_avr_pdi_break(self):
        """It falls over at the end of the first BREAK."""
        self.assertIn("TypeError: argument 2 must be int, not None", self.text["pdi_break"])
        before = self.pdi["pdi_break"].index("BREAK")
        got = [line for line in self.text["pdi_break"].splitlines() if line.startswith("avr_pdi-1")]
        self.assertEqual(len(got), before)
        self.assertGreater(len(self.pdi["pdi_break"]), before + 8)

    def fields(self, name):
        return [line for line in self.lines("lpc_" + name) if re.match("Cycle type|Address|SYNC|DATA", line)]

    def test_lpc_reads(self):
        """The one corner of the timing where it reads right: LFRAME# early, LAD 11 ns after the edge, LCLK high for 11 ns."""
        want = []
        for c in self.bus["reads"]:
            digits = lpc.KINDS[c.kind][2]
            name = "Memory read" if digits == 8 else "I/O read"
            want += [f"Cycle type: {name}", f"Address: 0x{c.address:0{digits}x}", "SYNC, cycle 0: 0000", f"DATA: 0x{c.data[0]:02x}"]
        self.assertEqual(self.fields("reads"), want)

    def test_fault_lpc(self):
        self.assertIn("Address: 0x11223344", self.fields("usual"))             # the same cycle with LAD 6 ns after the edge
        self.assertIn("DATA: 0x05", self.fields("waits"))                      # takes the second wait for data
        self.assertNotIn("DATA: 0xa7", self.fields("writes"))                  # expects SYNC where the data are
        for name in ("usual", "waits", "writes"):
            self.assertNotIn("DATA: 0xa7", self.fields(name))


if __name__ == "__main__":
    unittest.main()
