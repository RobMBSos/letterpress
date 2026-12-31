# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The bench for five drawn protocols, by the author of their models: graycode, dcf77, tdm_audio, avr_pdi and lpc. The
programs (tools/drawn/) are of the other author and are black boxes here: only their host notes were read. Every sentence
under "Works means" in a scope sheet has its number, and a check with that number prints "POINT <number> yes" or "no".
A test goes on after a no and fails at its end. tools/drawn_opus.sh runs it.

    SEED    any text. It changes all contents, phases, edges and pauses.
    WRONG   yes: the programs get the mistake that their host notes name. bench_opus_check.py knows which tests have to fail.
    SHORT   yes: little content, for the gates. GATES means SHORT too."""

import os
import random
import re
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, First, ReadOnly, ReadWrite, RisingEdge, Timer
from cocotb.utils import get_sim_time

for folder in (".", "test", "tools/drawn"):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / folder))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test as basic  # noqa: E402
from chip import DATA, MAILBOX  # noqa: E402
import tape as keep  # noqa: E402
from standards import Wrong  # noqa: E402
import dcf77  # noqa: E402
import dcf77_model as dcf  # noqa: E402
import graycode  # noqa: E402
import graycode_model as gray  # noqa: E402
import tdm_audio  # noqa: E402
import tdm_audio_model as tdm  # noqa: E402
import avr_pdi  # noqa: E402
import avr_pdi_model as pdi  # noqa: E402
import lpc  # noqa: E402
import lpc_model  # noqa: E402

SEED = os.environ.get("SEED", "letterpress")
WRONG = os.environ.get("WRONG") == "yes"
SHORT = "yes" in (os.environ.get("SHORT"), os.environ.get("GATES"))
CLOCK, NS, US, MS = 16_668, 1000, 1_000_000, 1_000_000_000      # ps. The first is what power_up gives the chip


def ps():
    return round(get_sim_time("ps"))


def draw(name):
    return random.Random(f"{SEED} {name}")


def long_test():
    """A test that SHORT leaves out. `skip` would not do it: a test that is chosen by its name runs all the same."""
    return (lambda test: None) if SHORT else cocotb.test()


class Points:
    """The checks of one test. A judge that refuses, or a comparison that fails, is a no. Any other error stops the test."""

    def __init__(self, dut):
        self.log, self.bad = dut._log, []

    @contextmanager
    def __call__(self, name):
        try:
            yield
            self.log.info(f"POINT {name} yes")
        except (AssertionError, Wrong) as why:
            text = (str(why).splitlines() or ["?"])[0][:200]
            self.log.info(f"POINT {name} no: {text}")
            self.bad.append(f"{name}: {text}")

    def refused(self, name, call, *args):
        """A damage of our own. `call` has to raise."""
        with self(name):
            try:
                call(*args)
            except (AssertionError, Wrong) as why:
                self.log.info(f"  refused with: {(str(why).splitlines() or ['?'])[0][:120]}")
                return
            raise AssertionError("the bench took a damaged signal")

    def limit(self, name, good, why):
        """A limit that the coordinator decided before the programs were written: it is told and does not stop the rest."""
        self.log.info(f"POINT {name} {'yes' if good else f'no: {why}'}")

    def end(self):
        assert not self.bad, f"{len(self.bad)} points do not hold: " + " | ".join(self.bad)


class Record:
    """What `read` gives, as [(ps, value), ...], each time all changes of one instant are done."""

    def __init__(self, signals, read):
        self.signals, self.read = signals, read
        self.trace = [(ps(), read())]
        self.over = False
        cocotb.start_soon(self.run())

    async def run(self):
        while not self.over:
            await First(*(signal.value_change for signal in self.signals))
            await ReadOnly()
            if self.over:
                return
            now = self.read()
            if now != self.trace[-1][1]:
                self.trace.append((ps(), now))

    def stop(self):
        self.over = True
        return self.trace


def shared(dut, mask):
    """P0 to P7 as (level on the wires, which of them the chip drives)."""
    return Record((dut.bus, dut.uio_oe), lambda: (int(dut.bus.value) & mask, int(dut.uio_oe.value) & mask))


async def fresh(dut):
    dut.spi.value = 0b100                       # a test that failed can leave the port of the host in the middle of a word
    chip, _ = await basic.power_up(dut)
    dut.peer_rst_n.value = 0
    dut.ext_oe.value, dut.ext_o.value, dut.pull.value = 0, 0, 0xFF
    dut.__getattr__("in").value = 0x1F
    return chip


async def answer(chip, thread, most_ms=100, every=5 * US):
    """The next word from a thread."""
    end = ps() + most_ms * MS
    while not (await chip.status())["out"] >> thread & 1:
        assert ps() < end, f"thread {thread} sent nothing for {most_ms} ms"
        await Timer(every, "ps")
    return (await chip.read(MAILBOX, thread))[0]


async def stop(dut, reel, test, judges, every=1, rate=60_000_000, begin=0):
    """Like keep.stop, but every sample gets four bytes instead of three. sigrok-cli reads a file in pieces of 4 MiB, and
    a piece that ends inside a sample moves all channels from there on. Keeps one sample of `every`, from `begin` on."""
    if reel is None:
        return
    await keep.stop(dut, reel, test, judges)
    if not judges:
        Path(f"tapes/{reel}.bin").unlink()
        Path(f"tapes/{reel}.json").unlink()
        return
    folder = Path(f"tapes/{rate // every}")
    folder.mkdir(exist_ok=True)
    old = Path(f"tapes/{reel}.bin")
    whole = old.read_bytes()[3 * begin :]
    count = (len(whole) // 3 + every - 1) // every
    wide = bytearray(4 * count)
    for k in range(3):
        wide[k::4] = whole[k :: 3 * every][:count]
    (folder / old.name).write_bytes(wide)
    Path(f"tapes/{reel}.json").rename(folder / f"{reel}.json")
    old.unlink()


# ---- graycode ----------------------------------------------------------------------------------------

def gray_judges(n, path):
    """What the decoder has to print for this path: a value when it ends, so the last one is missing."""
    counts = [0]
    for a, b in zip(path, path[1:]):
        counts.append(counts[-1] + (1 if (b - a) % (1 << n) == 1 else -1))
    stack = [["graycode", {f"d{k}": k for k in range(n)}]]
    return [{"stack": stack, "show": f"graycode={row}", "expect": [str(v) for v in values[:-1]]} for row, values in (("phase", path), ("count", counts))]


async def gray_source(dut, n, path, waits, spoil=None):
    """Lets the chip show `path`, which begins at 0, with `waits` clocks before each step. Gives what the wires did."""
    size, mask = 1 << n, (1 << n) - 1
    steps = [(1 if (b - a) % size == 1 else -1, wait) for a, b, wait in zip(path, path[1:], waits)]
    chip = await fresh(dut)
    await chip.load(0, graycode.source(n, broken=WRONG))
    await chip.write(DATA, 0, graycode.moves(n, steps))
    dut._log.info(f"{chip.top} words of program with the loader")
    await chip.run(1)
    await Timer(2, "us")
    record, reel = shared(dut, mask), await keep.start(dut)
    await chip.send(0, len(steps))
    if spoil:
        cocotb.start_soon(spoil())
    assert await answer(chip, 0, most_ms=1000) == 0
    await Timer(5, "us")
    trace = record.stop()
    assert {drives for _, (_, drives) in trace} == {mask}, "the chip does not drive all wires"
    return reel, [(t, level) for t, (level, _) in trace]


def gray_same(trace, n, path, waits):
    """The model reads the path that was asked, and every state is as long as asked, to the 16 clocks of the host note."""
    got = gray.read(trace, n)
    assert [s.position for s in got] == path, f"another path from step {next((k for k, (a, b) in enumerate(zip(got, path)) if a.position != b), min(len(got), len(path)))} on"
    for a, b, wait in zip(got[1:], got[2:], waits[1:]):
        assert abs(b.ps - a.ps - wait * CLOCK) <= 17 * CLOCK, f"a state of {(b.ps - a.ps) / US:.3f} us, {wait * CLOCK / US:.3f} were asked"


def gray_path(rng, n, steps):
    """From 0 down over the end of the code, and then the walk of the model, which begins at the last but one position."""
    return [0, (1 << n) - 1, *gray.walk(rng, n, steps - 2)]


@cocotb.test()
@cocotb.parametrize(n=[2, 3, 4, 5, 6, 7, 8])
async def graycode_source(dut, n):
    point, rng = Points(dut), draw(f"gray source {n}")
    path = gray_path(rng, n, 30 if SHORT else rng.randrange(200, 513))
    waits = [rng.randrange(118, 260) if rng.random() < 0.95 else rng.randrange(1000, 40_000) for _ in path[1:]]
    reel, trace = await gray_source(dut, n, path, waits)
    with point(f"1 source n={n}, {len(path) - 1} steps with turns and pauses"):
        gray_same(trace, n, path, waits)
    await stop(dut, reel, f"graycode {n} walk", gray_judges(n, path), every=4)
    for way in (1, -1):                                     # the fastest speed, more than a turn of the code each way
        path = [way * k % (1 << n) for k in range(20 if SHORT else 513)]
        waits = [150] * (len(path) - 1)
        reel, trace = await gray_source(dut, n, path, waits)
        with point(f"2 source n={n}, 400 000 steps a second, {'up' if way > 0 else 'down'}"):
            gray_same(trace, n, path, waits)
            steady = gray.steady([(trace[1][0] - 10 * US, trace[0][1]), *trace[1:]], n, 150 * CLOCK)
            long = [b.ps - a.ps for a, b in zip(steady[1:], steady[2:])]
            dut._log.info(f"states of {min(long) / US:.3f} to {max(long) / US:.3f} us, asked were {150 * CLOCK / US:.3f}")
        await stop(dut, reel, f"graycode {n} fast", gray_judges(n, path), every=4)
    if not SHORT:
        path = gray_path(rng, n, 14)
        rate = rng.randrange(800, 1000)
        waits = [60_000_000 // rate] * (len(path) - 1)
        reel, trace = await gray_source(dut, n, path, waits)
        with point(f"2 source n={n}, {rate} steps a second"):
            gray_same(trace, n, path, waits)
            gray.steady(trace, n, waits[0] * CLOCK)
        await stop(dut, reel, f"graycode {n} slow", gray_judges(n, path), every=60)
    point.end()


@cocotb.test()
async def graycode_damage(dut):
    """Damages from the outside while the program is right. The bench has to see each one."""
    if WRONG:
        return
    point, rng = Points(dut), draw("gray damage")
    for n in (2, 5):
        path = gray_path(rng, n, 80)
        waits = [150] * (len(path) - 1)

        async def stuck():
            await Timer(rng.randrange(20, 60), "us")
            dut.ext_oe.value = 1

        async def pulse():
            await Timer(rng.randrange(20, 60) * US + rng.randrange(CLOCK), "ps")
            while not int(dut.bus.value) & (1 << n) - 1:    # it can only pull down
                await Timer(500, "ns")
            dut.ext_oe.value = int(dut.bus.value) & (1 << n) - 1
            await Timer(100, "ns")
            dut.ext_oe.value = 0

        for name, spoil in (("a wire held low from outside", stuck), ("a pulse of 100 ns on the wires", pulse)):
            _, trace = await gray_source(dut, n, path, waits, spoil)
            dut.ext_oe.value = 0
            point.refused(f"damage n={n}, {name}", gray_same, trace, n, path, waits)
        _, trace = await gray_source(dut, n, path, waits)
        gray_same(trace, n, path, waits)
        crossed = [(t, word & ~3 | (word & 1) << 1 | word >> 1 & 1) for t, word in trace]
        point.refused(f"damage n={n}, d0 and d1 crossed", gray_same, crossed, n, path, waits)
        lost = trace[:30] + trace[31:]
        point.refused(f"damage n={n}, one step lost", gray_same, lost, n, path, waits)
        late = [(t + (1.2 * US if k == 40 else 0), word) for k, (t, word) in enumerate(trace)]
        point.refused(f"damage n={n}, one step 1.2 us late", gray_same, late, n, path, waits)
    point.end()


class Shaft:
    """The model turns the shaft: it plays positions on the wires, from any phase of the clock of the chip."""

    def __init__(self, dut, n, rng):
        self.dut, self.n, self.rng, self.mask = dut, n, rng, (1 << n) - 1

    def show(self, word):
        self.dut.ext_o.value, self.dut.ext_oe.value = word, self.mask

    async def begin(self, position):
        chip = await fresh(self.dut)
        self.show(gray.code(position))
        await chip.load(0, graycode.counter(self.n, broken=WRONG))
        await chip.write(DATA, 256, graycode.table(self.n))
        self.dut._log.info(f"{chip.top} words of program with the loader")
        await chip.run(1)
        await Timer(3 * US + self.rng.randrange(CLOCK), "ps")
        self.record = shared(self.dut, self.mask)
        return chip

    async def play(self, trace):
        """The first entry is the position that stands already. Its time counts from the step before."""
        start = ps() - trace[0][0]
        for t, word in trace[1:]:
            await Timer(max(1, start + t - ps()), "ps")
            self.show(word)

    def end(self):
        assert {drives for _, (_, drives) in self.record.stop()} == {0}, "the counter drives a wire of the encoder"


@cocotb.test()
@cocotb.parametrize(n=[2, 3, 4, 5, 6, 7, 8])
async def graycode_counter(dut, n):
    """Random paths in pieces. After each piece the shaft rests, and the host reads the count."""
    point, rng = Points(dut), draw(f"gray counter {n}")
    for fast in (False, True):
        path = gray.walk(rng, n, 40 if SHORT else rng.randrange(900, 1400))
        turn = rng.randrange(1 << n)                        # the first position is any one
        path = [(p + turn) % (1 << n) for p in path]
        shaft = Shaft(dut, n, rng)
        chip = await shaft.begin(path[0])
        whole, most, at, rests = 0, 0, 0, 0
        name = "every state 1.670 us" if fast else "states of 1.667 to 3.333 us"
        with point(f"3 counter n={n}, {len(path) - 1} steps, {name}"):
            while at < len(path) - 1:
                piece = path[at : at + rng.randrange(2, 200)]
                if len(piece) < 2:
                    break
                trace = gray.wave(piece, n, 1.67 * US) if fast else gray.wave(piece, n, shake=1 / 3, rng=rng, pause=0.02)
                gray.read(trace, n)
                await Timer(rng.randrange(CLOCK), "ps")
                await shaft.play(trace)
                for a, b in zip(piece, piece[1:]):
                    whole += 1 if (b - a) % (1 << n) == 1 else -1
                    most = max(most, abs(whole))
                at += len(piece) - 1
                rests += 1
                await Timer(2, "us")
                got = await chip.read(DATA, 0, 2)
                assert got == [whole & 0xFFFF, 0], f"after {at} steps the host gets {got}, the shaft stands at {whole}"
            assert SHORT or most > 1 << n, f"only {most} steps away from the start"
            shaft.end()
            dut._log.info(f"right at {rests} rests, up to {most} steps away from the start")
    point.end()


@long_test()
async def graycode_long(dut):
    """The count for n = 2 has 16 bits: it goes on after 65535."""
    if WRONG:
        return
    point, rng = Points(dut), draw("gray long")
    shaft = Shaft(dut, 2, rng)
    chip = await shaft.begin(0)
    with point("3 counter n=2, 66 000 steps up and 700 back"):
        step, word = 1_667_000, 0
        for k in range(1, 66_001):
            await Timer(step, "ps")
            word = gray.code(k & 3)
            dut.ext_o.value = word
        await Timer(2, "us")
        got = await chip.read(DATA, 0, 2)
        assert got == [66_000 & 0xFFFF, 0], f"{got}"
        for k in range(65_999, 65_299, -1):
            await Timer(step, "ps")
            dut.ext_o.value = gray.code(k & 3)
        await Timer(2, "us")
        got = await chip.read(DATA, 0, 2)
        assert got == [65_300, 0], f"{got}"
        shaft.end()
    point.end()


@cocotb.test()
@cocotb.parametrize(n=[2, 3, 4, 5, 6, 7, 8])
async def graycode_jump(dut, n):
    """Two wires change at once somewhere on the path, up to all pairs. More wires at once is our own damage."""
    if WRONG:
        return
    point, rng = Points(dut), draw(f"gray jump {n}")
    pairs = [(a, b) for a in range(n) for b in range(a)]
    cases = [("4 counter", 1 << a | 1 << b) for a, b in (rng.sample(pairs, min(len(pairs), 1 if SHORT else 6)))]
    if n > 2 and not SHORT:
        cases += [("damage counter", sum(1 << k for k in rng.sample(range(n), rng.randrange(3, n + 1)))) for _ in range(2)]
    for name, flips in cases:
        path = [(p + rng.randrange(1 << n)) % (1 << n) for p in [0]] * 1
        for _ in range(rng.randrange(1, 60)):
            path.append((path[-1] + rng.choice((1, 1, -1))) % (1 << n))
        shaft = Shaft(dut, n, rng)
        chip = await shaft.begin(path[0])
        with point(f"{name} n={n}, wires {flips:0{n}b} at once after {len(path) - 1} steps"):
            await shaft.play(gray.wave(path, n, shake=1 / 3, rng=rng))
            await Timer(2, "us")
            whole = sum(1 if (b - a) % (1 << n) == 1 else -1 for a, b in zip(path, path[1:])) & 0xFFFF
            got = await chip.read(DATA, 0, 2)
            assert got == [whole, 0], f"before the jump the host gets {got}, the shaft stands at {whole}"
            shaft.show(gray.code(path[-1]) ^ flips)
            await Timer(2, "us")
            got = await chip.read(DATA, 0, 2)
            assert got == [whole, 1], f"after the jump the host gets {got}"
            shaft.end()
    point.end()


# ---- dcf77 -------------------------------------------------------------------------------------------

SLOW = 625 * US                                 # the clock of the chip is 1600 Hz here, as rule 3 allows


async def slow_clock(dut, chip, ppm=0):
    """Loaded at 60 MHz, then 1600 Hz with the port of the host at 200 Hz, as the host note says."""
    basic.CLOCKS.pop().stop()
    await Timer(1, "us")
    basic.CLOCKS.append(Clock(dut.clk, 2 * round(SLOW * (1 + ppm / 1e6) / 2), "ps"))
    basic.CLOCKS[-1].start()
    chip.half = 2_500_000_000


def dcf_record(one):
    """What the host has to say for a minute of the model."""
    told = one.when + timedelta(minutes=1)
    zone = dcf.summer(told)
    bits = dcf77.encode(told + timedelta(hours=1 + zone), weather=one.free, call=one.call, summer=zone, change=one.bits[16], announce=one.bits[19])
    return bits, len(one.bits) == 60


def dcf_judges(minutes):
    stack = [["dcf77", {"data": keep.sent(8)}]]
    fields = [line for one in minutes for line in dcf.lines(one.bits)]
    bits = [f"Bit {k}: {bit}" for one in minutes for k, bit in enumerate(one.bits)]
    return [{"stack": stack, "show": "dcf77=fields:warnings", "expect": fields}, {"stack": stack, "show": "dcf77=bits", "expect": bits}]


def dcf_same(trace, minutes):
    """The model sees the end of a minute only in the mark after it, so the last one is only for the decoder."""
    got = dcf.read(trace)
    assert [(one.when, one.bits) for one in got] == [(one.when, one.bits) for one in minutes[:-1]], f"{len(got)} minutes from {got[0].when} on, asked were {len(minutes) - 1} from {minutes[0].when} on"


LEAP_DAY = date(2016, 12, 31)
SCENES = {                                      # the first minute in UTC, how many
    "the end of a year": (datetime(2027, 12, 31, 22, 57), 5),
    "the end of a February with 29 days": (datetime(2028, 2, 29, 22, 57), 5),
    "the end of an hour and a day in summer": (datetime(2027, 6, 30, 21, 57), 5),
    "A1 begins, March": (datetime(2027, 3, 27, 23, 57), 5),
    "from CET to CEST": (datetime(2027, 3, 28, 0, 57), 5),
    "A1 begins, October": (datetime(2026, 10, 24, 23, 57), 5),
    "from CEST to CET": (datetime(2026, 10, 25, 0, 57), 5),
    "A2 begins": (datetime(2016, 12, 31, 22, 57), 5),
    "the leap second": (datetime(2016, 12, 31, 23, 57), 6),
    "any": (None, 5), "any other": (None, 12),
}  # fmt: skip


async def dcf_send(dut, minutes):
    chip = await fresh(dut)
    await chip.load(0, dcf77.sender(broken=WRONG))
    data = dcf77.records([dcf_record(one) for one in minutes])
    await chip.write(DATA, 0, data)
    dut._log.info(f"{chip.top} words of program with the loader")
    await slow_clock(dut, chip)
    await chip.run(1)
    await Timer(1, "ms")
    record, reel, begin = Record((dut.uo_out,), lambda: int(dut.uo_out.value) >> 2 & 1), await keep.start(dut), ps()
    await Timer(1500, "ms")
    await chip.send(0, len(data))
    assert await answer(chip, 0, 1_100_000, 100 * MS) == 0
    await Timer(1500, "ms")
    trace = record.stop()
    first = next(t for t, level in trace if level)
    return trace, reel, round((first - begin) / SLOW - 3200)  # the tape begins two seconds before the first mark


@cocotb.test()
@cocotb.parametrize(scene=range(len(SCENES)))
async def dcf77_sender(dut, scene):
    name, (when, count) = list(SCENES.items())[scene]
    point, rng = Points(dut), draw(f"dcf77 {name}")
    if SHORT:
        when, count = LEAP_DAY and datetime(2016, 12, 31, 23, 59), 2
        if scene:
            return
    if when is None:
        when = datetime(2000, 1, 1) + timedelta(minutes=rng.randrange(99 * 365 * 1440))
    minutes = dcf.minutes_of(when, count, rng, LEAP_DAY if when.date() == LEAP_DAY else None)
    trace, reel, begin = await dcf_send(dut, minutes)
    with point(f"{1 if 'any' in name else 2} sender, {name}, {count} minutes from {when} UTC on"):
        dcf_same(trace, minutes)
        off = max(abs(t - trace[1][0] - round((t - trace[1][0]) / (100 * MS)) * 100 * MS) for t, _ in trace[1:])
        dut._log.info(f"all edges to {off / US:.3f} us on the grid of 0.1 s")
    await stop(dut, reel, f"dcf77 {name}", dcf_judges(minutes), rate=1600, begin=begin)
    point.end()


def dcf_marks(minutes, late=0, shake=0, rng=None):
    """The wave of the model as [begin, length] of every mark, so that a damage is easy."""
    trace = dcf.wave(minutes, late=late, shake=shake, rng=rng)
    return [[a, b - a] for (a, up), (b, _) in zip(trace, trace[1:]) if up]


@cocotb.test()
async def dcf77_damage(dut):
    """Damages of the wire behind the chip. The model has to refuse each."""
    if WRONG:
        return
    point, rng = Points(dut), draw("dcf77 damage")
    minutes = dcf.minutes_of(datetime(2027, 5, 6, 7, 8) + timedelta(minutes=rng.randrange(100_000)), 2 if SHORT else 4, rng)
    trace, reel, begin = await dcf_send(dut, minutes)
    dcf_same(trace, minutes)
    at = 2 * rng.randrange(25, 45) + 1                      # a rising edge
    wide = 200 * MS if trace[at + 1][0] - trace[at][0] < 150 * MS else 100 * MS
    damages = {
        "a mark lost": trace[:at] + trace[at + 2 :],
        "a mark 20 us longer": trace[: at + 1] + [(trace[at + 1][0] + 20 * US, 0)] + trace[at + 2 :],
        "a mark 20 us late": trace[:at] + [(t + 20 * US, v) for t, v in trace[at : at + 2]] + trace[at + 2 :],
        "a zero for a one or back": trace[: at + 1] + [(trace[at][0] + wide, 0)] + trace[at + 2 :],
        "a pulse of 1 ms": trace[:at] + [(trace[at][0] - 500 * MS, 1), (trace[at][0] - 499 * MS, 0)] + trace[at:],
        "the wire upside down": [(t, 1 - v) for t, v in trace],
    }
    for name, spoiled in damages.items():
        point.refused(f"damage sender, {name}", dcf_same, spoiled, minutes)
    point.end()


async def dcf_listen(dut, marks, started, rng, ppm=0):
    """Plays marks, starts the clock `started` ps after the first one, and gives the host the minutes."""
    chip = await fresh(dut)
    dut.__getattr__("in").value = 0x1E
    await chip.load(0, dcf77.clock(broken=True) if WRONG else dcf77.CLOCK)
    dut._log.info(f"{chip.top} words of program with the loader")
    await slow_clock(dut, chip, ppm)
    await Timer(rng.randrange(2000 * US), "ps")             # any phase
    zero = ps() + 3000 * MS - marks[0][0]

    async def radio():
        for begin, length in marks:
            await Timer(zero + begin - ps(), "ps")
            dut.__getattr__("in").value = 0x1F
            await Timer(length, "ps")
            dut.__getattr__("in").value = 0x1E

    play = cocotb.start_soon(radio())
    if started > 0:
        await Timer(zero + marks[0][0] + started - ps(), "ps")
    await chip.run(1)
    await play
    await Timer(50, "ms")
    count = (await chip.read(DATA, 0))[0]
    log = await chip.read(DATA, 1, count) if count else []
    return [(list(bits), bool(leap)) for bits, leap in dcf77.minutes(log)]


def dcf_want(minutes):
    return [(one.bits[:59], len(one.bits) == 60) for one in minutes]


def dcf_compare(got, want):
    got = [(bits[:59] if leap else bits, leap) for bits, leap in got]
    assert got == want, f"the host gets {len(got)} minutes, {sum(a == b for a, b in zip(got, want))} of the first ones right, {len(want)} were sent"


@cocotb.test()
@cocotb.parametrize(case=range(13))
async def dcf77_clock(dut, case):
    """From the wire alone: marks at the ends of the tolerance, a start in the middle, the leap second. The clock takes a
    long low for the start of a minute. So case 11 gives it all it can see of the low after an ordinary 0, and case 12 the
    low of a mark that is missing: neither is the start of a minute."""
    if SHORT and case not in (0, 9):
        return
    point, rng = Points(dut), draw(f"dcf77 clock {case}")
    count = 2 if SHORT else rng.randrange(3, 6)
    when, leap = datetime(2000, 1, 1) + timedelta(minutes=rng.randrange(99 * 365 * 1440)), None
    if case == 3:
        when, leap, count = datetime(2016, 12, 31, 23, 57), LEAP_DAY, 6
    if case == 8:
        count = 11
    minutes = dcf.minutes_of(when, count, rng, leap)
    late, shake = {1: (dcf.SLACK, 0), 2: (-dcf.SLACK, 0), 4: (0, dcf.SLACK // 2 - 1), 8: (0, dcf.SLACK // 2 - 1)}.get(case, (0, 0))
    if case == 11:
        late = -dcf.SLACK                                   # the shortest marks, so the longest low
    marks = dcf_marks(minutes, late, shake, rng)
    # The first minute has no mark before it, which a transmitter always has. So it may be missing.
    started, skip, name = 0, 1, f"marks {late / US:.1f} us longer, edges {shake / US:.1f} us off"
    if case in (5, 6, 7):
        second = rng.randrange(1, 55)
        begin, length = marks[second]                       # in a mark, or in the rest of a second. `run` takes 0.17 s
        started = begin - marks[0][0] + (length // 2 - 170 * MS if case == 6 else rng.randrange(300, 700) * MS)
        name = f"started in second {second}{', inside a mark' if case == 6 else ''}"
    if case == 9:                                           # it still sees 1.6 s without a mark, all of second 59
        begin, length = marks[58]
        started, name = begin + length - marks[0][0] + 50 * MS, "started just after second 58, so that it sees the whole silent second"
    if case == 10:                                          # any other start that still sees all of second 59
        begin, length = marks[58]
        started = begin + length - marks[0][0] + rng.randrange(50, 600) * MS
        name = "started later in second 58, so that it sees the whole silent second"
    if case == 11:                                          # `run` takes 0.17 s, so it wakes when the mark falls
        second = rng.choice([k for k in range(1, 57) if not minutes[0].bits[k]])
        begin, length = marks[second]
        started, name = begin + length - marks[0][0] - 165 * MS, f"started when the 0 of second {second} falls, marks {late / US:.1f} us longer"
    if case == 12:
        second = rng.randrange(3, 50)
        begin, length = marks[second - 1]
        started, name = begin + length - marks[0][0] - 100 * MS, f"started where the mark of second {second} is missing"
        del marks[second]
    got = await dcf_listen(dut, marks, started, rng)
    if skip and got[:1] == dcf_want(minutes[:1]) and not started:
        got = got[1:]
    with point(f"3 clock, {count} minutes from {when} on, {name}"):
        dcf_compare(got, dcf_want(minutes[skip:]))
    point.end()


@long_test()
@cocotb.parametrize(kind=["minute parity", "hour parity", "date parity", "missing", "missing last", "mark 59", "extra", "short", "61", "150 ms"])
async def dcf77_clock_damaged(dut, kind):
    """One minute in the middle is spoiled. It must not come as a good one, and the others may not suffer: only the
    next one may be lost too, when the silent second between them is."""
    if WRONG or SHORT and kind > 1:
        return
    point, rng = Points(dut), draw(f"dcf77 damaged {kind}")
    when = datetime(2027, 5, 6, 7, 8) + timedelta(minutes=rng.randrange(300_000))
    minutes = dcf.minutes_of(when, 5, rng)
    bad, bits = 2, list(minutes[2].bits)
    if "parity" in kind:
        bits[rng.randrange(*{"minute": (21, 29), "hour": (29, 36), "date": (36, 59)}[kind.split()[0]])] ^= 1
    if kind == "short":
        del bits[rng.randrange(1, 58)]                      # a minute of 59 seconds
    if kind == "61":
        bits.append(0)                                      # a minute of 61 seconds, but nobody announced it
    marks = dcf_marks([one if k != bad else bits for k, one in enumerate(minutes)])
    first = 59 * bad
    if kind.startswith("missing"):
        del marks[first + (58 if "last" in kind else rng.randrange(1, 58))]
    if kind == "mark 59":
        marks.insert(first + 59, [marks[first + 58][0] + dcf.SECOND, 100 * MS])
    if kind == "extra":
        at = first + rng.randrange(1, 57)
        marks.insert(at + 1, [marks[at][0] + 500 * MS, 100 * MS])
    if kind == "150 ms":
        marks[first + rng.randrange(1, 57)][1] = 150 * MS
    got = await dcf_listen(dut, marks, 0, rng)
    want = dcf_want(minutes)
    with point(f"{'damage' if kind == '150 ms' else '4'} clock, {kind}: the minute is not given as a good one"):
        assert all(one in want[:bad] + want[bad + 1 :] for one in got), "the host gets a minute that nobody sent"
    with point(f"{'damage' if kind == '150 ms' else '4'} clock, {kind}: the others are given"):
        assert [one for one in got if one not in (want[0], want[bad + 1])] == want[1:bad] + want[bad + 2 :], f"{len(got)} minutes"
        dut._log.info(f"  the next minute is {'given' if want[bad + 1] in got else 'lost'}")
    point.end()


# ---- tdm_audio ---------------------------------------------------------------------------------------

BCK, LRCK, SOUND = 1, 2, 4                      # P0, P1, P2
TOP = {(1, 1): 15.0e6, (1, 0): 10.0e6, (0, 1): 5.4e6, (0, 0): 12.5e6}     # (master, sends): the fastest BCK of the host note
OTHERS = [(4, 24, 24), (8, 24, 24), (4, 32, 24), (8, 16, 16), (4, 16, 16), (2, 32, 32), (16, 32, 32), (16, 24, 24)]


def tdm_rates(master, tx, size):
    """The slowest, the usual and the fastest BCK for a frame of so many bits, in Hz. All are inside the table of ADAU."""
    top = min(TOP[master, tx], 191_000 * size)
    usual = [rate * size for rate in (48_000, 44_100, 32_000, 16_000, 8_000) if 0.257e6 <= rate * size <= top]
    return max(4_010 * size, 0.2572e6), usual[0], top


def tdm_wires(trace):
    """The levels of the three wires, each with its own edges."""
    out = {}
    for name, bit in (("bck", BCK), ("lrck", LRCK), ("data", SOUND)):
        out[name] = tdm.squeeze([(t, int(bool(level & bit))) for t, (level, _) in trace])
    return out


class Codec:
    """The other side of the wires: a sender that follows the clock of the chip."""

    def __init__(self, dut, talker):
        self.dut, self.talker, self.over = dut, talker, False
        cocotb.start_soon(self.run())

    async def run(self):
        while not self.over:
            await ReadWrite()
            level = int(self.dut.bus.value)
            bit = self.talker.step(ps(), level & 1, level >> 1 & 1)
            self.dut.ext_o.value = bit << 2
            waits = [self.dut.bus.value_change]
            if self.talker.due is not None:
                waits.append(Timer(max(1, round(self.talker.due - ps())), "ps"))
            await First(*waits)


async def tdm_play(dut, wires, mask):
    """Plays the model's side. `wires`: traces of the wires in `mask`. The time runs from now on."""
    names = [(name, bit) for name, bit in (("bck", BCK), ("lrck", LRCK), ("data", SOUND)) if bit & mask]
    events = sorted((round(t), bit, level) for name, bit in names for t, level in wires[name][1:])
    word = sum(bit for name, bit in names if wires[name][0][1])
    dut.ext_o.value, dut.ext_oe.value = word, mask
    begin = ps() - events[0][0] + 200 * NS
    for k, (t, bit, level) in enumerate(events):
        word = word & ~bit | (bit if level else 0)
        if k + 1 == len(events) or events[k + 1][0] != t:
            await Timer(max(1, begin + t - ps()), "ps")
            dut.ext_o.value = word


