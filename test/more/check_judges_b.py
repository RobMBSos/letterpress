# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The judges of list B must accept right signals up to the edge of the tolerance and refuse damaged ones.

    python3 test/more/check_judges_b.py            about 10 seconds, no simulator

The class Sigrok gives signals of four judges to decoders of the sigrok project, which are not ours. It needs the
docker image letterpress-sigrok (tools/sigrok.Dockerfile) and says "skipped" without it. There is no sigrok decoder
for MIL-STD-1553B and ARINC 429 there: they are compared with drawings made by hand from the text of the standard."""

import random
import re
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import arinc429_judge as arinc
import dali_judge as dali
import dmx_judge as dmx
import mil1553_judge as mil
import modbus_judge as modbus
import usbpd_judge as pd
from standards import Wrong

US, MS = 1_000_000, 1_000_000_000
TICK = 1e12 / 60e6                                         # the chip can only place an edge on a clock of 60 MHz


def grid(trace):
    """The same signal with every edge on the next clock."""
    return [(round(round(ps / TICK) * TICK), level) for ps, level in trace]


def moved(trace, k, ps):
    """Edge k comes later by ps."""
    return [(t + ps if i == k else t, level) for i, (t, level) in enumerate(trace)]


def later(trace, start):
    """The trace without its rest level, moved so that time 0 is at `start`."""
    return [(ps + start, level) for ps, level in trace[1:]]


def meet(a, b, until, rest=None):
    """Two devices on one wire, or on two. Each hears what the other drives. Gives both traces."""
    now, out, traces, stuck = 0, [rest, rest], ([(0, rest)], [(0, rest)]), 0
    while True:
        times = [due for due in (a.due, b.due) if due is not None]
        if not times or min(times) > until:
            return traces
        stuck = stuck + 1 if min(times) <= now else 0
        if stuck > 50:
            raise RuntimeError(f"no progress at {now}: {a.due} and {b.due}")
        now = max(now, min(times))
        for _ in range(3):
            for k, device in enumerate((a, b)):
                level = device.step(now, out[1 - k])
                if level != out[k]:
                    out[k] = level
                    traces[k].append((now, level))


class Player:
    """A side that only plays a trace and hears nothing."""

    def __init__(self, trace):
        self.trace, self.level = list(trace), trace[0][1]

    @property
    def due(self):
        return self.trace[0][0] if self.trace else None

    def step(self, ps, _):
        while self.trace and self.trace[0][0] <= ps:
            self.level = self.trace.pop(0)[1]
        return self.level


class Case(unittest.TestCase):
    def refuse(self, text, call, *args, **options):
        with self.assertRaisesRegex(Wrong, text):
            call(*args, **options)

    def clean(self, *devices):
        for device in devices:
            self.assertEqual(device.errors, [])


# ---- USB Power Delivery ------------------------------------------------------------------------

class UsbPd(Case):
    head = pd.header(pd.SOURCE_CAPABILITIES, 2, 4, 1, 1)
    objects = (0x0801912C, 0x0002D12C)

    def wave(self, **options):
        return pd.wave(self.head, self.objects, **options)

    def test_good(self):
        for seed in range(60):
            rng = random.Random(seed)
            objects = tuple(rng.randrange(1 << 32) for _ in range(seed % 8))
            head = pd.header(rng.randrange(32), len(objects), seed % 8, seed & 1, seed >> 1 & 1)
            for off in (-0.1, 0, 0.1):
                got = pd.read(pd.wave(head, objects, off=off, shake=0.015, drift=rng.choice((-0.0006, 0, 0.0006)), rng=rng))
                self.assertEqual((got.sop, got.header, got.objects), ("SOP", head, objects))
                got = pd.read(pd.wave(head, objects, off=off, shake=0.07, rng=rng), edge=pd.EDGE_RX)
                self.assertEqual((got.header, got.objects), (head, objects))
            self.assertEqual(pd.read(pd.wave(head, objects, drift=(-0.0025, 0.0025)[seed & 1])).objects, objects)
            self.assertEqual(pd.read(grid(pd.wave(head, objects))).objects, objects)
            two = [(ps, level or 0) for ps, level in pd.wave(head, objects)]
            self.assertEqual(pd.read(two).objects, objects)

    def test_known_values(self):
        body = pd.payload(self.head, self.objects)
        self.assertEqual(~zlib.crc32(body + pd.crc(body)) & 0xFFFFFFFF, int(f"{0xC704DD7B:032b}"[::-1], 2))    # the residue, section 5.6.2
        self.assertEqual(self.head, 0x29A1)                # by hand from table 6-1
        bits = pd.frame_bits(self.head)
        self.assertEqual("".join(map(str, bits[60:84])), "0101" + "00011" * 3 + "10001")                       # figure 5-4: low bit first

    def test_sets(self):
        for name in pd.SETS:
            self.assertEqual(pd.read(pd.wave(self.head, self.objects, sop=name)).sop, name)

    def test_refused(self):
        for spoil, text in {
            "crc": "wrong CRC-32", "symbol": "symbol 00001", "eop": "before an end of packet|a level of", "sop": "no ordered set",
            "preamble": "preamble", "count": "objects",
        }.items():  # fmt: skip
            self.refuse(text, pd.read, self.wave(spoil=spoil))
        good = self.wave()
        self.refuse("kb/s in the preamble", pd.read, self.wave(off=0.12, beyond=True))
        self.refuse("kb/s in the preamble", pd.read, self.wave(off=-0.12, beyond=True))
        self.refuse("the bit rate moved", pd.read, self.wave(drift=0.01, beyond=True))
        self.refuse("a level of|half a one|first bit", pd.read, self.wave(shake=0.06))
        self.refuse("a level of|half a one", pd.read, moved(good, 150, 250_000))
        self.refuse("nobody drives", pd.read, good[:150] + [(good[150][0], None), *good[151:]])
        self.refuse("driven from", pd.read, moved(good, 1, -2 * US))
        self.refuse("edges|only", pd.read, good[:60])

    def test_release(self):
        end = [level for _, level in self.wave()[-3:]]
        self.assertEqual(end[-2:], [0, None])
        good = self.wave()
        self.refuse("low for only", pd.read, moved(good, len(good) - 1, round(-4.5 * US)))
        self.refuse("tEndDriveBMC", pd.read, moved(good, len(good) - 1, 30 * US))
        for id in range(8):                                # both ways to end: with the last level high and low
            trace = pd.wave(pd.header(pd.ACCEPT, 0, id))
            pd.read(trace)
            if pd.decode(trace)[1][0][1] == 1:
                self.refuse("one bit is asked", pd.read, moved(trace, len(trace) - 2, 3 * US))

    def test_answer(self):
        message = pd.read(self.wave())

        def answer(gap, id=4, kind=pd.GOOD_CRC, sop="SOP"):
            return pd.read(pd.wave(pd.header(kind, 0, id), sop=sop, lead=message.end + gap))

        for gap in (26 * US, 194 * US):
            self.assertAlmostEqual(pd.check_answer(message, answer(gap)), gap, delta=2)
        self.refuse("tInterFrameGap", pd.check_answer, message, answer(20 * US))
        self.refuse("tTransmit", pd.check_answer, message, answer(196 * US))
        self.refuse("for message 5", pd.check_answer, message, answer(50 * US, id=5))
        self.refuse("not a GoodCRC", pd.check_answer, message, answer(50 * US, kind=pd.ACCEPT))
        self.refuse("the answer with SOP'", pd.check_answer, message, answer(50 * US, sop="SOP'"))

    def ports(self, **options):
        a = pd.Port(source=1, dfp=1, off=0.09, shake=0.01, rng=random.Random(1), wait=30 * US)
        b = pd.Port(source=0, dfp=0, off=-0.09, shake=0.01, rng=random.Random(2), wait=190 * US, **options)
        a.send(pd.SOURCE_CAPABILITIES, self.objects)
        a.send(pd.ACCEPT)
        return a, b

    def test_ports(self):
        a, b = self.ports()
        b.send(pd.REQUEST, (0x1304B12C,))
        traces = meet(a, b, 40 * MS)
        # Both start at once: the first two messages may meet. What counts is that everything arrives.
        self.assertEqual([m[0] for m in a.sent], [pd.SOURCE_CAPABILITIES, pd.ACCEPT])
        self.assertEqual(len(b.heard), 2)
        self.assertGreater(len(traces[0]), 200)

    def test_port_alone(self):
        a, b = self.ports()
        traces = meet(a, b, 40 * MS)
        self.clean(a, b)
        self.assertEqual([m.objects for m in b.heard], [self.objects, ()])
        self.assertEqual([m.id for m in b.heard], [0, 1])
        self.assertEqual(len(a.answers), 2)
        self.assertEqual([pd.read(t).is_good_crc for t in pd.transmissions(traces[1])], [True, True])

    def test_port_silent(self):
        a, b = self.ports(silent=1)
        meet(a, b, 40 * MS)
        self.clean(a, b)
        self.assertEqual((len(b.heard), len(b.repeats), len(a.sent)), (2, 1, 2))
        a, b = self.ports(silent=3)
        meet(a, b, 40 * MS)
        self.assertEqual((len(a.failed), len(b.repeats), len(a.sent)), (1, 2, 1))

    def test_port_spoil(self):
        a, b = self.ports(spoil=1)
        meet(a, b, 40 * MS)
        self.assertEqual((len(b.repeats), len(a.sent)), (1, 2))
        self.assertRegex(a.errors[0], "wrong CRC-32")
        a, b = self.ports()
        a.queue[0] = (*a.queue[0][:2], "crc")
        meet(a, b, 40 * MS)
        self.assertEqual((len(a.failed), len(b.heard), len(b.errors)), (1, 1, 3))

    def test_port_sees_faults(self):
        port = pd.Port()
        message = pd.wave(pd.header(pd.ACCEPT))
        meet(Player(message[:-1] + [(message[-2][0] + 40 * US, None)]), port, 2 * MS)
        self.assertRegex(port.errors[0], "still drives")
        port = pd.Port()
        meet(Player(message + later(message, message[-1][0] - 30 * US)), port, 3 * MS)
        self.assertRegex(" ".join(port.errors), "tInterFrameGap|drives while")


# ---- MIL-STD-1553B -----------------------------------------------------------------------------

class Mil1553(Case):
    words = [mil.command(5, 0, 3, 3), mil.data(0x1234), mil.data(0xFFFF), mil.data(0)]

    def pairs(self, words):
        return [w[:2] for w in words]

    def test_good(self):
        for seed in range(60):
            rng = random.Random(seed)
            words = [mil.command(rng.randrange(32), 0, 1, 1)] + [mil.data(rng.randrange(65536)) for _ in range(seed % 33)]
            for off in (-0.001, 0, 0.001):
                got = mil.read(*mil.wave(words, off=off, shake=12_500, rng=rng))
                self.assertEqual([self.pairs(m) for m in got], [self.pairs(words)])
                got = mil.read(*mil.wave(words, off=off, shake=75_000, rng=rng), edge=mil.EDGE_RX)
                self.assertEqual([self.pairs(m) for m in got], [self.pairs(words)])
            self.assertEqual(self.pairs(mil.read(*map(grid, mil.wave(words, rest=1)))[0]), self.pairs(words))

    def test_drawing(self):
        """A status word of terminal 1, drawn by hand from figures 3-3, 3-4 and 3-5 and 4.3.3.5.1.6."""
        want = "+++---" + "-+" * 4 + "+-" + "-+" * 11 + "-+"
        self.assertEqual("".join("+" if s > 0 else "-" for s in mil.halves(mil.status(1))), want)
        want = "---+++" + "+-" + "-+" * 14 + "+-" + "+-"   # data 8001: two ones, so the parity is a one
        self.assertEqual("".join("+" if s > 0 else "-" for s in mil.halves(mil.data(0x8001))), want)
        self.assertEqual(mil.command(5, 1, 3, 32).value, 0b00101_1_00011_00000)

    def test_refused(self):
        for spoil, text in {
            (1, "parity"): "word 1 has even parity", (0, "sync"): "no valid sync", (2, "code"): "no crossing in its middle|not whole|from one crossing",
            (3, "short"): "whole words", (1, "sync"): "no valid sync|from one crossing",
        }.items():  # fmt: skip
            self.refuse(text, lambda: mil.read(*mil.wave(self.words, spoil=spoil)))
        self.refuse("0.1 % off|from one crossing", lambda: mil.read(*mil.wave(self.words, off=0.004, beyond=True)))
        self.refuse("0.1 % off|from one crossing", lambda: mil.read(*mil.wave(self.words, off=-0.004, beyond=True)))
        self.refuse("from one crossing", lambda: mil.read(*mil.wave(self.words, shake=60_000)))
        p, n = mil.wave(self.words)
        self.refuse("from one crossing|whole words", lambda: mil.read(moved(p, 6, 100_000), n))
        self.refuse("800 is the longest", lambda: mil.read(*mil.wave([self.words[0]] + [mil.data(5)] * 40)))
        self.refuse("sync|whole|crossing", lambda: mil.read(n, p[:-1]))

    def test_times(self):
        def after(t):
            last = mil.Word("data", 0, 0, 100 * US)
            return last, mil.Word("command", 0, 100 * US + t, 0)

        for t in (4 * US, 12 * US):
            self.assertEqual(mil.check_response(*after(t)), t)
        self.refuse("4 to 12", mil.check_response, *after(3.98 * US))
        self.refuse("4 to 12", mil.check_response, *after(12.02 * US))
        self.refuse("at least 4", mil.check_gap, *after(3.98 * US))

    def test_answer(self):
        ask, reply = mil.command(5, 1, 3, 2), [mil.status(5), mil.data(1), mil.data(2)]
        self.assertEqual(mil.check_answer([ask], reply)[1], [1, 2])
        self.refuse("1 data words, 2", mil.check_answer, [ask], reply[:2])
        self.refuse("answers for 5", mil.check_answer, [ask], [mil.status(6)] + reply[1:])
        self.refuse("reserved bit", mil.check_answer, [ask], [mil.Word("command", 5 << 11 | 0x20)] + reply[1:])
        self.refuse("begins with a status", mil.check_answer, [ask], reply[1:])
        self.refuse("nobody answers", mil.check_answer, [mil.command(31, 0, 3, 1), mil.data(0)], reply[:1])

    def meet(self, messages, **options):
        bus = mil.BusController(messages, gap=4 * US, off=0.001, shake=12_500, rng=random.Random(3))
        rt = mil.RemoteTerminal(5, {3: list(range(100, 132))}, off=-0.001, shake=12_500, rng=random.Random(4), **options)
        meet(bus, rt, 20 * MS)
        self.assertTrue(bus.done)
        return bus, rt

    def test_devices(self):
        ask = [mil.command(5, 1, 3, 32)]
        for wait in (4 * US, 12 * US):
            bus, rt = self.meet([ask, self.words, ask, [mil.command(6, 1, 3, 1)], [mil.command(31, 0, 3, 1), mil.data(7)],
                                 [mil.command(5, 1, 0, mil.SEND_STATUS)], [mil.command(5, 1, 0, mil.SEND_COMMAND)]], wait=wait)  # fmt: skip
            self.clean(bus, rt)
            values = [None if r is None else r[1] for r in bus.results]
            changed, last = [0x1234, 0xFFFF, 0, *range(103, 132)], mil.command(5, 1, 0, mil.SEND_STATUS).value
            self.assertEqual(values, [list(range(100, 132)), [], changed, None, None, [], [last]])
            self.assertEqual(bus.results[5][0].value, mil.status(5, broadcast=1).value)
            for t in bus.waits:
                self.assertAlmostEqual(t, wait, delta=50_000)

    def test_devices_with_faults(self):
        ask, state = [mil.command(5, 1, 3, 1)], [mil.command(5, 1, 0, mil.SEND_STATUS)]
        bus, rt = self.meet([ask, ask], silent=1)
        self.assertEqual([r is None for r in bus.results], [True, False])
        bus, rt = self.meet([ask, ask], spoil=1)
        self.assertEqual([r is None for r in bus.results], [True, False])
        self.assertRegex(bus.errors[0], "even parity")
        for spoil in ((2, "parity"), (3, "short"), (1, "sync")):               # a bad data word sets the message error
            bus, rt = self.meet([(self.words, spoil), state, ask])
            self.assertEqual((bus.results[0], bus.results[1][0].value, bus.results[2][0].value), (None, mil.status(5, error=1).value, mil.status(5).value))
        bus, rt = self.meet([(self.words, (0, "parity")), state])              # a bad command does not
        self.assertEqual((bus.results[0], bus.results[1][0].value), (None, mil.status(5).value))
        bus, rt = self.meet([ask], busy=True)
        self.assertEqual(bus.results[0], (bus.results[0][0], []))

    def test_controller_sees_faults(self):
        for wait, text in ((3 * US, "4 to 12"), (13 * US, "4 to 12")):
            bus = mil.BusController([[mil.command(5, 0, 3, 1), mil.data(1)]], start=50 * US)
            start = 50 * US + 40 * US - 2 * US + wait - 1.5 * US       # sync middle, two words, to the parity middle, half a sync
            signs = mil.signal([mil.status(5)], start)
            meet(Player([(0, None)] + [(t, {1: (1, 0), -1: (0, 1), 0: None}[s]) for t, s in signs]), bus, 2 * MS)
            self.assertRegex(bus.errors[0], text)


# ---- ARINC 429 ---------------------------------------------------------------------------------

class Arinc429(Case):
    words = [arinc.word(0o205, 0x12345, 1, 3), arinc.word(0o001, 0, 0, 0), arinc.word(0o377, 0x7FFFF, 3, 0)]

    def test_good(self):
        for seed in range(60):
            rng = random.Random(seed)
            words = [arinc.word(rng.randrange(256), rng.randrange(1 << 19), rng.randrange(4), rng.randrange(4)) for _ in range(4)]
            for rate in (100_000, 12_500, 12_000, 14_500):
                for off in (-0.01, 0, 0.01):
                    got = arinc.read(*arinc.wave(words, rate, off, arinc.most_shake(rate, off), gap=4 + seed % 3, rng=rng), rate=rate)
                    self.assertEqual([w.value for w in got], words)
                self.assertEqual([w.value for w in arinc.read(*map(grid, arinc.wave(words, rate)), rate=rate)], words)

    def test_drawing(self):
        """Label 205 is 10 000 101: its first bit on the wire is the highest one. Then the lowest bit of all other fields."""
        value = arinc.word(0o205, 0b1, 0b10, 0b01)
        want = "10000101" + "01" + "1" + "0" * 18 + "10"
        want += str(1 - want.count("1") % 2)
        self.assertEqual("".join(str(value >> k & 1) for k in range(32)), want)
        a, b = arinc.wave([value], lead=0)
        self.assertEqual(a[1:3], [(0, 1), (5 * US, 0)])
        self.assertEqual(b[1:3], [(10 * US, 1), (15 * US, 0)])
        word = arinc.read(a, b)[0]
        self.assertEqual((word.label, word.sdi, word.data, word.ssm, word.end - word.start), (0o205, 2, 1, 1, 320 * US))

    def test_refused(self):
        for spoil, text in {
            "parity": "even parity", "short": "a word of 31 bits", "long": "a word of 33 bits", "no null": "no null|a pulse of",
            "both": "both wires", "gap": "bits of null", "narrow": "a pulse of",
        }.items():  # fmt: skip
            self.refuse(text, lambda: arinc.read(*arinc.wave(self.words, spoil=(1, spoil))))
        self.refuse("kb/s is more", lambda: arinc.read(*arinc.wave(self.words[:1], off=0.015, beyond=True)))
        self.refuse("kb/s is more", lambda: arinc.read(*arinc.wave(self.words[:1], off=-0.015, beyond=True)))
        self.refuse("bits of null", lambda: arinc.read(*arinc.wave(self.words, gap=3.9, beyond=True)))
        self.refuse("a pulse of|a bit of", lambda: arinc.read(*arinc.wave(self.words, shake=400_000, beyond=True)))
        self.refuse("a pulse of", lambda: arinc.read(*arinc.wave(self.words), rate=12_500))
        a, b = arinc.wave(self.words)
        self.refuse("stays high", arinc.read, a[:-1], b)


# ---- DALI --------------------------------------------------------------------------------------

class Dali(Case):
    def test_good(self):
        for seed in range(200):
            rng = random.Random(seed)
            bits = (8, 16, 24)[seed % 3]
            value = rng.randrange(1 << bits)
            for limits, off, shake in ((dali.MULTI, 0, 8.2 * US), (dali.MULTI, 0.039, 0), (dali.MULTI, -0.038, 0), (dali.SINGLE, 0, 24 * US),
                                       (dali.SINGLE, 0.13, 0), (dali.SINGLE, -0.1, 0)):  # fmt: skip
                got = dali.read(dali.wave(value, bits, off, shake, limits=limits, rng=rng), limits)
                self.assertEqual([f[:2] for f in got], [(bits, value)])
                if not shake:
                    self.assertAlmostEqual(got[0].end - got[0].start, (2 * bits + 2) * dali.HALF / (1 + off), delta=60)

    def test_drawing(self):
        """Broadcast MAX: 1, then FF and 05. A one is low and then high (DS90003200A pages 6 and 7)."""
        want = "01" + "01" * 8 + "10" * 5 + "01" + "10" + "01"
        self.assertEqual("".join(map(str, dali.halves(dali.forward("all", dali.MAX), 16))), want)
        self.assertEqual((dali.forward(5, dali.OFF), dali.forward("g3", dali.LEVEL), dali.power(63, 100)), (0x0B00, 0x87A0, 0x7E64))

    def test_refused(self):
        good = dali.wave(0xFF05, 16)
        for spoil, text in {
            "size": "15 data bits", "code": "level . for|no edge in its middle", "start": "no edge in its middle", "collision": "level 0 for",
        }.items():  # fmt: skip
            self.refuse(text, dali.read, dali.wave(0x7F05, 16, spoil=spoil))
        self.refuse("level . for", dali.read, dali.wave(0xFF05, 16, off=0.06))
        self.refuse("level . for", dali.read, dali.wave(0xFF05, 16, off=-0.06))
        self.refuse("level . for|no stop", dali.read, dali.wave(0xFF05, 16, off=0.15, beyond=True), dali.SINGLE)
        self.refuse("level . for", dali.read, moved(good, 5, 50 * US))
        self.refuse("no stop condition", dali.read, good + later(good, good[-1][0] - 3 * MS))
        self.refuse("stays low", dali.read, good[:-1])
        self.refuse("must be idle", dali.read, [(ps, 1 - level) for ps, level in good])

    def test_times(self):
        ask = dali.Frame(16, 0xFF90, 0, 20 * MS)
        for t in (5.5, 10.5):
            dali.check_backward(ask, dali.Frame(8, 1, round((20 + t) * MS), 0))
        for t in (5.4, 10.6):
            self.refuse("5.5 to 10.5", dali.check_backward, ask, dali.Frame(8, 1, round((20 + t) * MS), 0))
        self.refuse("has 8 bits", dali.check_backward, ask, dali.Frame(16, 1, 27 * MS, 0))
        dali.check_forward(ask, dali.Frame(16, 1, round(33.5 * MS), 0))
        self.refuse("13.5 are asked", dali.check_forward, ask, dali.Frame(16, 1, 33 * MS, 0))

    def talk(self, frames, gear, gap=36 * MS):
        """Sends frames, each `gap` after the one before, and gives the frames of the gear (or the reason why not)."""
        trace, start = [(0, 1)], 20 * MS
        for frame in frames:
            trace += later(dali.wave(frame, 16, lead=0), start)
            start += round(34 * dali.HALF + gap)
        _, back = meet(Player(trace), gear, start + 100 * MS, rest=None)
        self.back = [(ps, 1 if level is None else level) for ps, level in back]
        return dali.read(self.back, dali.SINGLE)

    def test_gear(self):
        for wait, off, shake in ((5.5 * MS, 0.1, 0), (7 * MS, 0, 20 * US), (10.08 * MS, -0.1, 0)):
            gear = dali.ControlGear(5, groups=(3,), wait=wait, off=off, shake=shake)
            got = self.talk([dali.forward("all", dali.MAX), dali.forward(5, dali.LEVEL), dali.power("g3", 100), dali.forward("g3", dali.LEVEL),
                             dali.forward(6, dali.LEVEL), dali.power(5, 0), dali.forward(5, dali.LAMP_ON), dali.forward(5, dali.PRESENT)], gear)  # fmt: skip
            self.clean(gear)
            self.assertEqual([f[:2] for f in got], [(8, 254), (8, 100), (8, 255)])
            dali.check_backward(gear.heard[1], got[0])
            self.assertEqual(len(gear.heard), 8)

    def test_gear_twice(self):
        config = dali.forward(5, dali.SET_MAX)
        ask = dali.forward(5, dali.QUERY_MAX)
        gear = dali.ControlGear(5)
        got = self.talk([dali.SET_DTR0 << 8 | 200, config, ask, config, config, ask], gear)
        self.assertEqual(([f.value for f in got], len(gear.twice)), ([254, 200], 1))
        gear = dali.ControlGear(5)
        self.talk([config, config], gear, gap=110 * MS)
        self.assertEqual(gear.twice, [])

    def test_gear_with_faults(self):
        ask = dali.forward(5, dali.LEVEL)
        gear = dali.ControlGear(5, silent=1)
        self.assertEqual(len(self.talk([ask, ask], gear)), 1)
        self.refuse("level 0 for", self.talk, [ask], dali.ControlGear(5, spoil=1))
        gear = dali.ControlGear(6)
        self.talk([ask, ask], gear, gap=12 * MS)
        self.assertRegex(gear.errors[0], "13.5 are asked")
        gear = dali.ControlGear(5)
        meet(Player(dali.wave(ask, 16, spoil="code")), gear, 100 * MS)
        self.assertEqual((len(gear.errors), gear.heard), (1, []))


# ---- DMX512 ------------------------------------------------------------------------------------

class Dmx(Case):
    packets = [bytes([0, *range(1, 200)]), bytes(513), b"\x00\xff\x01"]

    def test_good(self):
        for seed in range(12):
            rng = random.Random(seed)
            packets = [bytes(rng.randrange(256) for _ in range(rng.choice((1, 2, 25, 513)))) for _ in range(4)]
            for off in (-0.0196, 0, 0.0204):
                wave = dmx.wave(packets, 88, 8, slot_gap=rng.choice((0, 3, 50)), period=1196, off=off, shake=dmx.most_shake(off), rng=rng)
                self.assertEqual([p.slots for p in dmx.read(wave, receiver=True)], packets)
                wave = dmx.wave(packets, 92, 12, off=off, shake=dmx.most_shake(off), rng=rng)
                self.assertEqual([p.slots for p in dmx.read(wave)], packets)
            self.assertEqual([p.slots for p in dmx.read(grid(dmx.wave(packets, period=1205)))], packets)

    def test_drawing(self):
        """01 hex by hand from table 5: start bit, a one, seven zeros, two stop bits."""
        trace = dmx.wave(b"\x01\x80", 100, 20, lead=50)
        self.assertEqual([ps // US for ps, _ in trace], [0, 50, 150, 170, 174, 178, 206, 214, 246])
        self.assertEqual([level for _, level in trace], [1, 0, 1, 0, 1, 0, 1, 0, 1])

    def test_refused(self):
        good = dmx.wave(self.packets)
        for spoil, text in {(0, 3, "stop"): "stop bit is low", (0, 3, "stop2"): "less than two stop|an edge", (2, 1, "stop"): "less than two stop"}.items():
            self.refuse(text, dmx.read, dmx.wave(self.packets, spoil=spoil))
        self.refuse("a break lasts 92", dmx.read, dmx.wave(self.packets, 90))
        self.refuse("mark after break", dmx.read, dmx.wave(self.packets, mab=10))
        self.refuse("an edge|stop bits", dmx.read, dmx.wave(self.packets, off=0.03, beyond=True))
        self.refuse("an edge|stop bit", dmx.read, dmx.wave(self.packets, off=-0.03, beyond=True))
        self.refuse("from break to break", dmx.read, dmx.wave([b"\0", b"\0"], period=1200))
        self.refuse("more than 512", dmx.read, dmx.wave(bytes(514), beyond=True))
        self.refuse("an edge", dmx.read, moved(good, 6, 500_000))
        self.refuse("must be at mark", dmx.read, [(ps, 1 - level) for ps, level in good])
        self.refuse("record stops", dmx.read, dmx.wave(b"\0\1"), end=800 * US)


# ---- Modbus RTU --------------------------------------------------------------------------------

class Modbus(Case):
    registers = {107 + k: v for k, v in enumerate((0x022B, 0x0000, 0x0064))} | {k: k * 257 & 0xFFFF for k in range(1000, 1200)}
    ask = modbus.question(0x11, 107, 3)

    def test_good(self):
        for seed in range(12):
            rng = random.Random(seed)
            data = bytes(rng.randrange(256) for _ in range(rng.choice((2, 6, 60, 254))))
            for parity in ("even", "odd", "none"):
                for baud in (9600, 19200, 115200):
                    pause = modbus.silences(baud)[0] / (11e12 / baud) - 0.01
                    for off, rate in ((-0.01, 0.01), (0.01, 0.01), (-0.02, 0.02), (-0.015, 0.02), (0.015, 0.02), (0.02, 0.02)):
                        shake = modbus.most_shake(baud, off) if rate > 0.01 else 0
                        got = modbus.read(modbus.wave(data, baud, parity, off, shake, rng.choice((0, pause)), rng=rng), baud, parity, rate)
                        self.assertEqual([f.data for f in got], [data])
                    self.assertEqual(modbus.read(grid(modbus.wave(data, baud, parity)), baud, parity)[0].data, data)

    def test_known_values(self):
        self.assertEqual(modbus.crc16(bytes.fromhex("0207")).to_bytes(2, "little").hex(), "4112")          # [S] 6.2.2
        self.assertEqual(modbus.question(0x11, 0x6B, 3)[1:].hex(), "03006b0003")                          # [A] 6.3, the example
        self.assertEqual(modbus.answer(self.ask, self.registers)[1:].hex(), "0306022b00000064")
        self.assertEqual(modbus.character(0x01), [0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 1])                        # [S] figure 10, even parity
        self.assertEqual(modbus.silences(115200), (750 * US, 1750 * US))

    def test_answers(self):
        ask, regs = modbus.question, self.registers
        self.assertEqual(modbus.answer(ask(1, 107, 0), regs), b"\1\x83\3")
        self.assertEqual(modbus.answer(ask(1, 1000, 126), regs), b"\1\x83\3")
        self.assertEqual(len(modbus.answer(ask(1, 1000, 125), regs)), 253)
        self.assertEqual(modbus.answer(ask(1, 109, 2), regs), b"\1\x83\2")
        self.assertEqual(modbus.answer(ask(1, 107, 1, function=6), regs), b"\1\x86\1")
        self.assertEqual(modbus.answer(ask(1, 107, 1), regs, broken=True), b"\1\x83\4")
        self.assertIsNone(modbus.answer(ask(0, 107, 1), regs))
        self.assertIsNone(modbus.answer(ask(2, 107, 1), regs, unit=1))

    def test_refused(self):
        good = modbus.wave(self.ask)
        for spoil, text in {"crc": "wrong CRC", (2, "parity"): "wrong parity", (2, "stop"): "stop bit is low", (3, "pause"): "of silence inside"}.items():
            self.refuse(text, modbus.read, modbus.wave(self.ask, spoil=spoil))
        self.refuse("an edge|stop bit", modbus.read, modbus.wave(self.ask, off=0.03, beyond=True))
        self.refuse("an edge|stop bit", modbus.read, modbus.wave(self.ask, off=-0.03, beyond=True))
        self.refuse("wrong parity|stop bit", modbus.read, modbus.wave(self.ask, parity="odd"))
        self.refuse("an edge", modbus.read, moved(good, 5, 10 * US))
        self.refuse("3 bytes", modbus.read, modbus.wave(b"\1"))
        self.refuse("stays low|must be idle", modbus.read, [(ps, 1 - level) for ps, level in good])
        one = modbus.Frame(b"", 0, 10 * MS)
        modbus.check_pause(one, modbus.Frame(b"", 10 * MS + 2006 * US, 0))
        self.refuse("between two frames", modbus.check_pause, one, modbus.Frame(b"", 12 * MS, 0))

    class Server:
        """The smallest responder: it answers `wait` ps after the end of a request."""

        def __init__(self, registers, baud, parity, wait, off):
            self.registers, self.baud, self.parity, self.wait, self.off = registers, baud, parity, wait, off
            self.trace, self.level, self.edge, self.plan, self.out = [(0, 1)], 1, 0, [], 1
            self.quiet = round(11e12 / baud + modbus.silences(baud)[1] * 0.98)

        @property
        def due(self):
            return self.plan[0][0] if self.plan else self.edge + self.quiet if len(self.trace) > 1 and self.level else None

        def step(self, ps, level):
            if level != self.level:
                self.trace.append((ps, level))
                self.level, self.edge = level, ps
            if len(self.trace) > 1 and self.level and ps >= self.edge + self.quiet:
                trace, self.trace = self.trace, [(self.edge, 1)]
                try:
                    frame = modbus.read(trace, self.baud, self.parity, 0.02)[-1]
                    reply = modbus.answer(frame.data, self.registers, unit=0x11)
                except Wrong:
                    reply = None
                if reply:
                    self.plan = later(modbus.wave(reply, self.baud, self.parity, self.off, lead=0), max(ps, round(frame.end + self.wait)))
            while self.plan and self.plan[0][0] <= ps:
                self.out = self.plan.pop(0)[1]
            return self.out

    def test_client(self):
        for baud, parity in ((9600, "even"), (19200, "odd"), (115200, "none")):
            many = modbus.question(0x11, 1000, 125)
            asks = [self.ask, (self.ask, "crc"), modbus.question(0x12, 107, 1), many, (self.ask, (3, "parity")), (self.ask, (3, "pause")),
                    modbus.question(0, 107, 1), modbus.question(0x11, 0, 1), (self.ask, (2, "stop")), self.ask]  # fmt: skip
            quiet = {1, 2, 4, 5, 6, 8}
            client = modbus.Client(asks, baud, parity, off=0.02, rng=random.Random(5))
            meet(client, self.Server(self.registers, baud, parity, 1.05 * modbus.silences(baud)[1], -0.01), 3000 * MS, rest=1)
            self.clean(client)
            self.assertTrue(client.done)
            want = [None if k in quiet else modbus.answer(a if isinstance(a, bytes) else a[0], self.registers) for k, a in enumerate(asks)]
            self.assertEqual(client.results, want)
            self.assertEqual(len(client.pauses), 4)

    def test_client_sees_faults(self):
        for wait, off, text in ((0.5, 0, "between two frames"), (1.2, 0.03, "an edge|stop bit")):
            client = modbus.Client([self.ask])
            reply = modbus.wave(b"\x11\x83\2", off=off, lead=0, beyond=True)
            start = client.t35 + 8 * 11e12 / 19200 + wait * modbus.silences(19200)[1]
            meet(client, Player([(0, 1), *later(reply, round(start))]), 200 * MS, rest=1)
            self.assertRegex(client.errors[0], text)
        client = modbus.Client([self.ask], patience=5 * MS)
        meet(client, Player([(0, 1)]), 200 * MS, rest=1)
        self.assertEqual(client.results, [None])


# ---- Random damage -----------------------------------------------------------------------------

class Damage(Case):
    """A short spike, or an edge far from its place, anywhere inside a signal: no judge may let it pass."""

    signals = {
        "usb pd": (pd.wave(UsbPd.head, UsbPd.objects), pd.read, pd.UI / 2),
        "1553 p": (mil.wave(Mil1553.words)[0], lambda t: mil.read(t, mil.wave(Mil1553.words)[1]), mil.HALF),
        "1553 n": (mil.wave(Mil1553.words)[1], lambda t: mil.read(mil.wave(Mil1553.words)[0], t), mil.HALF),
        "arinc a": (arinc.wave(Arinc429.words)[0], lambda t: arinc.read(t, arinc.wave(Arinc429.words)[1]), 5 * US),
        "arinc b": (arinc.wave(Arinc429.words)[1], lambda t: arinc.read(arinc.wave(Arinc429.words)[0], t), 5 * US),
        "dali": (dali.wave(0xA5C3, 16), dali.read, dali.HALF),
        "dmx": (dmx.wave(Dmx.packets[0])[2:], lambda t: dmx.read([(0, 1), (50 * US, 0), *t]), dmx.BIT),
        "modbus": (modbus.wave(Modbus.ask), modbus.read, 1e12 / 19200),
    }

    def test_spikes_and_moved_edges(self):
        rng = random.Random(11)
        for name, (good, judge, part) in self.signals.items():
            judge(good)
            for n in range(150):
                k = rng.randrange(2, len(good) - 4)
                room = min(good[k + 1][0] - good[k][0], good[k][0] - good[k - 1][0])
                if n % 2:                                  # an edge that comes a fifth of the shortest level too late or too early
                    bad = moved(good, k, round(rng.choice((-1, 1)) * 0.2 * part))
                else:                                      # a spike of a tenth, in the middle of a level
                    at = good[k][0] + round(room * rng.uniform(0.2, 0.7))
                    bad = good[: k + 1] + [(at, 1 - good[k][1]), (at + round(part / 10), good[k][1])] + good[k + 1 :]
                with self.subTest(f"{name} {n} edge {k}"), self.assertRaises(Wrong):
                    judge(bad)


# ---- Judges that are not ours ------------------------------------------------------------------

class Sigrok(Case):
    IMAGE = "letterpress-sigrok"

    @staticmethod
    def jobs():
        """name: (trace, samples per second, decoder stack, what to show, the lines that we expect)"""
        jobs, rng = {}, random.Random(9)
        for k, (off, spoil) in enumerate(((0, None), (0.09, None), (-0.09, None), (0, "crc"))):
            objects = tuple(rng.randrange(1 << 32) for _ in range((2, 7, 0, 1)[k]))
            head = pd.header(pd.SOURCE_CAPABILITIES if objects else pd.ACCEPT, len(objects), k, 1, 1)
            right = int.from_bytes(pd.crc(pd.payload(head, objects)), "little")
            sent = right ^ (spoil == "crc")
            want = [f"H:{head:04x}", *(f"[{i}]{o:08x}" for i, o in enumerate(objects)), f"CRC:{sent:08x}", "EOP"]
            want[-2:-2] = [f"Bad CRC {sent:08x} != {right:08x}"] if spoil else []
            trace = pd.wave(head, objects, off=off, shake=0.015, rng=rng, spoil=spoil)
            jobs[f"usb pd {k}"] = trace, 12_000_000, "usb_power_delivery", "usb_power_delivery=header:data:crc:eop:warnings", want, 2 * MS
        for k, off in enumerate((0, 0.03, -0.03)):
            f, b = dali.forward(5, dali.LEVEL), rng.randrange(256)
            trace = dali.wave(f, 16, off)
            trace += later(dali.wave(b, 8, off, lead=0), trace[-1][0] + 8 * MS)
            want = [f"Raw data: {f >> 8:02X}", f"Raw data: {f & 255:02X}", f"Reply: {b:02X}"]
            jobs[f"dali {k}"] = trace, 100_000, "dali", "dali=raw", ["Startbit: 1", *want[:2], "Startbit: 1", want[2]], 10 * MS
        for k, off in enumerate((0, 0.02, -0.019)):        # this decoder needs full packets and a mark between slots
            packets = [bytes(rng.randrange(256) for _ in range(513)) for _ in range(2)]
            want = [f"{b} / {hex(b)}" for p in packets for b in p]
            jobs[f"dmx {k}"] = dmx.wave(packets, slot_gap=8, off=off, lead=50, mbb=20), 4_000_000, "dmx512", "dmx512=data:error", want, 1 * MS
        regs = Modbus.registers
        for k, (baud, parity) in enumerate(((9600, "even"), (19200, "odd"), (115200, "none"))):
            stack = f"uart:rx=0:baudrate={baud}:parity={parity}:stop_bits={'2.0' if parity == 'none' else '1.0'}"
            ask = modbus.question(0x11, 107, 3)
            trace = modbus.wave(ask, baud, parity, 0.01)
            want = ["Slave ID: 17", "Function 3: Read Holding Registers", "Start at address 0x6B / 30108", "Read 3 units of data", "CRC correct"]
            jobs[f"modbus ask {k}"] = trace, 32 * baud, f"{stack},modbus:cschannel=RX:scchannel=TX", "modbus=cs", want, 5 * MS
            trace = modbus.wave(modbus.answer(ask, regs), baud, parity, -0.01)
            want = ["Slave ID: 17", "Function 3: Read Holding Registers", "Byte count: 6", "0x022B / 555", "0x0000 / 0", "0x0064 / 100", "CRC correct"]
            jobs[f"modbus answer {k}"] = trace, 32 * baud, f"{stack},modbus:scchannel=RX:cschannel=TX", "modbus=sc", want, 5 * MS
        return jobs

    @staticmethod
    def samples(trace, rate, tail):
        out, step = bytearray(), 1e12 / rate
        for k, (ps, level) in enumerate(trace):
            end = trace[k + 1][0] if k + 1 < len(trace) else ps + tail
            out += bytes([level or 0]) * (round(end / step) - len(out))
        return bytes(out)

    def test_decoders(self):
        try:
            found = subprocess.run(["docker", "image", "inspect", self.IMAGE], capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            found = False
        if not found:
            self.skipTest(f"NOT COMPARED WITH SIGROK: no docker image {self.IMAGE}, see tools/judge.sh")
        jobs = self.jobs()
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent, prefix=".sigrok-") as folder:
            script = []
            for k, (trace, rate, stack, show, _, tail) in enumerate(jobs.values()):
                Path(folder, f"{k}.bin").write_bytes(self.samples(trace, rate, tail))
                script.append(f"sigrok-cli -I binary:numchannels=8:samplerate={rate} -i {k}.bin -P {stack} -A {show} > {k}.txt 2>&1")
            subprocess.run(["docker", "run", "--rm", "-v", f"{folder}:/w", "-w", "/w", self.IMAGE, "sh", "-c", "\n".join(script)], check=True, timeout=300)
            texts = [Path(folder, f"{k}.txt").read_text() for k in range(len(jobs))]
        lines = 0
        for (name, job), text in zip(jobs.items(), texts):
            got = [line.split(": ", 1)[1] for line in text.splitlines() if re.match(r"[a-z0-9_]+-\d+: ", line)]
            with self.subTest(name):
                self.assertEqual(got, job[4], text[:300])
                lines += len(got)
        print(f"\nsigrok: {len(jobs)} signals, {lines} lines agree")


if __name__ == "__main__":
    unittest.main()
