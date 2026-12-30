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