async def tdm_burst(dut, rng, master, tx, form, rate, frames, high=1, lag=0, into=0, late=None):
    """One burst. Gives the wires, what a receiving chip told its host, and the number of the tape. `into`: the chip begins
    to listen when so many BCK of the first frame are over. `late`: the delay of a sender behind BCK."""
    slots, width, bits, delay = form
    size, extra, count = slots * width, width - bits, len(frames)
    sound = tdm_audio.setup(bool(master), bool(tx), slots, width, count, delayed=bool(delay), bck=rate, broken=WRONG)
    data, programs = sound
    chip = await fresh(dut)
    dut.pull.value = 0xFF
    for k, program in enumerate(programs):
        await chip.load(k, program)
    await chip.write(DATA, 0, data)
    if tx:
        await chip.write(DATA, 128, tdm_audio.pack([sample << extra for frame in frames for sample in frame], width))
    period, late = 1e12 / rate, rng.randrange(tdm.LATE) if late is None else late
    wires = None
    if not master:
        wires = tdm.wave(form, frames, period, high=high, lag=lag, rest=rng.randrange(2, 9))
        if not tx and not lag:                              # LRCK comes with the edge of BCK, the data up to 30 ns later
            wires["data"] = [wires["data"][0]] + [(t + late, level) for t, level in wires["data"][1:]]
        start = BCK
        if into:                                            # a whole frame in front, of which the chip sees only the end
            more = tdm.wave(form, [[rng.getrandbits(bits) for _ in range(slots)], *frames], period, high=high, lag=lag, rest=2)
            if not tx:
                more["data"] = [more["data"][0]] + [(t + late, level) for t, level in more["data"][1:]]
            cut = (2 + into + 0.25) * period
            wires = {name: [(cut, tdm.level(trace, cut)), *(edge for edge in trace if edge[0] > cut)] for name, trace in more.items()}
            start = wires["bck"][0][1] | wires["lrck"][0][1] << 1 | wires["data"][0][1] << 2
        dut.ext_o.value, dut.ext_oe.value = start, BCK | LRCK | (0 if tx else SOUND)
    await chip.run((1 << len(programs)) - 1)
    await Timer(50 * US + rng.randrange(CLOCK), "ps")
    mask, codec = 0 if master else BCK | LRCK | (0 if tx else SOUND), None
    if master and not tx:
        mask, codec = SOUND, Codec(dut, tdm.Talker(form, frames, late))
        dut.ext_oe.value = SOUND
    record, reel = shared(dut, 7), await keep.start(dut)
    if master:
        await chip.send(1, 1)
    else:
        await tdm_play(dut, wires, mask)
    assert await answer(chip, 0, 200) == 0
    assert not master or await answer(chip, 1, 10) == 0
    await Timer(1, "us")
    trace = record.stop()
    if codec:
        codec.over = True
    # The first bit of a sample is taken at the first rise of BCK after LRCK, or one later. Its driver has to be on by then.
    start = next(k for k, (_, (level, _)) in enumerate(trace) if level & LRCK)
    rises = [t for (_, (old, _)), (t, (new, _)) in zip(trace[start:], trace[start + 1 :]) if new & BCK and not old & BCK]
    begin = rises[delay] - tdm.SETUP
    assert {now for (_, (_, now)), (t, _) in zip(trace, trace[1:] + [(ps(), 0)]) if t > begin} == {7 & ~mask}, "the chip does not drive its wires in the frames, or drives others"
    assert not {now for _, (_, now) in trace if now & mask}, "the chip drives a wire of the other side"
    got = None
    if not tx:
        words = await chip.read(DATA, 128, count * size // 16)
        raw = tdm_audio.unpack(words, width)
        got = [[sample >> extra for sample in raw[k : k + slots]] for k in range(0, len(raw), slots)]
    return tdm_wires(trace), got, reel


def tdm_same(wires, form, frames, got=None):
    told = tdm.read(wires, form)
    if got is None:
        assert told == frames, f"the model gets {len(told)} frames, {sum(a == b for a, b in zip(told, frames))} of them right, {len(frames)} were asked"
    else:
        assert told == frames, f"on the wires are {len(told)} frames, {sum(a == b for a, b in zip(told, frames))} of them right, {len(frames)} were asked"
        assert got == frames, f"{sum(a == b for a, b in zip(got, frames))} of {len(frames)} frames came to the host"


def tdm_but_first(wires, form, frames):
    """The model takes LRCK at the rising edges of BCK, as a codec does. A master that raises LRCK before its first BCK
    hides the start of its first frame."""
    told = tdm.read(wires, form)
    assert told in (frames, frames[1:]), f"{len(told)} frames, asked were {len(frames)}"


def tdm_judges(form, frames):
    stack = [["tdm_audio", {"clock": 0, "frame": 1, "data": 2, "bps": form.width, "channels": form.slots}]]
    return [{"stack": stack, "show": "tdm_audio", "expect": tdm.printed(frames, form)}]


def tdm_frames(rng, form, count):
    return [[rng.getrandbits(form.bits) for _ in range(form.slots)] for _ in range(count)]


ROLES = {"master sends": (1, 1), "slave sends": (0, 1), "master receives": (1, 0), "slave receives": (0, 0)}


@cocotb.test()
@cocotb.parametrize(role=list(ROLES), delay=[1, 0], kind=[0, 1, 2])
async def tdm_audio_roles(dut, role, delay, kind):
    master, tx = ROLES[role]
    if WRONG and not tx or SHORT and (kind != 1 or not delay and role != "slave sends"):
        return
    point, rng = Points(dut), draw(f"tdm {role} {delay} {kind}")
    slots, width, bits = [(8, 32, 24), (16, 16, 16), rng.choice(OTHERS)][kind]
    form = tdm.Format(slots, width, bits, delay)
    size, number = slots * width, "4" if not delay else "1" if master and tx else "2" if tx else "3"
    plan = [(rate, high) for rate, high in zip(tdm_rates(master, tx, size), (1, size // 2, size - 1))]
    if SHORT:
        plan = plan[1:2]
    for rate, high in plan:
        most = 14336 // size
        frames = tdm_frames(rng, form, 2 if SHORT else 20 if rate < 5000 * size else min(most, rng.randrange(20, 57)))
        name = f"{role}, {'delayed' if delay else 'left-justified'}, {slots} slots of {width}, BCK {rate / 1e6:.3f} MHz, {rate / size / 1000:.1f} kHz"
        name += "" if master else f", LRCK high for {high}"
        wires, got, reel = await tdm_burst(dut, rng, master, tx, form, rate, frames, high)
        with point(f"{number} {name}, {len(frames)} frames"):
            tdm_same(wires, form, frames, got)
        if master:                                          # a receiver that takes LRCK with BCK, as the model, may miss the start
            with point(f"{number} {name}, all frames but the first"):
                if tx:
                    tdm_but_first(wires, form, frames)
                else:
                    assert got == frames or got[1:] == frames[:-1], "other samples came to the host"
            half = [b - a for (a, _), (b, _) in zip(wires["bck"][1:], wires["bck"][2:])]
            dut._log.info(f"  BCK high or low for {min(half) / NS:.1f} to {max(half) / NS:.1f} ns")
        await stop(dut, reel, f"tdm {role} {size}", tdm_judges(form, frames if tx else got) if delay and (tx or master) else [])
    point.end()


@long_test()
@cocotb.parametrize(role=["slave sends", "slave receives"], delay=[1, 0])
async def tdm_audio_slave(dut, role, delay):
    """The fastest BCK with many phases, LRCK and data a little after BCK, and a start in the middle of a frame."""
    master, tx = ROLES[role]
    if WRONG:
        return
    point, rng = Points(dut), draw(f"tdm slave {role} {delay}")
    number, style = ("2" if tx else "3") if delay else "4", "delayed" if delay else "left-justified"
    for k in range(12):
        form = tdm.Format(*rng.choice([(8, 32, 24), (16, 16, 16), (4, 24, 24)]), delay)
        size = form.slots * form.width
        rate = min(TOP[master, tx], 191_000 * size)
        frames = tdm_frames(rng, form, 6)
        wires, got, _ = await tdm_burst(dut, rng, master, tx, form, rate, frames, rng.randrange(1, size), late=(0, tdm.LATE - 1)[k % 2])
        with point(f"5 {role}, {style}, {form.slots} slots of {form.width}, BCK {rate / 1e6:.3f} MHz, phase {k}, data {(0, 30)[k % 2]} ns late"):
            tdm_same(wires, form, frames, got)
    form = tdm.Format(8, 32, 24, delay)
    for k in range(6):
        frames, into, high = tdm_frames(rng, form, 20), rng.randrange(1, 255), rng.choice((1, 128, 255))
        rate = 256 * 16_000
        wires, got, _ = await tdm_burst(dut, rng, master, tx, form, rate, frames, high, into=into)
        with point(f"{number} {role}, {style}, starts {into} BCK inside a frame, LRCK high for {high}"):
            tdm_same(wires, form, frames, got)
    for lag in (2, 5, 10, 20):
        frames = tdm_frames(rng, form, 20)
        wires, got, _ = await tdm_burst(dut, rng, master, tx, form, 256 * 16_000, frames, 128, lag=lag * NS)
        with point(f"{number} {role}, {style}, LRCK {lag} ns after the fall of BCK"):
            tdm_same(wires, form, frames, got)
    point.end()


@long_test()
async def tdm_audio_192(dut):
    """192 kHz itself. The clock of the chip is no multiple of it, so single frames are one tick shorter or longer."""
    if WRONG:
        return
    point, rng = Points(dut), draw("tdm 192")
    form = tdm.Format(4, 16, 16, 1)
    for rate in (96_000, 191_000, 192_000):
        frames = tdm_frames(rng, form, 40)
        wires, got, _ = await tdm_burst(dut, rng, 1, 1, form, 64 * rate, frames)
        name = f"5 master sends, 4 slots of 16, {rate / 1000:.0f} kHz, all frames but the first"
        if rate < 192_000:
            with point(name):
                tdm_but_first(wires, form, frames)
        else:                                               # the sheet lets us choose a rate, so this is only told
            why = "?"
            try:
                tdm_but_first(wires, form, frames)
            except (AssertionError, Wrong) as error:
                why = str(error)
            point.limit(name, why == "?", why)
    point.end()


@cocotb.test()
async def tdm_audio_damage(dut):
    if WRONG:
        return
    point, rng = Points(dut), draw("tdm damage")
    form = tdm.Format(16, 16, 16, 1)
    frames = tdm_frames(rng, form, 3 if SHORT else 20)
    wires, _, _ = await tdm_burst(dut, rng, 1, 1, form, 4_096_000, frames)
    tdm_but_first(wires, form, frames)
    data, bck, lrck = wires["data"], wires["bck"], wires["lrck"]
    k = rng.randrange(20, len(data) - 20)
    edge = 2 * rng.randrange(100, len(bck) // 2 - 100)
    for name, spoiled in {
        "a bit lost": {"data": data[:k] + data[k + 2 :]},
        "a data edge 115 ns late": {"data": data[:k] + [(data[k][0] + 115 * NS, data[k][1])] + data[k + 1 :]},
        "a pulse of BCK lost": {"bck": bck[:edge] + bck[edge + 2 :]},
        "LRCK one BCK late": {"lrck": [lrck[0]] + [(t + 1e12 / 4_096_000, v) for t, v in lrck[1:]]},
        "a short pulse on BCK": {"bck": bck[: edge + 1] + [(bck[edge][0] + 30 * NS, bck[edge + 1][1]), (bck[edge][0] + 45 * NS, bck[edge][1])] + bck[edge + 1 :]},
    }.items():
        point.refused(f"damage master sends, {name}", tdm_but_first, wires | spoiled, form, frames)
    point.end()


@long_test()
@cocotb.parametrize(role=list(ROLES))
async def tdm_audio_endless(dut, role):
    """More than the scope sheet asks: sound without an end, in halves that the host fills or empties, at 48 kHz with 4 x 32."""
    master, tx = ROLES[role]
    if WRONG:
        return
    point, rng = Points(dut), draw(f"tdm endless {role}")
    form = tdm.Format(4, 32, 24, 1)
    halves, rate = 5, 0.999 * TOP[master, tx] if TOP[master, tx] < 6e6 else 48_000 * 128
    frames = tdm_frames(rng, form, halves * tdm_audio.HALF * 16 // 128)
    words = tdm_audio.pack([sample << 8 for frame in frames for sample in frame], 32)
    data, programs = tdm_audio.setup(bool(master), bool(tx), 4, 32, None, delayed=True, bck=rate)
    chip = await fresh(dut)
    for k, program in enumerate(programs):
        await chip.load(k, program)
    await chip.write(DATA, 0, data)
    if tx:
        await chip.write(DATA, 128, words[: 2 * tdm_audio.HALF])
    mask = SOUND if master else BCK | LRCK | (0 if tx else SOUND)
    if master and tx:
        mask = 0
    dut.ext_o.value, dut.ext_oe.value = BCK if not master else 0, mask
    await chip.run((1 << len(programs)) - 1)
    await Timer(50 * US + rng.randrange(CLOCK), "ps")
    if master and not tx:
        Codec(dut, tdm.Talker(form, frames, 20 * NS))
    record, reel = shared(dut, 7), await keep.start(dut)
    if master:
        await chip.send(1, 1)
    else:
        wires = tdm.wave(form, frames, 1e12 / rate, high=64)
        cocotb.start_soon(tdm_play(dut, wires, mask))
    got = []
    with point(f"extra {role}, {len(frames)} frames without an end, BCK {rate / 1e6:.3f} MHz"):
        for k in range(halves - (1 if tx else 0)):
            n = await answer(chip, 1 if master and tx else 0, 5)
            assert n == k % 2, f"notice {k} is {n}"
            if tx and (k + 3) * tdm_audio.HALF <= len(words):
                await chip.write(DATA, 128 + n * tdm_audio.HALF, words[(k + 2) * tdm_audio.HALF : (k + 3) * tdm_audio.HALF])
            if not tx:
                got += await chip.read(DATA, 128 + n * tdm_audio.HALF, tdm_audio.HALF)
        trace = tdm_wires(record.stop())
        if tx:
            told = tdm.read(trace, form)
            first = int(told[:1] != frames[:1])              # a master may hide its first frame, see tdm_but_first
            assert len(told) >= len(frames) - 60 and told[: len(frames) - first] == frames[first : first + len(told)], f"{len(told)} frames, some wrong"
        else:
            tdm.read(trace, form)
            assert got == words or master and got[8:] == words[:-8], f"{sum(a == b for a, b in zip(got, words))} of {len(words)} words are right"
    await stop(dut, reel, f"tdm {role}", [])
    point.end()


@long_test()
@cocotb.parametrize(role=["slave sends", "slave receives"], delay=[1, 0])
async def tdm_audio_joins(dut, role, delay):
    """The clocks run already when the chip begins, at any moment of a frame."""
    if WRONG:
        return
    tx = ROLES[role][1]
    point, rng = Points(dut), draw(f"tdm joins {role} {delay}")
    form, rate, count = tdm.Format(8, 32, 24, delay), 4_096_000, 12
    for k in range(4):
        sound = tdm_frames(rng, form, 20)
        frames = sound[:count] if tx else sound
        data, programs = tdm_audio.setup(False, bool(tx), 8, 32, count, delayed=bool(delay), bck=rate)
        chip = await fresh(dut)
        for n, program in enumerate(programs):
            await chip.load(n, program)
        await chip.write(DATA, 0, data)
        if tx:
            await chip.write(DATA, 128, tdm_audio.pack([sample << 8 for frame in frames for sample in frame], 32))
        record = shared(dut, 7)
        play = cocotb.start_soon(tdm_play(dut, tdm.wave(form, sound, 1e12 / rate, high=rng.choice((1, 100, 255))), BCK | LRCK | (0 if tx else SOUND)))
        await Timer(rng.randrange(20 * US, 200 * US), "ps")
        await chip.run((1 << len(programs)) - 1)
        with point(f"{'4' if not delay else '2' if tx else '3'} {role}, {'delayed' if delay else 'left-justified'}, joins clocks that run, try {k}"):
            assert await answer(chip, 0, 5) == 0
            await play
            if tx:
                trace = record.stop()
                on = next(t for t, (_, now) in trace if now & SOUND)     # until the driver is on, the wire is nobody's
                wires = tdm_wires(trace)
                early = [t for t, _ in wires["data"] if t <= on]
                wires["data"] = [(wires["data"][0][0], tdm.level(wires["data"], on)), *(edge for edge in wires["data"] if edge[0] > on)]
                dut._log.info(f"  the driver comes on {(on - trace[0][0]) / US:.3f} us after the start, {len(early)} levels of the wire before it are not judged")
                told = tdm.read(wires, form)
                assert any(told[n : n + count] == frames for n in range(len(told))), "the frames are not on the wire in one piece"
            else:
                raw = tdm_audio.unpack(await chip.read(DATA, 128, count * 16), 32)
                got = [[sample >> 8 for sample in raw[n : n + 8]] for n in range(0, len(raw), 8)]
                at = next((n for n in range(len(sound)) if sound[n : n + count] == got), None)
                assert at is not None, "the host did not get frames in a row"
                dut._log.info(f"  from frame {at} on")
        record.over = True
        dut.ext_oe.value = 0
    point.end()


# ---- avr_pdi -----------------------------------------------------------------------------------------

class Partner:
    """A model on the wires: move() runs at every change of `signals`, and at the time that due() gives."""

    def __init__(self, signals, move, due):
        self.signals, self.move, self.due, self.over = signals, move, due, False
        cocotb.start_soon(self.run())

    async def run(self):
        while not self.over:
            await ReadWrite()
            self.move()
            waits, due = [signal.value_change for signal in self.signals], self.due()
            if due is not None:
                waits.append(Timer(max(1, round(due - ps())), "ps"))
            await First(*waits)


def chip_side(dut):
    """What the chip drives on P0, or None."""
    return int(dut.uio_out.value) & 1 if int(dut.uio_oe.value) & 1 else None


def keep_level(dut):
    """The bus keeper of the data wire: P0 stays as it was when nobody drives."""
    level = int(dut.bus.value) & 1
    if int(dut.pull.value) & 1 != level:
        dut.pull.value = 0xFE | level


def pdi_ops(rng, guard, combos=None, repeats=((1, 0), (2, 3), (3, 1), (4, 5)), breaks=False, plain=True):
    """A session as in the self-check, but every transfer stays inside 256 bytes. Gives the ops and what comes back."""
    ops, want = [("key",)], [None]

    def add(op, result=None):
        ops.append(op)
        want.append(result)

    base = rng.randrange(1 << 24) << 8
    add(("stcs", 2, guard))
    add(("ldcs", 2), guard)
    add(("ldcs", 0), 2)
    add(("st", "ptr", 4, base))
    for asize, dsize in combos if combos is not None else [(a, d) for a in (1, 2, 3, 4) for d in (1, 2, 3, 4)]:
        address, value = base | rng.randrange(0xFC), rng.getrandbits(8 * dsize)
        add(("sts", asize, dsize, address & (1 << 8 * asize) - 1, value))
        add(("lds", asize, dsize, address & (1 << 8 * asize) - 1), value)
    for turn, (size, count) in enumerate(repeats):
        values = [rng.getrandbits(8 * size) for _ in range(count + 1)]
        start = base | rng.randrange(256 - size * (count + 1))
        add(("st", "ptr", 4, start))
        add(("repeat", turn % 4 + 1, count))
        add(("st", "*++", size, values))
        add(("ld", "ptr", 4), start + size * (count + 1))
        add(("st", "ptr", 4, start))
        add(("repeat", (turn + 1) % 4 + 1, count))
        add(("ld", "*++", size), values if count else values[0])
        add(("st", "ptr", 4, start))
        add(("st", "*", size, values[0]))
        if count:                                           # the same address again and again
            add(("repeat", 1, count))
        add(("ld", "*", size), [values[0]] * (count + 1) if count else values[0])
        add(("ld", "ptr", size), start & (1 << 8 * size) - 1)
        if breaks:
            if not plain:
                add(("bad", rng.randrange(256), ("parity", "stop", "stop 2")[turn % 3]))
            add(("break", 12))
            if turn % 2 or not plain:
                add(("break", 12))
            add(("ldcs", 2), guard)
    if combos is None:
        add(("stcs", 1, 0x59))
        add(("ldcs", 1), 1)
        add(("stcs", 1, 0))
        add(("ldcs", 1), 0)
    return ops, want


def pdi_texts(ops, want):
    """What was asked, in the words of the decoder."""
    out, shown = [], {"*": "*(ptr)", "*++": "*(ptr++)", "ptr": "ptr"}
    for (kind, *a), result in zip(ops, want):
        many = result if isinstance(result, list) else [result]
        if kind == "key":
            out.append(f"KEY 0x{pdi.KEY:016x}")
        elif kind == "stcs":
            out.append(f"STCS {pdi.REGISTERS[a[0]]} 0x{a[1]:02x}")
        elif kind == "ldcs":
            out.append(f"LDCS {pdi.REGISTERS[a[0]]} 0x{result:02x}")
        elif kind == "sts":
            out.append(f"STS 0x{a[2]:0{2 * a[0]}x} 0x{a[3]:0{2 * a[1]}x}")
        elif kind == "lds":
            out.append(f"LDS 0x{a[2]:0{2 * a[0]}x} 0x{result:0{2 * a[1]}x}")
        elif kind == "repeat":
            out.append(f"REPEAT 0x{a[1]:0{2 * a[0]}x}")
        elif kind == "st":
            values = a[2] if isinstance(a[2], list) else [a[2]]
            out.append(f"ST {shown[a[0]]} " + " ".join(f"0x{v:0{2 * a[1]}x}" for v in values))
        elif kind == "ld":
            out.append(f"LD {shown[a[0]]} " + " ".join(f"0x{v:0{2 * a[1]}x}" for v in many))
        elif kind == "break":
            out.append("BREAK")
    return out


def pdi_script(ops):
    """The ops in the words of the host note, and where each one begins."""
    script, places, times = [], [], 1
    for kind, *a in ops:
        places.append(len(script))
        count, times = times, 1
        if kind == "key":
            script += avr_pdi.instruction("KEY", avr_pdi.KEY)
        elif kind == "break":
            script += [avr_pdi.BREAK]
        elif kind == "stcs":
            script += avr_pdi.instruction("STCS", a[1], address=a[0])
        elif kind == "ldcs":
            script += avr_pdi.instruction("LDCS", address=a[0])
        elif kind == "sts":
            script += avr_pdi.instruction("STS", a[3], size=a[1], address=a[2], length=a[0])
        elif kind == "lds":
            script += avr_pdi.instruction("LDS", size=a[1], address=a[2], length=a[0])
        elif kind == "repeat":
            script += avr_pdi.instruction("REPEAT", a[1], size=a[0])
            times = a[1] + 1
        elif kind == "st":
            values = a[2] if isinstance(a[2], list) else [a[2]]
            value = sum(v << 8 * a[1] * k for k, v in enumerate(values))
            script += avr_pdi.instruction("ST", value, size=a[1], mode=pdi.MODES[a[0]], repeat=count)
        elif kind == "ld":
            script += avr_pdi.instruction("LD", size=a[1], mode=pdi.MODES[a[0]], repeat=count)
    return script, places + [len(script)]


def pdi_answers(ops, script, places, memory):
    """The words that the chip left for its host, joined to the numbers that each op asked for. A set bit 8 stays."""
    out = []
    for (kind, *a), begin, end in zip(ops, places, places[1:]):
        got = [memory[k] for k in range(begin, end) if script[k] == avr_pdi.RX]
        if not got:
            out.append(None)
            continue
        size = {"lds": lambda: a[1], "ld": lambda: a[1], "ldcs": lambda: 1}[kind]()
        values = [sum((byte & 0x1FF) << 8 * k for k, byte in enumerate(got[n : n + size])) for n in range(0, len(got), size)]
        out.append(values if len(values) > 1 else values[0])
    return out


def pdi_judge(texts):
    first = texts.index("BREAK") if "BREAK" in texts else None      # there the decoder stops, see the scope sheet
    return [{"stack": [["avr_pdi", {"reset": 1, "data": 0}]], "show": "avr_pdi=cmd-data", "expect": texts if first is None else texts[:first] + ["..."]}]


async def pdi_tool(dut, rng, hz, script, target, force=None, pulled=False):
    """The chip is the programmer, the model the target. Gives box 0, the answers and the two wires. `pulled`: a wire that
    goes to 1 when the chip lets go of it, and keeps its level when the target does. No data sheet has such a wire."""
    image, clock, programs = avr_pdi.programmer(script, hz=hz, broken=WRONG)
    chip = await fresh(dut)
    dut.pull.value = 0xFE                                   # the wire is low until the chip drives it
    for k, program in enumerate(programs):
        await chip.load(k, program)
    await chip.write(DATA, 0, image)
    await chip.write(DATA, 960, clock)
    fights, last = [], [None]

    def move():
        mine = chip_side(dut)
        free = pulled and mine is None and last[0] == "chip"
        yours = target.step(ps(), int(dut.bus.value) >> 1 & 1, 1 if free else mine)
        if free and yours is not None:                      # the target drives against the pull-up only, and `fights` has the rest
            target.errors = [error for error in target.errors if "both sides" not in error]
        dut.ext_o.value, dut.ext_oe.value = yours or 0, int(yours is not None)
        if mine is not None and yours is not None and mine != yours:
            fights.append(ps())
        last[0] = "chip" if mine is not None else "target" if yours is not None else last[0]
        if pulled and last[0] == "chip" and mine is None:
            dut.pull.value = 0xFF
        else:
            keep_level(dut)

    await chip.run(3)
    record, reel = shared(dut, 3), await keep.start(dut)
    partner = Partner((dut.bus, dut.uio_oe, dut.uio_out), move, lambda: target.due)
    await Timer((150 if hz < 25_000 else 50) * US, "ps")
    if force:
        cocotb.start_soon(force())
    await chip.send(0, 1)
    try:
        result = await answer(chip, 0, 30 + 40_000 * len(script) / hz, 50 * US)
    except AssertionError:
        result = "empty, the chip still waits"
    memory = await chip.read(DATA, 256, len(script))
    partner.over = True
    trace = record.stop()
    clk = tdm.squeeze([(t, level >> 1) for t, (level, _) in trace])
    data = tdm.squeeze([(t, level & 1) for t, (level, _) in trace])
    return result, memory, clk, data, fights, reel


@cocotb.test()
@cocotb.parametrize(case=range(10))
async def avr_pdi_programmer(dut, case):
    """Case 7 is case 5 with the wire that no data sheet has, only told: is there more than one reason for its no? Cases 8 and 9 are
    new after the corrections: the longest wait for an answer that the standard has, and a BREAK that SHORT has too."""
    if SHORT and case not in (6, 9) or WRONG and case == 7:
        return
    point, rng = Points(dut), draw(f"pdi programmer {case}")
    hz, guard, idle, options = [
        (125_000, 7, 0, {}), (1_999_900, 6, 3, {}), (rng.randrange(30_000, 1_900_000), 4, 40, {}),
        (10_100, 7, 0, {"combos": [(4, 2)], "repeats": [(2, 1)]}),
        (500_000, 0, 200, {"combos": [(2, 1), (3, 4)], "repeats": [(4, 2)]}),
        (rng.choice((125_000, 1_000_000)), rng.randrange(8), 5, {"combos": [(1, 1), (4, 4)], "breaks": True}),
        (1_000_000, 7, 0, {"combos": [(4, 1)], "repeats": [(1, 1)]}),
        (rng.choice((125_000, 1_000_000)), rng.randrange(8), 5, {"combos": [(1, 1), (4, 4)], "breaks": True}),
        (10_050, 0, 0, {"combos": [(4, 1)], "repeats": [(1, 1)]}),
        (1_000_000, 7, 0, {"combos": [(1, 1)], "repeats": [(1, 1)], "breaks": True})][case]  # fmt: skip
    ops, want = pdi_ops(rng, guard, **options)
    script, places = pdi_script(ops)
    target = pdi.Target({}, lag=rng.randrange(1, 60) * NS, idle=idle, rng=rng)
    result, memory, clk, data, fights, reel = await pdi_tool(dut, rng, hz, script, target, pulled=case == 7)
    name = f"{'programmer' if case != 7 else 'with a pull-up after BREAK, programmer'} at {hz / 1000:.1f} kHz, guard {pdi.GUARD[guard]}, {len(ops)} instructions, {len(script)} words"
    number, texts = "told" if case == 7 else "2" if options.get("breaks") or guard == 0 else "1", pdi_texts(ops, want)
    with point(f"{number} {name}: the target obeys"):
        assert not target.errors and not target.faults, f"{(target.errors + target.faults)[0]}"
        assert target.wakes == 1, f"woken {target.wakes} times"
        assert target.breaks == texts.count("BREAK"), f"{target.breaks} BREAK"
        assert len(target.heard) == len(texts), f"the target heard {len(target.heard)} instructions of {len(texts)}"
    with point(f"{number} {name}: both wires, read by the model"):
        said = pdi.read(clk, data)
        assert said == texts, f"{next((pair for pair in zip(said, texts) if pair[0] != pair[1]), (len(said), len(texts)))}"
    with point(f"{number} {name}: the host gets the answers"):
        got = pdi_answers(ops, script, places, memory)
        assert result == 0 and got == want, f"box {result}, {next(((o, a, b) for o, a, b in zip(ops, got, want) if a != b), '')}"
    with point(f"{4 if case != 7 else number} {name}: nobody drives against the other, and the clock is above 10 kHz"):
        assert not fights, f"{len(fights)} times, first at {fights[0]}"
        rises = [t for t, up in clk[1:] if up]
        gap = max(b - a for a, b in zip(rises, rises[1:]))
        assert gap <= pdi.SLOWEST, f"no clock for {gap / US:.1f} us"
        dut._log.info(f"  a period of the clock: {min(b - a for a, b in zip(rises, rises[1:])) / US:.3f} to {gap / US:.3f} us")
    await stop(dut, reel, f"pdi {case}", pdi_judge(texts) if case != 7 else [], every=4 if hz > 300_000 else 20)
    if case != 7:
        point.end()


@long_test()
@cocotb.parametrize(fault=["parity", "stop", "stop 2"])
async def avr_pdi_programmer_faults(dut, fault):
    """One answer of the target has a fault. The host has to see it, and at the right byte."""
    if WRONG:
        return
    point, rng = Points(dut), draw(f"pdi faults {fault}")
    ops, want = pdi_ops(rng, 7, combos=[(4, 4), (2, 3)], repeats=[])
    script, _ = pdi_script(ops)
    asked = [k for k, word in enumerate(script) if word == avr_pdi.RX]
    at = rng.randrange(2, len(asked) - 1)
    result, memory, *_ = await pdi_tool(dut, rng, 250_000, script, pdi.Target({}, spoil=[None] * at + [fault], rng=rng))
    with point(f"2 programmer, wrong {fault} in answer {at}: the host sees it, and only there"):
        marked = [k for k in asked if memory[k] >> 8 & 1]
        assert marked == [asked[at]], f"marked are {marked}, wrong is {asked[at]}, box {result}"
    ops += [("break", 12), ("break", 12), ("ldcs", 2)]
    want += [None, None, 7]
    script, places = pdi_script(ops)
    for number in ("2", "told"):
        target = pdi.Target({}, spoil=[None] * at + [fault], rng=rng)
        result, memory, *_ = await pdi_tool(dut, rng, 250_000, script, target, pulled=number != "2")
        got = pdi_answers(ops, script, places, memory)
        good = result == 0 and got[-1] == 7 and target.breaks == 2 and not target.errors
        why = f"box {result}, answer {got[-1]}, {target.breaks} BREAK, {target.errors[:1]}"
        name = f"{number} {'' if number == '2' else 'with a pull-up after BREAK, '}programmer, wrong {fault} in answer {at}: two BREAK, and the target answers again"
        if number == "2":
            with point(name):
                assert good, why
        else:
            point.limit(name, good, why)
    point.end()


@cocotb.test()
async def avr_pdi_programmer_damage(dut):
    if WRONG:
        return
    point, rng = Points(dut), draw("pdi damage")
    ops, want = pdi_ops(rng, 7, combos=[(4, 1)], repeats=[])
    script, places = pdi_script(ops)
    texts = pdi_texts(ops, want)
    result, memory, clk, data, _, _ = await pdi_tool(dut, rng, 500_000, script, pdi.Target({}))

    def same(clk, data):
        said = pdi.read(clk, data)
        assert said == texts, "another text"

    same(clk, data)
    k = rng.randrange(8, len(data) - 8)
    zeros = [n for n, (t, up) in enumerate(clk) if up and [level for at, level in data if at < t][-1:] == [0]]
    edge = rng.choice(zeros[20:-20])                        # a clock with a 0 is inside a frame. One less between frames is allowed
    point.refused("damage programmer, a level of the data lost", same, clk, data[:k] + data[k + 2 :])
    point.refused("damage programmer, a clock lost", same, clk[:edge] + clk[edge + 2 :], data)
    point.refused("damage programmer, a data edge half a clock late", same, clk, data[:k] + [(data[k][0] + 1.05 * US, data[k][1])] + data[k + 1 :])

    async def pull_down():
        await Timer(rng.randrange(150, 400), "us")
        while chip_side(dut) != 1:
            await Timer(1, "us")
        dut.ext_oe.value, dut.ext_o.value = 1, 0

    class Mute(pdi.Target):                                 # it says nothing, so that only the damage is on the wire
        def step(self, *args):
            super().step(*args)
            return 0 if int(dut.ext_oe.value) & 1 else None

    result, *_ = await pdi_tool(dut, rng, 500_000, script, Mute({}), pull_down)
    with point("damage programmer, the wire held low while it sends: box 0 says so"):
        assert result == 1, f"box 0 is {result}"
    point.end()


@cocotb.test()
@cocotb.parametrize(later=[False, True])
async def avr_pdi_silent(dut, later):
    """A target that says no more, from the first answer on or from a later one. The host note gives the wait up to 17 ms."""
    if WRONG or SHORT and later:
        return
    point, rng = Points(dut), draw(f"pdi silent {later}")
    ops, want = pdi_ops(rng, 7, combos=[(4, 1)], repeats=[])
    script, places = pdi_script(ops)
    right = [one for one in want if one is not None]
    last = rng.randrange(1, len(right)) if later else 0

    class Quiet(pdi.Target):
        def step(self, *args):
            out = super().step(*args)
            return out if sum(one[0].startswith("LD") for one in self.heard) <= last else None

    result, memory, *_ = await pdi_tool(dut, rng, 500_000, script, Quiet({}))
    with point(f"silent programmer, no answer after {last}: box 0 says so, and the answers before it are right"):
        assert result == 2, f"box 0 is {result}"
        got = [one for one in pdi_answers(ops, script, places, memory) if one is not None][:last]
        assert got == right[:last], f"{got}"
    point.end()


class Small(dict):
    """256 bytes that come again and again, as the host note of the target says."""

    def get(self, key, other=None):
        return super().get(key & 255, other)

    def __setitem__(self, key, value):
        super().__setitem__(key & 255, value)


@cocotb.test()
@cocotb.parametrize(case=range(9))
async def avr_pdi_target(dut, case):
    if SHORT and case != 8:
        return
    point, rng = Points(dut), draw(f"pdi target {case}")
    faults = {"breaks": True, "plain": False, "repeats": [(1, 0), (2, 2), (4, 1)]}
    khz, guard, idle, pauses, options = [
        (125, 7, 0, 0, {}), (375, 6, 0, 0, {}), (375, 7, 3, 0, {"repeats": [(1, 60), (2, 40), (4, 20)]}),
        (10.05, 7, 0, 0, {"combos": [(4, 2)], "repeats": [(2, 1)]}), (rng.randrange(20, 370), 0, 0, 0, {"combos": [(2, 1)], "repeats": [(4, 2)]}),
        (rng.randrange(100, 370), rng.randrange(1, 6), 2, 30, {}), (125, 7, 1, 0, {"combos": [(4, 4)], **faults}),
        (375, 7, 0, 0, {"combos": [(4, 4)], **faults}), (250, 7, 0, 0, {"combos": [(4, 1)], "repeats": [(1, 1)]})][case]  # fmt: skip
    ops, want = pdi_ops(rng, guard, **options)
    memory = [rng.randrange(256) for _ in range(256)]
    period = 1e9 / khz
    tool = pdi.Programmer(ops, period, start=0, idle=idle, rng=rng, lag=rng.uniform(0.02, 0.2) * period)
    after = Small()                                         # what the memory has to be at the end, from our own target
    for k, byte in enumerate(memory):
        after[k] = byte
    pdi.wave([op for op in ops if op[0] not in ("bad", "break")], US, target=pdi.Target(after))
    image, source = avr_pdi.target(memory, hz=int(khz * 1000), broken=WRONG)
    chip = await fresh(dut)
    dut.ext_oe.value, dut.ext_o.value = 3, 1                # clock low, data high
    await chip.load(0, source)
    await chip.write(DATA, 0, image)
    await chip.run(1)
    await Timer(50 * US + rng.randrange(CLOCK), "ps")
    state = {"late": ps(), "stops": pauses, "fights": [], "last": 0, "edges": 0}

    def move():
        now, mine = ps(), chip_side(dut)
        clk, yours = tool.step(now - state["late"], mine)
        dut.ext_o.value, dut.ext_oe.value = clk << 1 | (yours or 0), 2 | (yours is not None)
        if mine is not None and yours is not None and mine != yours:
            state["fights"].append(now)
        state["edges"] += clk != state["last"]
        if clk != state["last"] and state["stops"] and state["edges"] > 3 and rng.random() < 0.02:
            state["stops"] -= 1                             # the clock stands still, high or low, but never twice in one period
            state["late"] += 50 * US
            state["edges"] = 0
        state["last"] = clk
        keep_level(dut)

    record, reel = shared(dut, 3), await keep.start(dut)
    partner = Partner((dut.uio_oe, dut.uio_out), move, lambda: None if tool.due is None else tool.due + state["late"])
    while tool.due is not None:
        await Timer(100, "us")
        assert ps() - state["late"] < 10_000 * MS, "the programmer does not come to its end"
    partner.over = True
    trace = record.stop()
    name = f"target at {khz} kHz, guard {pdi.GUARD[guard]}, {len(ops)} instructions" + (f", {pauses - state['stops']} pauses of 50 us" if pauses else "")
    name += ", with faults and BREAK" if "breaks" in options else ""
    with point(f"3 {name}: every answer is right and in its time"):
        assert not tool.errors, tool.errors[0]
        assert tool.results == want, f"{next((o, a, b) for o, a, b in zip(ops, tool.results, want) if a != b)}"
    with point(f"3 {name}: the memory is right"):
        got = await chip.read(DATA, 512, 256)
        assert [after.get(k) for k in range(256)] == got, f"{sum(after.get(k) != b for k, b in enumerate(got))} bytes are wrong"
    with point(f"4 {name}: nobody drives against the other"):
        assert not state["fights"], f"{len(state['fights'])} times"
    texts = pdi_texts(ops, want)
    if not any(op[0] == "bad" for op in ops):
        clk = tdm.squeeze([(t, level >> 1) for t, (level, _) in trace])
        data = tdm.squeeze([(t, level & 1) for t, (level, _) in trace])
        with point(f"3 {name}: both wires, read by the model"):
            said = pdi.read(clk[1:] if not clk[0][1] else clk, data)
            assert said == texts, f"{next((pair for pair in zip(said, texts) if pair[0] != pair[1]), (len(said), len(texts)))}"
        await stop(dut, reel, f"pdi target {case}", pdi_judge(texts), every=20)
    else:
        await stop(dut, reel, "", [])
    point.end()


# ---- lpc ---------------------------------------------------------------------------------------------

LPC_TOP = {"host": 1.5e6, "peripheral": 1.2e6}              # the fastest LCLK of the host note. The standard has 33 MHz
LATE_TEXT = r"(LAD|LFRAME#) (changes|let go) ([\d.]+) ns after LCLK rose, 2 to (11|28) are allowed"


class Quits(lpc_model.Host):
    """A host that gives up after so many clocks of wait. It may do that at any time, [LPC] 4.2.1.13."""

    after = None

    def edge(self, ps, lad):
        if self.state == "sync" and self.after is not None and len(self.waits) == self.after:
            self.after = None
            self.stop(ps, "slow")
            return
        super().edge(ps, lad)


async def lpc_cycle(dut, rng, role, cycle, hertz, direct=True, answer_of=None, after=None, falling=False, running=False,
                    times=None, flight=0, high=0.5, phase=None):  # fmt: skip
    """One cycle between the chip and the model. `falling`: not the standard, but what the host note asks for the decoder: the
    model moves LAD and LFRAME# when LCLK falls, but lets LFRAME# go up in the middle of the high half.
    `running`: LCLK does not stop for the host. times: the delays of the model, on and off. flight: how long its outputs need
    to the chip. high: the part of a period that LCLK is high. phase: LCLK begins so long after an edge of the chip's clock.
    Gives everything that the points need."""
    kind, _, _, write = lpc_model.KINDS[cycle.kind]
    host, short = role == "host", {"io": "io", "memory": "mem", "firmware": "fw"}[cycle.kind.split()[0]]
    silent, waits = answer_of == "silent", len(cycle.waits)
    data, programs = lpc.setup(host, short, bool(write), address=cycle.address, payload=bytes(cycle.data), select=cycle.idsel, waits=0 if host else waits,
                               long=not host and cycle.waits[:1] == "6", error=not host and cycle.sync == 10, silent=not host and silent,
                               broken=WRONG, direct=direct)  # fmt: skip
    if host and not write:                                  # the chip cannot know what it will read
        data = lpc.setup(True, short, False, address=cycle.address, payload=bytes(len(cycle.data)), select=cycle.idsel, broken=WRONG, direct=direct)[0]
    chip = await fresh(dut)
    dut.__getattr__("in").value = 0b11110                   # LCLK low, LFRAME# and LRESET# high
    for k, program in enumerate(programs):
        await chip.load(k, program)
    await chip.write(DATA, 0, data)
    valid, off = rng.randrange(2, 12) * NS, rng.randrange(2, 29) * NS
    if times:
        valid, off = times
    if host:
        space = cycle.kind.split()[0]
        memory = {(space, cycle.address + k): byte for k, byte in enumerate(cycle.data)} if not write else {}
        model = lpc_model.Peripheral(memory, [None if silent else (cycle.waits, cycle.sync)], valid, off, cycle.idsel)
    else:
        model = Quits([cycle._replace(data=bytes(len(cycle.data))) if not write else cycle], valid, off)
        model.after = after
    half, now = 1e12 / hertz / 2, {"up": 0, "next": None, "out": None, "both": [], "frame": 1, "frames": [], "lads": [], "said": None}

    def move():
        t = ps()
        fell = False
        while now["next"] is not None and now["next"] <= t:
            now["up"], now["next"] = 1 - now["up"], now["next"] + 2 * half * (high if not now["up"] else 1 - high)
            fell = not now["up"]
        enable = int(dut.uio_oe.value) & 15
        mine = None if not enable else int(dut.uio_out.value) & enable | int(dut.bus.value) & ~enable & 15
        lframe = int(dut.uo_out.value) >> 3 & 1
        if host:
            yours = model.step(t, now["up"], lframe, mine)
        else:
            level, yours = model.step(t, now["up"], mine)
            if level != (now["frames"][-1][1] if now["frames"] else now["frame"]):
                now["frames"].append((t + (round(half / 2 if level else half) if falling else flight), level))
            while now["frames"] and now["frames"][0][0] <= t:
                now["frame"] = now["frames"].pop(0)[1]
            lframe = now["frame"]
        if flight:
            if yours != now["said"]:
                now["lads"].append((t + flight, yours))
                now["said"] = yours
            while now["lads"] and now["lads"][0][0] <= t:
                now["out"] = now["lads"].pop(0)[1]
        elif not falling or fell:
            now["out"] = yours
        yours = now["out"]
        dut.ext_o.value, dut.ext_oe.value = yours or 0, 15 * (yours is not None)
        dut.__getattr__("in").value = 0b11100 | (0 if host else lframe << 1) | now["up"] | (2 if host else 0)
        if enable and yours is not None:
            now["both"].append(t)

    def due():
        coming = [t for t in (now["next"], model.due, *(line[0][0] for line in (now["frames"], now["lads"]) if line)) if t is not None]
        return min(coming) if coming else None

    await chip.run(15)
    await Timer(50 * US + rng.randrange(CLOCK), "ps")
    record = Record((dut.bus, dut.uio_oe, dut.uo_out, dut.__getattr__("in")),
                    lambda: (int(dut.bus.value) & 15, int(dut.uio_oe.value) & 15, int(dut.uo_out.value) >> 3 & 1, int(dut.__getattr__("in").value) & 3))  # fmt: skip
    reel = await keep.start(dut)
    if host and not running:
        await chip.send(0, 1)
        await Timer(1 * US + rng.randrange(CLOCK), "ps")
    if phase is not None:
        await RisingEdge(dut.clk)
    now["next"] = ps() + half + (phase or 0)
    partner = Partner((dut.uio_oe, dut.uio_out, dut.uo_out), move, due)
    if host and running:
        await Timer(round(10 * half) + rng.randrange(CLOCK), "ps")
        await chip.send(0, 1)
    result = await answer(chip, 0, 1 + 1000 * len(cycle.data) / hertz * 40)
    await Timer(round(12 * half), "ps")
    now["next"] = None
    partner.over = True
    trace = record.stop()
    size = 2 * len(cycle.data)
    log = await chip.read(DATA, 512, 2 + (0 if write else size) if host else len(lpc_model.head(cycle)[0]))
    wires = {
        "lclk": tdm.squeeze([(t, w[3] & 1) for t, w in trace]), "lad": tdm.squeeze([(t, w[0]) for t, w in trace]),
        "lframe": tdm.squeeze([(t, w[2] if host else w[3] >> 1) for t, w in trace]),
    }  # fmt: skip
    return {"result": result, "log": log, "model": model, "both": now["both"], "wires": wires, "reel": reel, "period": 2 * half}


def lpc_split(errors):
    """The errors of the model: those that only say how late an output is, as numbers, and all others. "In the time of the
    other side" is what the model says at 28 ns when the chip has not let go. lpc_judge looks if two drive at once."""
    late, off, rest = [], [], []
    for error in errors:
        found = re.search(LATE_TEXT, error)
        if found:
            (off if found[2] == "let go" else late).append(float(found[3]))
        elif "in the time of the other side" not in error:
            rest.append(error)
    return late, off, rest


def lpc_judge(run, role, cycle, ending=None):
    """Fields, order, set-up and hold, and that no two drive. The time of the outputs is not in here."""
    model, write = run["model"], lpc_model.KINDS[cycle.kind][3]
    _, _, rest = lpc_split(model.errors)
    assert not rest, rest[0]
    assert not run["both"], f"two drive LAD at once, first at {run['both'][0]}"
    if role == "host":
        want = 15 if ending else cycle.sync
        assert run["result"] == want, f"box 0 is {run['result']}, not {want}"
        assert model.heard == [cycle._replace(sync=None, data=b"" if not write else cycle.data, waits="") if ending else cycle], f"the model heard {model.heard}"
        assert model.aborts == bool(ending), f"{model.aborts} aborts"
        if not ending and not write:
            assert run["log"] == [cycle.sync, *lpc_model.nibbles(cycle.data), 15], "the host of the chip gets other data"
    else:
        assert run["result"] == (15 if ending else 0), f"box 0 is {run['result']}"
        assert model.results == [ending or cycle], f"the model got {model.results}"
        assert run["log"] == lpc_model.head(cycle)[0], "the chip took other nibbles than the model sent"
    lpc_model.read({name: trace for name, trace in run["wires"].items()}, run["period"] - 2, strict=False) if not ending else None


def lpc_some(rng, kind, waits="", sync=0, size=None):
    size = (size or rng.choice((1, 2, 4))) if kind.startswith("firmware") else 1
    address = rng.randrange(1 << 4 * lpc_model.KINDS[kind][2]) // size * size
    return lpc_model.Cycle(kind, address, rng.randbytes(size), waits, sync, rng.randrange(16) if kind.startswith("firmware") else 0)


@cocotb.test()
@cocotb.parametrize(role=["host", "peripheral"], peer=["rise", "fall"], kind=list(lpc_model.KINDS))
async def lpc_cycles(dut, role, peer, kind):
    """peer=rise is a device of the standard: its outputs change 2 to 11 ns after LCLK rose. peer=fall waits for the other
    edge, which the host note offers too. That one is only told."""
    if SHORT and kind != "memory read":
        return
    falling = peer == "fall"
    point, rng = Points(dut), draw(f"lpc {role} {kind}")
    number, late, off = ("" if not falling else "told_fall_") + ("2" if kind.startswith("firmware") else "1"), [], []
    top, fast = LPC_TOP[role], []
    plan = [("", 0), ("5", 0), ("5" * 8, 0), ("6", 0), ("6" * rng.randrange(2, 64), 0), ("", 10), ("5" * rng.randrange(2, 8), 10)]
    if kind == "firmware write":
        plan = [("", 0)] * 4                                # the host note: no wait for it, and always ready
    elif kind == "firmware read" and role == "peripheral":
        plan = [(waits, sync) for waits, sync in plan if not sync]      # the host note: never an error
    if SHORT:
        plan = plan[1:2]
    sizes = [None] * len(plan)
    if kind == "firmware read" and not SHORT:
        plan, sizes = plan + [("", 0)] * 5, sizes + [1, 2, 4, 16, 128]
    for (waits, sync), size in zip(plan, sizes):
        for hertz in (top,) if SHORT or size == 128 else (top, rng.uniform(100_000, top)):
            cycle = lpc_some(rng, kind, waits, sync, size)
            run = await lpc_cycle(dut, rng, role, cycle, hertz, falling=falling)
            told = f"{len(waits)} clocks of 0{int(waits[0]):03b}" if waits else "no waits"
            with point(f"{number} {role}, {kind}, {len(cycle.data)} bytes, {told}, SYNC {sync:04b}, {hertz / 1e6:.3f} MHz"):
                lpc_judge(run, role, cycle)
            a, b, _ = lpc_split(run["model"].errors)
            late, off = late + a, off + b
    if not kind.startswith("firmware") or role == "host":
        for k in range(1 if SHORT else 3):
            cycle = lpc_some(rng, kind)
            run = await lpc_cycle(dut, rng, role, cycle, top if k < 2 else rng.uniform(100_000, top), answer_of="silent", falling=falling)
            with point(f"{number} {role}, {kind}, no SYNC, abort"):
                lpc_judge(run, role, cycle, "silent")
            a, b, _ = lpc_split(run["model"].errors)
            late, off = late + a, off + b
    if role == "peripheral" and not SHORT and not kind.startswith("firmware"):
        for k in range(4):
            cycle = lpc_some(rng, kind, "6" * 40)
            run = await lpc_cycle(dut, rng, role, cycle, top if k < 3 else rng.uniform(100_000, top), after=rng.randrange(1, 30), falling=falling)
            with point(f"{number} {role}, {kind}, abort in the wait"):
                lpc_judge(run, role, cycle, "slow")
            a, b, _ = lpc_split(run["model"].errors)
            late, off = late + a, off + b
    point.limit(f"time {role}, {peer}, {kind}, outputs change 2 to 11 ns after LCLK rose", not late, f"{min(late or [0]):.1f} to {max(late or [0]):.1f} ns")
    point.limit(f"time {role}, {peer}, {kind}, LAD let go at most 28 ns after LCLK rose", not off, f"{min(off or [0]):.1f} to {max(off or [0]):.1f} ns")
    if not falling or WRONG:
        point.end()


@long_test()
@cocotb.parametrize(role=["host", "peripheral"], kind=["memory read", "io read"])
async def lpc_decoder(dut, role, kind):
    """What the decoder can read: reads without a wait, LAD moves when LCLK falls."""
    if WRONG:
        return
    point, rng = Points(dut), draw(f"lpc decoder {role} {kind}")
    for hertz in (LPC_TOP[role], 1e6, 200_000):
        cycle = lpc_some(rng, kind)
        run = await lpc_cycle(dut, rng, role, cycle, hertz, direct=False, falling=True)
        with point(f"1 {role}, {kind}, LAD after the falling edge, {hertz / 1e6:.3f} MHz"):
            lpc_judge(run, role, cycle)
        digits = lpc_model.KINDS[kind][2]
        want = [f"Cycle type: {'Memory read' if digits == 8 else 'I/O read'}", f"Address: 0x{cycle.address:0{digits}x}", "SYNC, cycle 0: 0000", f"DATA: 0x{cycle.data[0]:02x}"]
        wires = {"lframe": keep.sent(9) if role == "host" else keep.heard(9), "lclk": keep.heard(8), **{f"lad{k}": k for k in range(4)}}
        await stop(dut, run["reel"], f"lpc {role} {kind}", [{"stack": [["lpc", wires]], "show": "lpc=cycle-type:addr:sync:data", "expect": want}])
    point.end()


@cocotb.test()
async def lpc_running(dut):
    """A board does not stop LCLK for its host."""
    if WRONG:
        return
    point, rng = Points(dut), draw("lpc running")
    for hertz in (LPC_TOP["host"],) if SHORT else (LPC_TOP["host"], 1e6, 300_000, 100_000):
        for kind in ["memory read"] if SHORT else [*lpc_model.KINDS, "memory read", "io write"]:
            cycle = lpc_some(rng, kind, "" if kind == "firmware write" else "5" * rng.randrange(0, 4))
            run = await lpc_cycle(dut, rng, "host", cycle, hertz, running=True)
            with point(f"{2 if 'firm' in kind else 1} host, {kind}, LCLK of {hertz / 1e6:.1f} MHz runs all the time"):
                lpc_judge(run, "host", cycle)
    point.end()


# The earliest and the latest a sender may be. TVAL1 is 2 to 11 ns after LCLK rose, [SST] table 18, and it does not grow with
# the period, TCYC has only a least value. So a sender that is ready only 7 ns before the next rise is allowed at 33 MHz at
# most. There 30 - 7 = 23 ns is the latest that a receiver can get a level, so the wire may take 12 ns after the 11.
LPC_SENDERS = {
    "2 ns": ((2 * NS, 2 * NS), 0), "2 ns, off after 28": ((2 * NS, 28 * NS), 0), "11 ns": ((11 * NS, 28 * NS), 0),
    "11 ns and 12 of wire": ((11 * NS, 28 * NS), 12 * NS),
}  # fmt: skip


@cocotb.test()
@cocotb.parametrize(role=["host", "peripheral"], sender=list(LPC_SENDERS))
async def lpc_senders(dut, role, sender):
    """The ends of the times of the other side, each with LCLK at eight places between two edges of the chip's clock."""
    if WRONG or SHORT and sender not in ("2 ns", "11 ns"):
        return
    point, rng = Points(dut), draw(f"lpc senders {role} {sender}")
    times, flight = LPC_SENDERS[sender]
    fastest = 40 if role == "host" else 50                  # clocks of the chip in one of LCLK, so that the place stays
    for clocks in (fastest,) if SHORT else (fastest, 61, 300):
        for place in (rng.randrange(8),) if SHORT else range(8):
            kind = "memory read" if SHORT else rng.choice(list(lpc_model.KINDS))
            cycle = lpc_some(rng, kind, "" if kind == "firmware write" else "5" * rng.randrange(0, 4))
            phase = place * CLOCK // 8 + rng.randrange(CLOCK // 8)
            run = await lpc_cycle(dut, rng, role, cycle, 1e12 / (clocks * CLOCK), times=times, flight=flight, phase=phase, running=rng.random() < 0.5)
            with point(f"{2 if 'firm' in kind else 1} {role}, {kind}, sender {sender}, {1e6 / (clocks * CLOCK):.3f} MHz, {phase / NS:.1f} ns after a clock"):
                lpc_judge(run, role, cycle)
    point.end()


@long_test()
@cocotb.parametrize(role=["host", "peripheral"])
async def lpc_beyond(dut, role):
    """Only told. A sender that is ready 7 ns before the next rise, which the standard does not allow at this clock, and an
    LCLK with unequal halves, which the standard allows and the host note does not."""
    if WRONG:
        return
    point, rng = Points(dut), draw(f"lpc beyond {role}")
    for hertz in (LPC_TOP[role], 500_000):
        late = round(1e12 / hertz) - 7 * NS - 11 * NS
        for name, more in {"a sender that is ready 7 ns before the rise": {"times": (11 * NS, 11 * NS), "flight": late},
                           "LCLK is high for 40 %": {"high": 0.4}, "LCLK is high for 60 %": {"high": 0.6}}.items():  # fmt: skip
            cycle, good, why = lpc_some(rng, "memory read", "5"), False, "?"
            try:
                run = await lpc_cycle(dut, rng, role, cycle, hertz, **more)
                lpc_judge(run, role, cycle)
                good = True
            except (AssertionError, Wrong) as error:
                why = str(error).splitlines()[0][:120]
            point.limit(f"told {role}, {hertz / 1e6:.1f} MHz, {name}", good, why)


@cocotb.test()
async def lpc_damage(dut):
    if WRONG:
        return
    point, rng = Points(dut), draw("lpc damage")
    cycle = lpc_some(rng, "memory read", "55")
    run = await lpc_cycle(dut, rng, "host", cycle, 1e6)
    lpc_judge(run, "host", cycle)
    wires, period = run["wires"], run["period"]

    def same(wires):
        assert lpc_model.read(wires, period - 2, strict=False) == [cycle], "another cycle"

    same(wires)
    lad, lframe, lclk = wires["lad"], wires["lframe"], wires["lclk"]
    k = rng.randrange(3, len(lad) - 3)
    rises = [t for t, up in lclk[1:] if up]
    edge = min(t for t in rises if t > lad[k][0])
    low = next(n for n, (_, v) in enumerate(lframe) if not v)
    first = rises.index(min(t for t in rises if t > lframe[low][0]))
    turn = rises[first + 10] - 100 * NS                     # START, type, 8 of address: this is the turn-around
    for name, spoiled in {
        "a nibble changed": {"lad": lad[:k] + [(lad[k][0], lad[k][1] ^ 1 << rng.randrange(4))] + lad[k + 1 :]},
        "a nibble 6 ns before LCLK rises": {"lad": lad[:k] + [(edge - 6 * NS, lad[k][1])] + lad[k + 1 :]},
        "LFRAME# never low": {"lframe": lframe[:1]},
        "0 in the turn-around": {"lad": sorted([p for p in lad if not turn - period < p[0] < turn + 150 * NS] + [(turn, 0), (turn + 150 * NS, 5)])},
        "a clock lost": {"lclk": [p for p in lclk if not edge - 2 <= p[0] < edge + period / 2 + 2]},
    }.items():
        point.refused(f"damage host, {name}", same, wires | spoiled)
    point.end()
