# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Quick tests of five drawn programs (tools/drawn/) by their own author: stepper_motor, em4100, aud, sda2506 and
flexray. They are not the judges of the round. Every number of a standard is written out here, not taken from the
programs. Through the pins. test/drawn_round/own_opus.sh runs them.

    SEED    any text. It changes all contents.
    WRONG   yes: every program gets its mistake on purpose, and every test has to fail. aud_rest and
            flexray_symbols do not show the mistake."""

import bisect
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import First, ReadOnly, Timer
from cocotb.utils import get_sim_time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "tools/drawn"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from chip import DATA  # noqa: E402
from test import power_up  # noqa: E402
import tape as keep  # noqa: E402
import aud  # noqa: E402
import em4100  # noqa: E402
import flexray  # noqa: E402
import sda2506  # noqa: E402
import stepper_motor  # noqa: E402

SEED = os.environ.get("SEED", "letterpress")
WRONG = os.environ.get("WRONG") == "yes"
CLOCK = 16_668                                  # ps, what power_up gives the chip


def ps():
    return round(get_sim_time("ps"))


def draw(name):
    return random.Random(f"{SEED} {name}")


class Edges:
    """What one wire does, as [(ps, level), ...]. The first entry is its level at the start. `read` gives the level."""

    def __init__(self, signals, read):
        self.signals, self.read = signals, read
        self.trace = [(ps(), read())]
        self.task = cocotb.start_soon(self.record())

    async def record(self):
        while True:
            await First(*(signal.value_change for signal in self.signals))
            await ReadOnly()
            if self.read() != self.trace[-1][1]:
                self.trace.append((ps(), self.read()))

    def times(self, level):
        return [t for t, now in self.trace[1:] if now == level]


def wire(dut, pin):
    """A pin as the far end sees it: P0 to P7 with their pulls, P8 to P13 as outputs."""
    signal, bit = (dut.bus, pin) if pin < 8 else (dut.uo_out, pin - 6)
    return Edges((signal,), lambda: int(signal.value) >> bit & 1)


async def fresh(dut, parts, pull=0xFE):
    """A chip with the programs of parts(). They are loaded and do not run yet."""
    dut.spi.value = 0b100                       # a test that failed can leave the port of the host in the middle of a word
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    dut.ext_oe.value, dut.pull.value = 0, pull
    dut.__getattr__("in").value = 0x1F
    for thread, source, names, data in parts:
        for address, words in data.items():
            await chip.write(DATA, address, words)
        await chip.load(thread, source, names)
    dut._log.info(f"{chip.top} words of program with the loader")
    return chip


async def answer(chip, thread, most_ms=100):
    """The next word from a thread."""
    end = ps() + most_ms * 1_000_000_000
    while not (await chip.status())["out"] >> thread & 1:
        assert ps() < end, f"thread {thread}: nothing after {most_ms} ms"
        await Timer(5, "us")
    return (await chip.read(2, thread))[0]


async def stop(dut, reel, test, judges, every=1):
    """Like keep.stop, but every sample gets four bytes instead of three. sigrok-cli reads a file in pieces of 4 MiB, and
    a piece that ends inside a sample moves all channels from there on. `every` keeps one sample of so many."""
    if reel is None:
        return
    await keep.stop(dut, reel, test, judges)
    folder = Path(f"tapes/{60_000_000 // every}")
    folder.mkdir(exist_ok=True)
    old = Path(f"tapes/{reel}.bin")
    whole = old.read_bytes()
    count = (len(whole) // 3 + every - 1) // every
    wide = bytearray(4 * count)
    for k in range(3):
        wide[k::4] = whole[k :: 3 * every][:count]
    (folder / old.name).write_bytes(wide)
    Path(f"tapes/{reel}.json").rename(folder / f"{reel}.json")
    old.unlink()


# ---- STEP and DIR -------------------------------------------------------------------------------------

def check_steps(step, direction, moves, position=0):
    """The limits of the DRV8825 (7.6, p. 7), and every interval of the list to one clock."""
    rises, falls = step.times(1), step.times(0)
    assert len(rises) == len(falls) == sum(abs(n) for n, *_ in moves), f"{len(rises)} steps"
    assert all(f - r >= 1_900_000 for r, f in zip(rises, falls)), "STEP is high for less than 1.9 us"
    assert all(r - f >= 1_900_000 for r, f in zip(rises[1:], falls)), "STEP is low for less than 1.9 us"
    turns = [t for t, _ in direction.trace[1:]]
    for t in turns:
        near = min(rises, key=lambda r: abs(r - t))
        assert abs(near - t) >= 650_000, f"DIR changes {abs(near - t) / 1e6:.3f} us from a step"
    level, want, seen, due, first = direction.trace[0][1], [], [], 0, None
    for steps, interval, change in moves:
        for _ in range(max(1, abs(steps))):
            due += interval
            if steps:
                want.append((due, steps > 0))
                interval = interval + change if interval + change >= 15 else interval
    for r in rises:
        level = [at for t, at in direction.trace if t <= r][-1]
        seen.append((r, level == 1))
    assert [way for _, way in seen] == [way for _, way in want], "a step goes the wrong way"
    first = seen[0][0] - want[0][0] * 16 * CLOCK
    assert all(t == first + units * 16 * CLOCK for (t, _), (units, _) in zip(seen, want)), "a step is not in time"
    return position + sum(1 if way else -1 for _, way in seen), rises, [way for _, way in seen]


def stepper_tape(step, direction, clocks, ways):
    """What the decoder prints for each interval: the speed, and the position after its first step."""
    expect, position = [], 0
    for gap, way in zip(clocks, ways):
        position += 1 if way else -1
        expect += [f"{60e6 / gap:0.0f} steps/s", f"{position} steps"]
    return {"stack": [["stepper_motor", {"step": keep.sent(step), "dir": keep.sent(direction)}]], "show": "stepper_motor", "expect": expect}


@cocotb.test()
async def stepper_moves(dut):
    """Two motors at the same time, each with its own list: both ways, ramps, pauses, and the fastest steps."""
    rng = draw("stepper")
    pins = {0: (0, 1), 2: (10, 9)}
    chip = await fresh(dut, [p for t, (s, d) in pins.items() for p in stepper_motor.parts(s, d, thread=t, wrong=WRONG)], pull=0)
    await chip.run(0b0101)
    await Timer(30, "us")
    reel = await keep.start(dut)
    total, seen = {0: 0, 2: 0}, {t: [] for t in pins}
    for turn in range(3):
        lists = {}
        for thread, (step, direction) in pins.items():
            moves = [(rng.choice((-1, 1)) * rng.randrange(1, 40), rng.randrange(15, 150), 0) for _ in range(6)]
            moves += [(25, 15, 0), (-25, 15, 0), (0, rng.randrange(15, 3000), 0), (-30, 200, -7), (30, 16, 5), (1, 15, 0), (-1, 15, 0)]
            if turn == 0:
                moves.append((-3, 2 * 32768 + 77, 0) if thread else (2, 40000, 0))
            rng.shuffle(moves)
            lists[thread] = moves
            at = 256 + 256 * (thread // 2)
            await chip.write(DATA, at, [w for m in moves for w in stepper_motor.move(*m)])
        traces = {t: (wire(dut, s), wire(dut, d)) for t, (s, d) in pins.items()}
        for thread in pins:
            await chip.send(thread, stepper_motor.start(256 + 256 * (thread // 2), len(lists[thread])))
        for thread, moves in lists.items():
            assert await answer(chip, thread) == 0
            position = await answer(chip, thread)
            total[thread], rises, ways = check_steps(*traces[thread], moves, total[thread])
            assert position == total[thread] & 0xFFFF == (await chip.read(DATA, 64 * thread + 59))[0]
            seen[thread] += zip(rises, ways)
            dut._log.info(f"motor {thread}: {len(rises)} steps, position {total[thread]}")
    judges = []
    for thread, (step, direction) in pins.items():
        rises, ways = zip(*seen[thread])
        judges.append(stepper_tape(step, direction, [round((b - a) / CLOCK) for a, b in zip(rises, rises[1:])], ways))
    await stop(dut, reel, "stepper_moves", judges)
    # a move that is too fast is refused, and the moves before it are done
    await chip.write(DATA, 256, [*stepper_motor.move(3, 20), 5 | 1 << 15, 14, 0, 0])
    before = wire(dut, 0)
    await chip.send(0, stepper_motor.start(256, 2))
    assert await answer(chip, 0) == 1 and await answer(chip, 0) == total[0] + 3 & 0xFFFF
    assert len(before.times(1)) == 3


# ---- EM4100 --------------------------------------------------------------------------------------------

def frame_of(customer, data):
    """The 64 bits of the data sheet (fig. 6), first bit first."""
    rows = [(customer << 32 | data) >> 36 - 4 * k & 15 for k in range(10)]
    bits = [1] * 9
    for row in rows:
        nibble = [row >> k & 1 for k in (3, 2, 1, 0)]
        bits += nibble + [sum(nibble) % 2]
    return bits + [sum(row >> k & 1 for row in rows) % 2 for k in (3, 2, 1, 0)] + [0]


async def field(dut, pin, hertz, over, rises):
    """The field clock, half a period high, on an input P8 to P12."""
    half, level = round(5e11 / hertz), 0
    while not over:
        dut.__getattr__("in").value = 0x1F & ~(1 << pin - 8) | level << pin - 8
        if level:
            rises.append(ps())
        level ^= 1
        await Timer(half, "ps")


@cocotb.test()
@cocotb.parametrize(case=[0, 1, 2, 3])
async def em4100_tag(dut, case):
    """Random tags with both speeds of a bit and fields at both ends of the range, and a tag that changes."""
    rng = draw(f"em4100 {case}")
    hertz, cycles = ((125e3, 64), (100e3, 32), (150e3, 64), (rng.uniform(100e3, 150e3), 32))[case]
    chip = await fresh(dut, em4100.parts(field=9, out=8, cycles=cycles, wrong=WRONG))
    over, rises = [], []
    clock = cocotb.start_soon(field(dut, 9, hertz, over, rises))
    tags = [(rng.randrange(256), rng.getrandbits(32)) for _ in range(2)]
    await chip.write(DATA, 300, [w for tag in tags for w in em4100.identifier(*tag)])
    await chip.run(1)
    await Timer(100, "us")
    out = wire(dut, 8)
    assert out.trace[0][1] == 1, "the switch is on before there is an identifier"
    reel = await keep.start(dut)
    await chip.send(0, 300)
    period = 1e12 / hertz
    await Timer(round(period * cycles * 64 * 1.4), "ps")
    await chip.send(0, 303)
    await Timer(round(period * cycles * 64 * 1.9), "ps")
    await stop(dut, reel, "em4100_tag", [{
        "stack": [["em4100", {"data": keep.sent(8), "polarity": "active-high", "datarate": cycles, "coilfreq": round(hertz)}]],
        "show": "em4100=tag:rowparity-err:colparity-err",
        "expect": [f"Tag: {c << 32 | d:010X}" for c, d in (tags[0], tags[0], tags[1])]}], every=60)  # fmt: skip
    over.append(1)
    await clock
    # every half of every bit is a level of cycles / 2 cycles of the field
    edges = out.trace[1:]
    want = [half for bit in [0] + [b for tag in (tags[0], tags[0], tags[1]) for b in frame_of(*tag)] for half in (bit, 1 - bit)]
    begin = edges[1][0] - period * cycles / 2     # the first half of the first bit may be one cycle short
    assert 0 <= edges[0][0] - begin <= period + 1, "the stream does not begin with a zero"
    levels, at, now = [], 0, 1
    for k in range(len(want)):
        middle = begin + (k + 0.5) * period * cycles / 2
        while at < len(edges) and edges[at][0] <= middle:
            now, at = edges[at][1], at + 1
        levels.append(now)
    assert levels == want, f"bit {next(k for k, (a, b) in enumerate(zip(levels, want)) if a != b) // 2} is wrong"
    for t, _ in edges[1:]:
        off = (t - begin) / (period * cycles / 2)
        assert abs(off - round(off)) * cycles / 2 < 0.02, "an edge is not at a half of a bit"
    late = [t - rises[bisect.bisect(rises, t) - 1] for t, _ in edges[1:]]
    assert max(late) < 100_000, "the output is late"
    dut._log.info(f"the output moves {min(late) / 1e3:.0f} to {max(late) / 1e3:.0f} ns after the field")
    dut._log.info(f"field {hertz / 1e3:.1f} kHz, {cycles} cycles: {len(levels) // 2} bits")


# ---- AUD ------------------------------------------------------------------------------------------------

class Trace:
    """All outputs P8 to P13 at every change: [(ps, levels of P8 up), ...]."""

    def __init__(self, dut):
        self.dut, self.log = dut, [(ps(), int(dut.uo_out.value) >> 2)]
        self.task = cocotb.start_soon(self.record())

    async def record(self):
        while True:
            await self.dut.uo_out.value_change
            await ReadOnly()
            now = int(self.dut.uo_out.value) >> 2
            if now != self.log[-1][1]:
                self.log.append((ps(), now))


def probe(log):
    """What a probe takes at every rise of AUDCK (P8): (/AUDSYNC, nibble), with the limits of the manual (section 27)."""
    seen, rise, fall, before = [], None, None, log[0][1]
    for t, now in log[1:]:
        if before & 62 != now & 62 and rise is not None:
            assert not (now & 1 and not before & 1), "a wire moves together with the rise of AUDCK"
            assert 0 <= t - rise <= 40_000, f"a wire moves {(t - rise) / 1e3:.1f} ns after the rise of AUDCK"
        if now & 1 and not before & 1:
            if rise is not None and fall is not None:
                period = t - rise
                assert 50_000 <= period <= 100_100, f"a clock of {period / 1e3:.1f} ns"
                assert 0.4 <= (fall - rise) / period <= 0.6, "AUDCK is not 40 to 60 percent high"
            seen.append((before >> 1 & 1, before >> 2 & 15))
            rise, fall = t, None
        elif before & 1 and not now & 1:
            fall = t
        before = now
    return seen


def destinations(seen, base):
    """The branches of a trace, [(address, nibbles)], and how many were interrupted. Every code has to be a legal one."""
    done, cut, width, got = [], 0, 0, []
    for sync, nibble in seen:
        if not sync:
            assert width and len(got) < width, "a nibble that no command asked for"
            got.append(nibble)
            continue
        if width and len(got) == width:
            value = base
            for k, part in enumerate(got):
                value = value & ~(15 << 4 * k) | part << 4 * k
            shortest = next(n for n in (1, 2, 4, 8) if value >> 4 * n == base >> 4 * n)
            assert width == shortest, f"{base:08X} to {value:08X} with {width} nibbles"
            base = value
            done.append((value, width))
        elif width:
            assert nibble != 3, "the trace rests in the middle of an address"
            cut += 1
        assert nibble in (3, 8, 9, 10, 11), f"the code {nibble}"
        width, got = {3: 0, 8: 1, 9: 2, 10: 4, 11: 8}[nibble], []
    return done, cut


def program_flow(rng, count, base):
    """Random branches near and far: what the host asks for, and the destinations that have to arrive."""
    asked, want = [], []
    for k in range(count):
        bits = rng.choice((4, 8, 16, 32))
        address = base & ~((1 << bits) - 1) | rng.getrandbits(bits)
        pause, cut = rng.choice((0, 0, 1, 7, 60)), rng.choice((0, 0, 0, 1, 2, 3, 7))
        width = next(n for n in (1, 2, 4, 8) if address >> 4 * n == base >> 4 * n)
        asked.append((address, pause, cut))
        if not 0 < cut < width or k == count - 1:
            want.append((address, width))
            base = address
    return asked, want, base


@cocotb.test()
@cocotb.parametrize(mhz=[10, 15])
async def aud_trace(dut, mhz):
    """Lists of random branches. The base goes on from one list to the next."""
    rng, base = draw(f"aud {mhz}"), 0
    chip = await fresh(dut, aud.parts(clock=8, sync=9, data=(10, 11, 12, 13), mhz=mhz, wrong=WRONG))
    await chip.run(15)
    await Timer(60, "us")
    trace, reel, wanted, cuts, start = Trace(dut), await keep.start(dut), [], 0, 0
    for turn in range(6):
        asked, want, after = program_flow(rng, 30, base)
        await chip.write(DATA, 600, [w for a in asked for w in aud.branch(*a)])
        await chip.send(3, aud.start(600, len(asked)))
        assert await answer(chip, 3) == 0
        got, cut = destinations(probe(trace.log[start:]), base)
        assert got == want, f"turn {turn}: {len(got)} destinations, {len(want)} were asked for"
        start, base, wanted, cuts = len(trace.log) - 1, after, wanted + want, cuts + cut
    await Timer(10, "us")
    widths = {n: sum(w == n for _, w in wanted) for n in (1, 2, 4, 8)}
    assert min(widths.values()) and cuts, "the contents do not cover every width"
    dut._log.info(f"aud at {mhz} MHz: {len(wanted)} destinations, {widths} by nibbles, {cuts} interrupted")
    wires = {"audck": 10, "naudsync": 11, "audata0": 12, "audata1": 13, "audata2": 14, "audata3": 15}
    await stop(dut, reel, f"aud_trace {mhz}", [{"stack": [["aud", wires]], "show": "aud", "expect": [f"0x{a:08X}" for a, _ in wanted]}])
    # a list that does not fit into the streams is refused, and the base stays
    await chip.write(DATA, 600, [w for _ in range(9) for w in aud.branch(rng.getrandbits(32), 127)])
    await chip.send(3, aud.start(600, 9))
    assert await answer(chip, 3) == 1
    await chip.write(DATA, 600, aud.branch(base ^ 5))
    await chip.send(3, aud.start(600, 1))
    assert await answer(chip, 3) == 0
    await Timer(5, "us")
    assert destinations(probe(trace.log[start:]), base)[0] == [(base ^ 5, 1)]


@cocotb.test()
async def aud_rest(dut):
    """The players count blocks with 16 bits. A trace that rests for longer than one round of the count stays at rest."""
    chip = await fresh(dut, aud.parts(clock=8, sync=9, data=(10, 11, 12, 13), mhz=15))
    await chip.run(15)
    await chip.write(DATA, 600, aud.branch(0x12345678))
    await chip.send(3, aud.start(600, 1))
    await Timer(100, "us")                      # the status waits, so the program has two places to rest in
    sync = wire(dut, 9)
    await Timer(75, "ms")
    assert await answer(chip, 3) == 0
    await Timer(75, "ms")
    assert len(sync.trace) == 1, "something came out"


# ---- SDA 2506 ----------------------------------------------------------------------------------------------

class Memory:
    """The EEPROM, from pp. 16 to 24 of the data sheet: clock on P8, /CE on P9, D on P2. It checks every time in us."""

    def __init__(self, dut, content):
        self.dut, self.cells, self.log = dut, list(content), []
        self.register, self.count = 0, 0
        self.clock, self.enable, self.d = 0, 1, 1
        self.moved = {"clock": 0, "enable": 0, "d": 0}
        self.fell, self.rose, self.reading, self.burning, self.out = 0, 0, None, None, None
        self.task = cocotb.start_soon(self.run())

    def drive(self, level):
        self.freed = ps() / 1e6
        self.out = level                        # D is an open drain on both sides
        self.dut.ext_oe.value = 0b100 if level == 0 else 0

    async def run(self):
        self.drive(1)
        while True:
            waits = [self.dut.uo_out.value_change, self.dut.bus.value_change]
            await First(*waits)
            await ReadOnly()
            out, d = int(self.dut.uo_out.value), int(self.dut.bus.value) >> 2 & 1
            clock, enable, now = out >> 2 & 1, out >> 3 & 1, ps() / 1e6
            ours = int(self.dut.uio_oe.value) >> 2 & 1
            if d != self.d:
                self.d, self.moved["d"] = d, now
                own = self.out == 1 and now - self.freed > 0.001 or ours   # else the memory moved it
                assert not clock, "D moves while the clock is high"
                assert self.reading is not None or now - self.fell >= 2.5, "D moves less than 2.5 us after the clock fell"
                assert not own or now - self.moved["enable"] >= 2.5, "D moves less than 2.5 us after /CE"
                assert self.burning is None, "D moves during an erase or a write"
            assert not (ours and self.reading is not None and not enable), "both sides have D"
            if enable != self.enable:
                self.enable, self.moved["enable"] = enable, now
                assert not clock and now - self.fell >= 5, "/CE moves near a clock"
                if enable and self.burning is not None:
                    level, begin = self.burning
                    assert 10_000 <= now - begin <= 20_000, f"an erase or a write of {now - begin:.0f} us"
                    where, value = self.register >> 8 & 127, self.register & 255
                    self.cells[where] = 0xFF if level else self.cells[where] & value
                    self.log.append(("erase", where) if level else ("write", where, value))
                self.burning = self.reading = None
                if not enable:
                    self.selected = d
                    if not self.register >> 15:
                        self.reading = 0
                elif self.out == 0:
                    await Timer(1, "us")
                    self.drive(1)
            if clock != self.clock:
                self.clock = clock
                if clock:
                    assert now - self.fell >= 5, "the clock is low for less than 5 us"
                    assert now - self.moved["enable"] >= 5, "a clock less than 5 us after /CE"
                    assert now - self.moved["d"] >= 2.5, "D is not there 2.5 us before the clock"
                    self.rose = now
                    if enable:
                        self.register = self.register >> 1 | d << 15
                else:
                    assert 2.5 <= now - self.rose <= 60, "the clock is high for a wrong time"
                    self.fell = now
                    if not enable and self.reading is None:
                        assert d == self.selected and self.burning is None, "a wrong start pulse"
                        self.burning = (d, now)
                    elif not enable:
                        assert self.reading < 8, "more than eight clocks"
                        bit = self.cells[self.register >> 8 & 127] >> self.reading & 1
                        self.reading += 1
                        await Timer(2_500, "ns")
                        self.drive(bit)
                        if self.reading == 8:
                            self.log.append(("read", self.register >> 8 & 127))


def eeprom_tape(rate, steps):
    """What the decoder prints: (operation, address, byte)."""
    expect = []
    for what, address, byte in steps:
        head = [f"addr: {address:02X}", f"CB: 0{int(what != 'read')}"]
        if what == "read":
            expect += head + [f"read: {address:02X}", "read", f"{byte:02X}"]
        elif what == "erase":
            expect += head + [f"Erase: {address:02X}"]
        else:
            expect += head + [f"data: {byte:02X}", f"Write to {address:02X}: {byte:02X}"]
    wires = {"clk": keep.sent(8), "ce": keep.sent(9), "d": 2}
    return {"stack": [["sda2506", wires]], "show": "sda2506=cmd:data:warnings", "expect": expect}


@cocotb.test()
@cocotb.parametrize(case=[0, 1])
async def sda2506_memory(dut, case):
    """Reads what was there, programs in both ways, erases and writes alone, and reads everything back that was touched."""
    rng = draw(f"sda2506 {case}")
    chip = await fresh(dut, sda2506.parts(clock=8, data=2, enable=9, wrong=WRONG))
    await chip.run(1)
    await Timer(60, "us")
    assert int(dut.uo_out.value) >> 2 & 3 == 0b10, "at rest the clock is low and /CE is high"
    content = [rng.randrange(256) for _ in range(128)]
    memory, steps = Memory(dut, content), []
    reel = await keep.start(dut)

    async def read(address):
        await chip.send(0, sda2506.request(sda2506.READ, address))
        got = await answer(chip, 0)
        assert got == content[address], f"address {address:02X}: {got:04X}, the memory has {content[address]:02X}"
        steps.append(("read", address, got))

    places = rng.sample(range(128), 4) + [0, 127]
    for address in places:
        await read(address)
    kinds = [(sda2506.PROGRAM, 1, 1), (sda2506.PROGRAM_TWICE, 1, 1)] if case else [(sda2506.ERASE, 1, 0), (sda2506.WRITE, 0, 1), (sda2506.PROGRAM, 1, 1)]
    for (kind, erase, write), address in zip(kinds, places):
        byte = rng.randrange(256)
        await chip.send(0, sda2506.request(kind, address))
        await chip.send(0, byte)
        assert await answer(chip, 0) == sda2506.DONE
        if erase:
            content[address] = 0xFF
            steps.append(("erase", address, None))
        if write:
            content[address] &= byte
            steps.append(("write", address, byte))
        await read(address)
        await read((address + 1) % 128)
    await chip.send(0, sda2506.request(5, 0))
    assert await answer(chip, 0) == sda2506.REFUSED
    await Timer(20, "us")
    if memory.task.done():
        memory.task.result()
    assert memory.cells == content, "the memory has something else than the host thinks"
    assert [step[0] for step in steps] == [entry[0] for entry in memory.log]
    dut._log.info(f"sda2506: {len(steps)} operations")
    await stop(dut, reel, f"sda2506 {case}", [eeprom_tape(800_000, steps)], every=75)


# ---- FlexRay -------------------------------------------------------------------------------------------------

def remainder(bits, poly, size, seed):
    """4.5.1 of the specification: the register after these bits."""
    register = seed
    for bit in bits:
        top = register >> size - 1
        register = register << 1 & (1 << size) - 1
        if top ^ bit:
            register ^= poly
    return register


SEED_OF = {"A": 0xFEDCBA, "B": 0xABCDEF}
TSS = {10e6: (6, 15), 5e6: (4, 8), 2.5e6: (3, 5)}


def line(value, size):
    return [value >> k & 1 for k in range(size - 1, -1, -1)]


class Frame:
    """One frame as the standard draws it (4.2, 4.3). `flags` are reserved, preamble, non-null, sync and startup."""

    def __init__(self, channel, flags, ident, cycle, payload, trail=0):
        self.channel, self.flags, self.ident, self.cycle, self.payload, self.trail = channel, flags, ident, cycle, bytes(payload), trail
        head = line(flags, 5) + line(ident, 11) + line(len(payload) // 2, 7)
        self.header_sum = remainder(head[3:], 0x385, 11, 0x01A)
        self.content = head + line(self.header_sum, 11) + line(cycle, 6) + [bit for byte in self.payload for bit in line(byte, 8)]
        self.sum = remainder(self.content, 0x5D6DCB, 24, SEED_OF[channel])

    def bits(self, start):
        """Everything on the wire: start sequences, bytes, the frame end, and the trailing sequence of a dynamic frame."""
        whole, out = self.content + line(self.sum, 24), [0] * start + [1]
        for k in range(0, len(whole), 8):
            out += [1, 0] + whole[k : k + 8]
        return out + [0, 1] + ([0] * self.trail + [1] if self.trail else [])

    def words(self):
        """What the program has to give the host."""
        parts = [sum(bit << 15 - k for k, bit in enumerate(self.content[at : at + 16])) for at in (0, 16, 32)]
        parts[2] &= 0xFF00
        return parts + [self.payload[k] << 8 | self.payload[k + 1] for k in range(0, len(self.payload), 2)]

    def order(self):
        reserved, preamble, full, sync, startup = line(self.flags, 5)
        return flexray.frame(self.ident, self.payload, self.cycle, preamble, 1 - full, sync, startup, self.trail // 3, reserved)

    def lines(self):
        """What the sigrok decoder prints."""
        reserved, preamble, full, sync, startup = line(self.flags, 5)
        return [f"Reserved bit: {reserved}", f"Payload preamble indicator: {preamble}", f"Null frame indicator: {'data' if full else 'null'} frame",
                f"Sync frame indicator: {sync}", f"Startup frame indicator: {startup}", f"Frame ID: {self.ident}",
                f"Payload length: {len(self.payload) // 2}", f"Header CRC: 0x{self.header_sum:X} (OK)", f"Cycle: {self.cycle}",
                *(f"Data byte {k}: 0x{byte:02x}" for k, byte in enumerate(self.payload)), f"Frame CRC: 0x{self.sum:X} (OK)", "Frame end sequence"]  # fmt: skip


def some_frame(rng, channel, words, dynamic=False):
    full = rng.randrange(4) > 0
    sync = 0 if dynamic else rng.randrange(2)
    flags = (rng.randrange(2) & full) << 3 | full << 2 | sync << 1 | (sync & rng.randrange(2))
    payload = [rng.randrange(256) if full else 0 for _ in range(2 * words)]
    return Frame(channel, flags, rng.randrange(1, 2048 if dynamic else 1024), rng.randrange(64), payload, 3 * rng.randrange(1, 30) if dynamic else 0)


class Bus:
    """The far end of the RxD pins, P8 and P9."""

    def __init__(self, dut):
        self.dut, self.level = dut, 0x1F

    async def play(self, bit, bits, period, shake=lambda: 0):
        """Plays bits with every edge moved a little. Returns when the first one began."""
        begin, now = ps(), 1
        for k, level in enumerate(bits + [1]):
            if level != now:
                wait = round(begin + k * period + shake() - ps())
                if wait > 0:
                    await Timer(wait, "ps")
                self.level = self.level & ~(1 << bit) | level << bit
                self.dut.__getattr__("in").value = self.level
                now = level
        await Timer(max(1, round(begin + len(bits) * period - ps())), "ps")
        return begin


def said_frames(data, enable, frames, start, bit):
    """Checks TxD and TxEN of one channel against whole frames, to 3 ns in every edge. Returns when each one began."""
    ons, offs = enable.times(0), enable.times(1)
    assert len(ons) == len(offs) == len(frames), f"TxEN was low {len(ons)} times for {len(frames)} frames"
    begins = []
    for on, off, frame in zip(ons, offs, frames):
        bits = frame.bits(start)
        assert abs(off - on - len(bits) * bit) < 3_000, f"TxEN is low for {(off - on) / bit:.2f} bits, {len(bits)} are right"
        want = [(k, level) for k, (level, old) in enumerate(zip(bits, [1] + bits)) if level != old]
        got = [(t, level) for t, level in data.trace[1:] if on <= t <= off]
        assert [level for _, level in got] == [level for _, level in want], "TxD has the wrong edges"
        assert all(abs(t - on - k * bit) < 3_000 for (t, _), (k, _) in zip(got, want)), "an edge of TxD at the wrong time"
        begins.append(on)
    assert all(any(on <= t <= off for on, off in zip(ons, offs)) for t, _ in data.trace[1:]), "TxD moves while TxEN is high"
    return begins


async def flexray_chip(dut, speed, start):
    dut.__getattr__("in").value = 0x1F
    chip = await fresh(dut, flexray.parts(speed, start=start, wrong=WRONG))
    await chip.run(15)
    await Timer(40, "us")
    return chip


def flexray_tape(channel, pin, speed, frames):
    names = "reserved-bit:ppi:null-frame:sync-frame:startup-frame:id:length:header-crc:cycle:data-byte:frame-crc:cid-delimiter:cas"
    return {"stack": [["flexray", {"channel": pin, "channel_type": channel, "bitrate": round(speed)}]],
            "show": "flexray=" + names, "expect": [text for frame in frames for text in frame.lines()]}


@cocotb.test()
@cocotb.parametrize(mbit=[10, 5, 2.5])
async def flexray_frames(dut, mbit):
    """Both channels receive and send at the same time. Clocks 0.3 percent apart, edges up to an eighth of a bit away."""
    speed = mbit * 1e6
    rng, bit, start = draw(f"flexray {mbit}"), 1e12 / speed, {10: 9, 5: 6, 2.5: 3}[mbit]
    ours = {10: 6, 5: 12, 2.5: 24}[mbit] * CLOCK
    chip, bus = await flexray_chip(dut, speed, start), Bus(dut)
    wires = {c: (wire(dut, 8 + 2 * k), wire(dut, 9 + 2 * k)) for k, c in enumerate("AB")}
    reel, sent, heard, lock = await keep.start(dut), {"A": [], "B": []}, {"A": [], "B": []}, []
    sizes = [0, 1, 2, 127 if mbit == 10 else 40, 5, 0, 13]

    async def receive(k, channel):
        """The chip listens on this channel, or speaks: a node never does both on one."""
        for turn, words in enumerate(sizes):
            if (turn + k) % 2:
                frame = some_frame(rng, channel, words, dynamic=turn > 3)
                at = 780 + 122 * k if words < 120 else 780
                while lock:
                    await Timer(1, "us")
                lock.append(1)
                await chip.write(DATA, at, frame.order())
                await chip.send(k, at)
                lock.clear()
                expect = flexray.SENT
                sent[channel].append(frame)
            else:
                frame = some_frame(rng, channel, words, dynamic=turn > 3)
                period = bit * (1 + rng.choice((-0.0015, 0.0015)))
                await Timer(round(45 * bit), "ps")      # idle after the own frame
                await bus.play(k, frame.bits(rng.randrange(TSS[speed][0], TSS[speed][1] + 1)), period, lambda: rng.uniform(-bit / 8, bit / 8))
                heard[channel].append(frame)
                expect = None
            for _ in range(400):
                while lock:
                    await Timer(1, "us")
                lock.append(1)
                word = (await chip.read(2, k))[0] if (await chip.status())["out"] >> k & 1 else None
                got = await chip.read(DATA, (word & 1023) + 1, len(frame.words())) if word is not None and word >> 12 == 1 else None
                lock.clear()
                if word is not None:
                    break
                await Timer(2, "us")
            if expect is not None:
                assert word == expect, f"{channel}: {word} after a frame that was sent"
            else:
                assert word is not None and word >> 12 == 1, f"{channel}: {word} for a good frame of {words} words"
                assert got == frame.words(), f"{channel}: the wrong contents"

    tasks = [cocotb.start_soon(receive(k, c)) for k, c in enumerate("AB")]
    for task in tasks:
        await task
    await Timer(20, "us")
    for channel, (data, enable) in wires.items():
        said_frames(data, enable, sent[channel], start, ours)
    judges = [flexray_tape(c, keep.sent(8 + 2 * k), speed, sent[c]) for k, c in enumerate("AB")]
    judges += [flexray_tape(c, keep.heard(8 + k), speed, heard[c]) for k, c in enumerate("AB")]
    assert [(await chip.read(DATA, 192 + 32 * k + 4))[0] for k in (0, 1)] == [0, 0], "a report was lost"
    dut._log.info(f"flexray at {mbit} Mbit/s: {sum(map(len, sent.values()))} frames sent, {sum(map(len, heard.values()))} heard")
    await stop(dut, reel, f"flexray {mbit}", judges)


@cocotb.test()
@cocotb.parametrize(mbit=[10, 2.5])
async def flexray_damage(dut, mbit):
    """One damage in each frame, and a good frame after it. Then the shortest pause between two frames."""
    speed = mbit * 1e6
    rng, bit = draw(f"flexray damage {mbit}"), 1e12 / speed
    chip, bus = await flexray_chip(dut, speed, None), Bus(dut)
    start = {10: 9, 2.5: 3}[mbit]
    for turn in range(8):
        k = turn % 2
        frame = some_frame(rng, "AB"[k], 3)
        good = frame.bits(start)
        bits, first = list(good), start + 1
        kind = ("bss", "header", "payload", "sum", "end low", "end high", "bss high", "channel")[turn]
        place = {"bss": first + 10 * 6 + 1, "header": 0, "payload": first + 10 * 7 + 4, "sum": first + 10 * 12 + 3,
                 "end low": len(bits) - 2, "end high": len(bits) - 1, "bss high": first + 10 * 3, "channel": 0}[kind]  # fmt: skip
        if kind == "channel":                   # a right frame of the other channel
            other = Frame("BA"[k], frame.flags, frame.ident, frame.cycle, frame.payload)
            bits = other.bits(start)
        elif kind == "header":                  # only the sum of the header is wrong, the one of the frame covers it
            other = Frame("AB"[k], frame.flags, frame.ident, frame.cycle, frame.payload)
            other.content[30] ^= 1
            other.sum = remainder(other.content, 0x5D6DCB, 24, SEED_OF["AB"[k]])
            bits = other.bits(start)
        else:
            bits[place] ^= 1
        if kind == "end high":
            bits += [0, 0]
        await bus.play(k, bits, bit)
        words = [await answer(chip, k)]
        if kind == "end low" and mbit == 10:    # the one damage that the program does not see at this speed
            assert words[0] >> 12 == 1, f"{kind}: {words[0]:04X}"
            continue
        assert words[0] >> 12 == 2, f"{kind}: {words[0]:04X}"
        if kind in ("header", "payload", "sum", "channel", "end high"):
            assert words[0] & 15 == {"header": 2, "end high": 4}.get(kind, 3), f"{kind}: {words[0]:04X}"
        await Timer(round(200 * bit), "ps")
        while (await chip.status())["out"] >> k & 1:
            words.append((await chip.read(2, k))[0])
        dut._log.info(f"{kind}: {' '.join(f'{w:04X}' for w in words)}")
        assert all(word >> 12 == 2 for word in words), f"{kind}: {words}"
        await bus.play(k, good, bit)
        word = await answer(chip, k)
        assert word >> 12 == 1 and await chip.read(DATA, (word & 1023) + 1, 6) == frame.words(), f"after {kind}: {word:04X}"
    # two frames with less and less between them
    least = None
    for pause in (60, 50, 45, 40, 36, 32, 30, 28, 26, 24, 22, 20, 18, 16, 14, 11):
        pair = [some_frame(rng, "A", 2) for _ in range(2)]
        await bus.play(0, pair[0].bits(start) + [1] * pause + pair[1].bits(start), bit)
        await Timer(round(60 * bit) + 3_000_000, "ps")
        # the first report waits in the box, so the second one is counted as lost if it came
        first = await answer(chip, 0)
        assert first >> 12 == 1
        lost = (await chip.read(DATA, 196))[0]
        await chip.write(DATA, 196, [0])
        buffers = [await chip.read(DATA, 257 + 131 * n, 5) for n in (0, 1)]
        if lost == 1 and pair[0].words() in buffers and pair[1].words() in buffers:
            least = pause
        else:
            break
        await Timer(20, "us")
    dut._log.info(f"flexray at {mbit} Mbit/s: two frames with {least} idle bits between them are both read, {pause} are too few")
    assert least is not None


@cocotb.test()
async def flexray_node(dut):
    """The chip has a static slot on channel A and follows the frame of another node, which is 0.15 percent slow or fast."""
    rng, bit = draw("flexray node"), 1e5
    chip, bus = await flexray_chip(dut, 10e6, None), Bus(dut)
    wires = wire(dut, 8), wire(dut, 9)
    reel = await keep.start(dut)
    unit, length = 16 * CLOCK, 1500                         # a cycle of 1500 units, 400 us
    mine = some_frame(rng, "A", 4)
    await chip.write(DATA, 780, mine.order())
    await chip.write(DATA, 192 + 16, [7, 600, length, 0, 780, 3])
    leader, begins, cycles = [], [], []
    for cycle in (61, 62, 63, 0, 1, 2, 3, 4, 5):
        begin = ps()
        if cycle not in (1, 4, 5):                          # it is silent for one cycle, later for more
            frame = Frame("A", 0b00111, 7, cycle, [rng.randrange(256) for _ in range(6)])
            await bus.play(0, frame.bits(9), bit * 1.0015, lambda: rng.uniform(-12_000, 12_000))
            word = await answer(chip, 0)
            assert word >> 12 == 1 and await chip.read(DATA, (word & 1023) + 1, 6) == frame.words(), f"{word:04X}"
        begins.append(begin)
        cycles.append(cycle)
        assert await answer(chip, 0) == flexray.SENT
        await Timer(round(begin + length * unit * 1.0015 - ps()), "ps")
    await Timer(1000, "us")
    assert not (await chip.status())["out"] & 1, "it goes on without the other node"
    frames = [Frame("A", mine.flags, mine.ident, cycle, mine.payload) for cycle in cycles]
    ours = said_frames(*wires, frames, 9, 6 * CLOCK)
    off = [(at - begin) / 1e6 for at, begin in zip(ours, begins)]
    dut._log.info("start of the own frame after the other node, us: " + " ".join(f"{t:.2f}" for t in off))
    near = [t for t, cycle in zip(off, cycles) if cycle not in (1, 4, 5)]
    assert max(near) - min(near) < 0.5, "the slot moves"
    await stop(dut, reel, "flexray_node", [flexray_tape("A", keep.sent(8), 10e6, frames)])


@cocotb.test()
@cocotb.parametrize(mbit=[10, 5, 2.5])
async def flexray_symbols(dut, mbit):
    """Collision avoidance symbol and wakeup pattern, sent and heard."""
    bit, start = 1e12 / (mbit * 1e6), {10: 9, 5: 6, 2.5: 3}[mbit]
    ours = {10: 6, 5: 12, 2.5: 24}[mbit] * CLOCK
    chip, bus = await flexray_chip(dut, mbit * 1e6, None), Bus(dut)
    data, enable = wire(dut, 10), wire(dut, 11)
    await chip.send(1, flexray.symbol(start + 30))
    assert await answer(chip, 1) == flexray.SENT
    low = {10: 60, 5: 30, 2.5: 15}[mbit]                    # 6 us low and 18 us idle (table B-35 and B-36)
    await chip.send(1, flexray.symbol(low, times=5, idle=True))
    assert await answer(chip, 1) == flexray.SENT
    await Timer(5, "us")
    for name, trace in (("TxD", data), ("TxEN", enable)):
        falls, rises = trace.times(0), trace.times(1)
        long = [(b - a) / ours for a, b in zip(falls, rises)]
        assert [round(n, 2) for n in long] == [start + 30] + [low] * 5, f"{name}: low for {long} bits"
        assert all(round((b - a) / ours, 2) == 4 * low for a, b in zip(falls[1:], falls[2:])), f"{name}: the wakeup symbols"
    for bits in (start + 30, 29):
        await Timer(round(60 * bit), "ps")
        await bus.play(1, [0] * bits, bit)
        word = await answer(chip, 1)
        assert word >> 12 == 3 and abs((word & 0xFFF) * 16 * CLOCK - bits * bit) < 1e6, f"{word:04X} for {bits} low bits"
