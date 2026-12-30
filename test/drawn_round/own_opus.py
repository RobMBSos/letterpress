# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Quick tests of five drawn programs (tools/drawn/) by their own author: stepper_motor, em4100, aud, sda2506 and
flexray. They are not the judges of the round. Every number of a standard is written out here, not taken from the
programs. Through the pins. test/drawn_round/own_opus.sh runs them.

    SEED    any text. It changes all contents.
    WRONG   yes: every program gets its mistake on purpose, and every test has to fail. aud_rest is not
            about the mistake."""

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


async def field(dut, pin, hertz, over):
    """The field clock, half a period high, on an input P8 to P12."""
    half, level = round(5e11 / hertz), 0
    while not over:
        dut.__getattr__("in").value = 0x1F & ~(1 << pin - 8) | level << pin - 8
        level ^= 1
        await Timer(half, "ps")


@cocotb.test()
@cocotb.parametrize(case=[0, 1, 2, 3])
async def em4100_tag(dut, case):
    """Random tags with both speeds of a bit and fields at both ends of the range, and a tag that changes."""
    rng = draw(f"em4100 {case}")
    hertz, cycles = ((125e3, 64), (100e3, 32), (150e3, 64), (rng.uniform(100e3, 150e3), 32))[case]
    chip = await fresh(dut, em4100.parts(field=9, out=8, cycles=cycles, wrong=WRONG))
    over = []
    clock = cocotb.start_soon(field(dut, 9, hertz, over))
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
