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
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, First, ReadOnly, ReadWrite, Timer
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

SEED = os.environ.get("SEED", "letterpress")
WRONG = os.environ.get("WRONG") == "yes"
SHORT = "yes" in (os.environ.get("SHORT"), os.environ.get("GATES"))
CLOCK, NS, US, MS = 16_668, 1000, 1_000_000, 1_000_000_000      # ps. The first is what power_up gives the chip


def ps():
    return round(get_sim_time("ps"))


def draw(name):
    return random.Random(f"{SEED} {name}")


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
        assert not self.bad, f"{len(self.bad)} points do not hold: {self.bad[0]}"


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
        await chip.load(0, graycode.counter(self.n))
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
    if WRONG:                                               # the host note has no mistake for the counter
        return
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


@cocotb.test(skip=SHORT)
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
    await chip.load(0, dcf77.CLOCK)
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
@cocotb.parametrize(case=range(10))
async def dcf77_clock(dut, case):
    """From the wire alone: marks at the ends of the tolerance, a start in the middle, the leap second."""
    if WRONG or SHORT and case:                             # the host note has no mistake for the clock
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
    got = await dcf_listen(dut, marks, started, rng)
    if skip and got[:1] == dcf_want(minutes[:1]) and not started:
        got = got[1:]
    with point(f"3 clock, {count} minutes from {when} on, {name}"):
        dcf_compare(got, dcf_want(minutes[skip:]))
    point.end()


@cocotb.test(skip=SHORT)
@cocotb.parametrize(kind=["minute parity", "hour parity", "date parity", "missing", "missing last", "mark 59", "extra", "short", "61", "150 ms"])
async def dcf77_clock_damaged(dut, kind):
    """One minute in the middle is spoiled. It must not come as a good one, and the others may not suffer: only the
    next one may be lost too, when the silent second between them is."""
    if WRONG:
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
