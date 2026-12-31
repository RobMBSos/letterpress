# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Quick tests of i2c (tools/core/) by its own author. They are not the judges of the round. Every number of a standard is written
out here, not taken from the programs. Through the pins. test/core_round/own_opus.sh runs them.

    SEED    any text. It changes all contents.
    WRONG   yes: every program gets its mistake on purpose, and every test has to fail."""

import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ReadOnly, Timer
from cocotb.utils import get_sim_time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "tools/core"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from chip import DATA, MAILBOX  # noqa: E402
from test import power_up  # noqa: E402
import tape as keep  # noqa: E402
import i2c  # noqa: E402

SEED = os.environ.get("SEED", "letterpress")
WRONG = os.environ.get("WRONG") == "yes"
NS, US, MS = 1000, 1_000_000, 1_000_000_000


def ps():
    return round(get_sim_time("ps"))


def draw(name):
    return random.Random(f"{SEED} {name}")


async def fresh(dut, *programs):
    """A chip with these programs, all of them running."""
    dut.spi.value = 0b100                       # a test that failed can leave the port of the host in the middle of a word
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    dut.ext_oe.value, dut.ext_o.value, dut.pull.value = 0, 0, 0xFF
    dut.__getattr__("in").value = 0x1F
    threads = 0
    for thread, source, names, data in [part for program in programs for part in program]:
        for address, words in data.items():
            await chip.write(DATA, address, words)
        await chip.load(thread, source, names)
        threads |= 1 << thread
    dut._log.info(f"{chip.top} words of program with the loader")
    await chip.run(threads)
    await Timer(30, "us")                       # a thread copies its alphabet first
    return chip


async def answer(chip, thread, most_ms=100, every=2):
    """The next word from a thread."""
    end = ps() + most_ms * MS
    while not (await chip.status())["out"] >> thread & 1:
        assert ps() < end, f"thread {thread}: nothing after {most_ms} ms"
        await Timer(every, "us")
    return (await chip.read(MAILBOX, thread))[0]


# ---- I2C, UM10204 table 11 -------------------------------------------------------------------------------

SCL, SDA = 0, 1
# least of: LOW, HIGH, START hold, repeated START setup, STOP setup, bus free, data setup. Then the latest data after a fall, and the period
TIMES = {100e3: (4700, 4000, 4000, 4700, 4000, 4700, 250, 3450, 10_000), 400e3: (1300, 600, 600, 600, 600, 1300, 100, 900, 2500),
         1e6: (500, 260, 260, 260, 260, 500, 50, 450, 1000)}  # fmt: skip


class Wires:
    """P0 and P1 with everything that is on them. `trace` is [(ps, scl, sda), ...]. Others pull with `low`, and hear with `wait`."""

    def __init__(self, dut):
        self.dut, self.pulls, self.over = dut, {}, False
        self.now = (1, 1)
        self.trace = [(ps(), 1, 1)]
        self.ears = []
        cocotb.start_soon(self.run())

    async def run(self):
        while not self.over:
            await self.dut.bus.value_change
            await ReadOnly()
            word = int(self.dut.bus.value)
            now = (word >> SCL & 1, word >> SDA & 1)
            if now != self.now:
                old, self.now = self.now, now
                self.trace.append((ps(), *now))
                for ear in self.ears:
                    ear(old, now)

    def low(self, who, scl=None, sda=None):
        old = self.pulls.get(who, (0, 0))
        self.pulls[who] = (old[0] if scl is None else scl, old[1] if sda is None else sda)
        self.dut.ext_oe.value = sum(any(pull[k] for pull in self.pulls.values()) << pin for k, pin in enumerate((SCL, SDA)))

    def later(self, ns, who, **what):
        async def act():
            await Timer(max(1, round(ns * NS)), "ps")
            self.low(who, **what)
        cocotb.start_soon(act())


def measure(trace, speed):
    """Reads the wires and checks every time of the table. Gives [[(byte, acknowledged), ...], ...], one list for each START, with
    "stop" after the last one of a transfer, and all periods. Data may be late if
    SCL stays low for longer because of it, table 11 note 4."""
    low, high, hold, again, stop, free, setup, valid, period = (t * NS for t in TIMES[speed])
    out, bits, fell, rose, moved, ended, began, late, shortest = [], None, None, None, None, None, None, False, []
    for (_, c0, d0), (t, c1, d1) in zip(trace, trace[1:]):
        assert (c0, d0) == (c1, d1) or c0 == c1 or d0 == d1, f"both wires move at {t / US:.3f} us"
        if c0 and c1 and d0 != d1:
            if not d1:                                     # START
                if bits is None:
                    assert ended is None or t - ended >= free, f"bus free for {(t - ended) / NS:.0f} ns"
                else:
                    assert len(bits) % 9 in (0, 1), f"a START after {len(bits)} bits"
                    assert t - rose >= again, f"repeated START {(t - rose) / NS:.0f} ns after SCL rose"
                out.append([])
                bits, began = [], t
            else:
                assert bits is not None, f"a STOP without a START at {t / US:.3f} us"
                assert t - rose >= stop, f"STOP {(t - rose) / NS:.0f} ns after SCL rose"
                out.append("stop")
                bits, ended = None, t
            moved = t
        elif d0 != d1:
            assert fell is not None, "SDA moves"
            late, moved = t - fell > valid, t
        elif c1:
            if bits is not None:
                assert t - fell >= low - 1, f"SCL is low for {(t - fell) / NS:.0f} ns at {t / US:.3f} us"
                assert not late or t - moved >= 0.8 * low, f"SDA moves {(moved - fell) / NS:.0f} ns after SCL fell, and SCL rises soon after"
                late = False
                assert t - moved >= setup, f"SDA moves {(t - moved) / NS:.0f} ns before SCL rises at {t / US:.3f} us"
                if rose is not None and rose > began:
                    shortest.append(t - rose)
                    assert t - rose >= period - 40, f"a period of {(t - rose) / NS:.0f} ns at {t / US:.3f} us"
                bits.append(d1)
                if len(bits) % 9 == 0:
                    out[-1].append((sum(b << 7 - k for k, b in enumerate(bits[-9:-1])), not bits[-1]))
            rose = t
        else:
            if bits is not None:
                assert t - max(rose or 0, began) >= (high if rose and rose > began else hold) - 1, f"SCL is high for {(t - max(rose or 0, began)) / NS:.0f} ns at {t / US:.3f} us"
            fell = t
    return out, shortest


class SoftTarget:
    """Registers behind an address. stretch(): ns to hold SCL low after a fall. refuse: the number of the byte, from the address on,
    that gets no acknowledge."""

    def __init__(self, wires, address, name="target", delay=300, stretch=None, refuse=None):
        self.wires, self.address, self.name, self.delay, self.stretch, self.refuse = wires, address, name, delay, stretch, refuse
        self.registers, self.pointer, self.count = [0] * 256, 0, None
        self.first = self.second = None
        wires.ears.append(self.hear)
        self.seen = 0

    def hear(self, old, new):
        (c0, d0), (c1, d1) = old, new
        if c0 and c1 and d0 != d1:
            self.count, self.bits, self.mode = (0 if d0 else None), [], "address"
            if not d0:
                self.wires.later(self.delay, self.name, sda=0)
            self.place = 0
            return
        if self.count is None or c0 == c1:
            return
        if c1:
            self.bits.append(d1)
            return
        k, delay = len(self.bits), self.delay
        if self.stretch and (hold := self.stretch()):
            self.wires.later(1, self.name, scl=1)
            self.wires.later(hold + delay, self.name, scl=0)
        if k == 0:
            return
        if k % 9 == 8:
            byte = sum(b << 7 - j for j, b in enumerate(self.bits[-8:]))
            ok = self.byte(byte)
            self.place += 1
            self.wires.later(delay, self.name, sda=int(ok))
        elif self.mode == "read" and (k % 9 or not self.bits[-1] or k == 9):
            if k % 9 == 0:
                self.shift = self.registers[self.pointer]
                self.pointer = self.pointer + 1 & 255
            self.wires.later(delay, self.name, sda=1 - (self.shift >> 7 - k % 9 & 1))
        elif self.mode == "read":
            self.mode = "done"
            self.wires.later(delay, self.name, sda=0)
        elif k % 9 == 0:
            self.wires.later(delay, self.name, sda=0)

    def byte(self, byte):
        """A byte is complete. Gives whether it is acknowledged."""
        if self.mode in ("read", "done", "other"):
            return False
        good = self.place != self.refuse
        if self.mode == "address":
            self.mode = ("read" if byte & 1 else "pointer") if byte >> 1 == self.address else "other"
            if self.address >= 0x400:
                if byte == 0xF0 | self.address >> 7 & 6:
                    self.mode = "second"
                elif byte == (0xF1 | self.address >> 7 & 6) and self.second == self.address:
                    self.mode = "read"
            good = good and self.mode != "other"
        elif self.mode == "second":
            self.mode = "pointer" if byte == self.address & 255 else "other"
            self.second = self.address if self.mode == "pointer" else None
            good = self.mode == "pointer"
        elif self.mode == "pointer":
            self.pointer, self.mode = byte, "write"
        else:
            self.registers[self.pointer] = byte
            self.pointer = self.pointer + 1 & 255
        if not good:
            self.mode = "other"
        return good


async def ask(chip, parts, place=512, most_ms=100, thread=0):
    """One order, with the answer of the chip and what it read."""
    words = i2c.order(*parts)
    await chip.write(DATA, place, words)
    await chip.send(thread, place)
    word = await answer(chip, thread, most_ms)
    got = i2c.answer(word, words, place)
    return got, i2c.received(words, await chip.read(DATA, place, len(words)))


def thin(reel, every):
    """Keeps one sample of so many, with four bytes instead of three: sigrok-cli reads pieces of 4 MiB, and loses its place if a sample
    is cut."""
    if reel is None:
        return
    folder = Path(f"tapes/{60_000_000 // every}")
    folder.mkdir(exist_ok=True)
    whole = Path(f"tapes/{reel}.bin").read_bytes()
    (folder / f"{reel}.bin").write_bytes(b"".join(whole[k : k + 3] + b"\0" for k in range(0, len(whole), 3 * every)))
    Path(f"tapes/{reel}.json").rename(folder / f"{reel}.json")
    Path(f"tapes/{reel}.bin").unlink()


@cocotb.test()
@cocotb.parametrize(speed=[100e3, 400e3, 1e6])
async def i2c_controller(dut, speed):
    """Writes, reads and both with a repeated START, short ones and one of 256 bytes, without a reload."""
    rng = draw(f"controller {speed}")
    chip = await fresh(dut, i2c.controller(SCL, SDA, speed=speed, broken=WRONG))
    wires, delay = Wires(dut), {100e3: 1500, 400e3: 700, 1e6: 300}[speed]
    target, other = SoftTarget(wires, 0x50, delay=delay), SoftTarget(wires, 0x2A, "other", delay)
    target.registers, want = [rng.randrange(256) for _ in range(256)], []
    copy = list(target.registers)
    reel = await keep.start(dut)
    for k in range(12 if speed > 100e3 else 6):
        first, data = rng.randrange(256), [rng.randrange(256) for _ in range(rng.randrange(6))]
        if k == 4 and speed > 100e3:
            data = [rng.randrange(256) for _ in range(256)]
        code, back = await ask(chip, [(0x50, [first, *data], 0)])
        assert code == (i2c.OK, None), code
        want += [[(0xA0, True), *((b, True) for b in [first, *data])], "stop"]
        for j, b in enumerate(data):
            copy[first + j & 255] = b
        assert target.registers == copy
        first, count = rng.randrange(256), 256 if k == 5 and speed > 100e3 else rng.randrange(1, 6)
        read = [copy[first + j & 255] for j in range(count)]
        if k % 3 == 2:
            assert (await ask(chip, [(0x50, [first], 0)]))[0] == (i2c.OK, None)
            code, back = await ask(chip, [(0x50, None, count)])
            want += [[(0xA0, True), (first, True)], "stop"]
        else:
            code, back = await ask(chip, [(0x50, [first], count)])
            want += [[(0xA0, True), (first, True)]]
        assert (code, back) == ((i2c.OK, None), [read]), (code, back, read)
        want += [[(0xA1, True), *((b, j < count - 1) for j, b in enumerate(read))], "stop"]
    got, periods = measure(wires.trace, speed)
    assert got == want
    dut._log.info(f"SCL runs at {1e9 / min(periods):.1f} kHz at most, {1e9 * len(periods) / sum(p for p in periods if p < 3 * min(periods)):.1f} in the mean")
    assert other.registers == [0] * 256
    await stop(dut, reel, f"i2c controller {speed}", want)


async def stop(dut, reel, test, want):
    if reel is None:
        return
    parts, ends = [], []
    for item in want:
        if item == "stop":
            ends[-1] = False
        else:
            parts.append(item)
            ends.append(True)
    await keep.stop(dut, reel, test, [keep.i2c(SCL, SDA, parts, [k for k, more in enumerate(ends) if more])])
    thin(reel, 6)


@cocotb.test()
@cocotb.parametrize(speed=[100e3, 400e3, 1e6])
async def i2c_places(dut, speed):
    """No acknowledge at each place, nobody there, ten bit addresses, and stretching at any fall of SCL."""
    rng = draw(f"places {speed}")
    chip = await fresh(dut, i2c.controller(SCL, SDA, speed=speed, broken=WRONG))
    wires, delay = Wires(dut), {100e3: 1500, 400e3: 700, 1e6: 300}[speed]
    target, long = SoftTarget(wires, 0x50, delay=delay), SoftTarget(wires, 0x400 + rng.randrange(1024), "long", delay)
    for k in range(5):
        target.refuse = k
        assert (await ask(chip, [(0x50, [9, 0, 255, 7], 0)]))[0] == (i2c.NACK, (0, k)), k
    target.refuse = None
    assert (await ask(chip, [(0x51, None, 3)]))[0] == (i2c.NACK, (0, 0))
    assert (await ask(chip, [(0x50, [1], 0), (0x51, None, 3)]))[0] == (i2c.NACK, (1, 0))
    assert (await ask(chip, [(0x50, [], 0)]))[0] == (i2c.OK, None)
    data = [rng.randrange(256) for _ in range(9)]
    for device in (long, target):
        device.stretch = lambda: rng.choice((0, 0, 0, rng.uniform(500, 30_000)))
        got = await ask(chip, [(device.address, [7, *data], 0), (device.address, [7], 9)])
        assert got == ((i2c.OK, None), [data]), f"{device.name} {got} {data}"
    measure(wires.trace, speed)


@cocotb.test()
async def i2c_stuck(dut):
    """Wires that are held low before or in a transfer are told in time, let go, and the next transfer works."""
    rng = draw("stuck")
    chip = await fresh(dut, i2c.controller(SCL, SDA, limit=0.001, patience=0.002, broken=WRONG))
    wires = Wires(dut)
    target = SoftTarget(wires, 0x50, delay=700)
    for scl, sda in ((1, 0), (0, 1), (1, 1)):
        wires.low("stuck", scl, sda)
        start = ps()
        assert (await ask(chip, [(0x50, [1, 2], 0)]))[0] == (i2c.BUSY, None)
        dut._log.info(f"busy told after {(ps() - start) / MS:.2f} ms")
        assert ps() - start < 3 * MS and not int(dut.uio_oe.value) & 3
        wires.low("stuck", 0, 0)
        assert (await ask(chip, [(0x50, [1, 2], 0)]))[0] == (i2c.OK, None)
    for _ in range(12):
        async def hold():
            while wires.now == (1, 1):
                await Timer(1, "us")
            await Timer(rng.randrange(5, 150), "us")
            wires.low("stuck", scl=1)
        cocotb.start_soon(hold())
        start = ps()
        code = (await ask(chip, [(0x50, [3], 3)]))[0]
        assert code[0] == i2c.STUCK, code
        assert ps() - start < 2.3 * MS and not int(dut.uio_oe.value) & 3
        wires.low("stuck", 0, 0)
        target.count = None
        wires.low("target", 0, 0)
        await Timer(20, "us")
        assert (await ask(chip, [(0x50, [3], 3)]))[0] == (i2c.OK, None)
    at = len(wires.trace)
    await chip.send(0, i2c.CLEAR)
    assert await answer(chip, 0) >> 12 & 7 == i2c.OK
    got = wires.trace[at:]
    assert sum(1 for (_, a, _), (_, b, _) in zip(got, got[1:]) if b and not a) == 10 and got[-1][1:] == (1, 1)


class SoftController:
    """A second controller with the least times of the table, or `more` of them. It stops when it loses."""

    def __init__(self, wires, speed, name="rival", more=1.0):
        self.wires, self.name = wires, name
        self.low, self.high, self.hold, self.again, self.stop, self.free, *_ = (t * more for t in TIMES[speed])
        self.high = max(self.high, TIMES[speed][8] * more - self.low)
        self.first = min(300, self.low / 4)

    async def rest(self, ns):
        await Timer(max(1, round(ns * NS)), "ps")

    async def bit(self, value):
        """Gives the level of SDA, or None if another controller pulls it low."""
        await self.rest(self.first)
        self.wires.low(self.name, sda=1 - value)
        await self.rest(self.low - self.first)
        self.wires.low(self.name, scl=0)
        await self.rest(20)
        while not self.wires.now[0]:
            await self.rest(20)
        end = ps() + self.high * NS
        got = self.wires.now[1]
        while ps() < end and self.wires.now[0]:            # the other one may end the high time earlier, 3.1.7
            await self.rest(20)
            got = got and (self.wires.now[1] or not self.wires.now[0])         # a START in the middle of a one
        self.wires.low(self.name, scl=1)
        return got

    async def byte(self, value):
        for k in range(7, -1, -1):
            if await self.bit(value >> k & 1) != value >> k & 1:
                self.wires.low(self.name, 0, 0)
                return "lost"
        return not await self.bit(1)

    async def begin(self, again=False):
        if again:
            await self.rest(self.first)
            self.wires.low(self.name, sda=0)
            await self.rest(self.low - self.first)
            self.wires.low(self.name, scl=0)
            await self.rest(20)
            while not self.wires.now[0]:
                await self.rest(20)
            end = ps() + (self.again + 40) * NS
            while ps() < end and self.wires.now[1]:        # the START of the other one counts for both
                await self.rest(20)
        self.wires.low(self.name, sda=1)
        end = ps() + self.hold * NS
        while ps() < end and self.wires.now[0]:
            await self.rest(20)
        self.wires.low(self.name, scl=1)

    async def end(self):
        await self.rest(self.first)
        self.wires.low(self.name, sda=1)
        await self.rest(self.low - self.first)
        self.wires.low(self.name, scl=0)
        await self.rest(20)
        while not self.wires.now[0]:
            await self.rest(20)
        await self.rest(self.stop + 40)
        self.wires.low(self.name, sda=0)
        await self.rest(self.free)

    async def run(self, parts):
        """[(first byte, bytes to send or a number to read), ...] with a repeated START between them, then STOP."""
        out = []
        for k, (first, what) in enumerate(parts):
            await self.begin(k > 0)
            ok = await self.byte(first)
            if ok == "lost":
                return "lost"
            got = [ok]
            for j in range(what if ok and isinstance(what, int) else 0):
                bits = [await self.bit(1) for _ in range(8)]
                got.append(sum(b << 7 - n for n, b in enumerate(bits)))
                last = int(j == what - 1)
                if await self.bit(last) != last:           # another controller acknowledges and reads on
                    self.wires.low(self.name, 0, 0)
                    return "lost"
            for value in what if ok and not isinstance(what, int) else ():
                got.append(await self.byte(value))
                if got[-1] == "lost":
                    return "lost"
            out.append(got)
        await self.end()
        return out


@cocotb.test()
@cocotb.parametrize(speed=[100e3, 400e3])
async def i2c_rival(dut, speed):
    """Two controllers begin at the same time. The one with the first zero wins, and its transfer is whole."""
    rng = draw(f"rival {speed}")
    chip = await fresh(dut, i2c.controller(SCL, SDA, speed=speed, broken=WRONG))
    wires = Wires(dut)
    target = SoftTarget(wires, 0x50, delay=300)
    lost = won = 0
    for _ in range(30):
        theirs, mine = [7] + [rng.randrange(256) for _ in range(3)], [7] + [rng.randrange(256) for _ in range(3)]
        if rng.random() < 0.5:                             # the difference comes late
            mine[:3] = theirs[:3]
        rival = SoftController(wires, speed, more=rng.choice((1.0, 1.3)))
        words = i2c.order((0x50, mine, 0))
        await chip.write(DATA, 512, words)
        await chip.send(0, 512)
        while wires.now == (1, 1):                         # as late as two controllers can do it
            await Timer(20, "ns")
        await Timer(rng.randrange(1, 200), "ns")
        got = await rival.run([(0xA0, theirs)])
        code, where = i2c.answer(await answer(chip, 0), words, 512)
        if got == "lost":
            won += 1
            assert code == i2c.OK and target.registers[7:10] == mine[1:]
        else:
            assert got == [[True] * 5] and target.registers[7:10] == theirs[1:], got
            if mine == theirs:
                assert code == i2c.OK
            else:
                lost += 1
                k = next(k for k in range(4) if mine[k] != theirs[k])
                assert (code, where) == (i2c.LOST, (0, k + 1)), (code, where, mine, theirs)
        await Timer(20, "us")
    dut._log.info(f"won {won}, lost {lost}")
    assert won and lost


@cocotb.test()
@cocotb.parametrize(speed=[100e3, 400e3, 1e6], case=["read", "stop", "again", "other stop"])
async def i2c_rival_end(dut, speed, case):
    """Two controllers whose transfers are the same until one of them ends. What the chip lets go at a NACK, a STOP or a repeated
    START may be held low by the other one. Then the chip has lost and must not touch the wires any more."""
    rng = draw(f"rival end {speed} {case}")
    chip = await fresh(dut, i2c.controller(SCL, SDA, speed=speed, broken=WRONG))
    wires = Wires(dut)
    target = SoftTarget(wires, 0x50, delay=200)
    count = {"lost": 0, "won": 0, "same": 0}
    for turn in range(16):
        target.registers = [rng.randrange(256) for _ in range(256)]
        first, data = rng.randrange(200), [rng.randrange(256) for _ in range(4)]
        mine = rng.randrange(1, 4)
        if case == "read":                                  # the longer read wins, two of the same length both end
            theirs = max(1, mine + (1, 1, 0, -1)[turn % 4])
            if turn % 2:
                await ask(chip, [(0x50, [first], 0)])
                parts, order = [(0x50, None, mine)], [(0xA1, theirs)]
            else:
                parts, order = [(0x50, [first], mine)], [(0xA0, [first]), (0xA1, theirs)]
            want = "won" if mine > theirs else "same" if mine == theirs else "lost"
        elif case == "other stop":                          # the other one ends where the chip starts again
            parts, order, want = [(0x50, [first, *data[:mine]], 2)], [(0xA0, [first, *data[:mine]])], "lost"
        else:                                               # the other one goes on with a zero or with a one
            one = turn % 2 and case == "stop"               # against a repeated START no one may come, 3.1.8
            data[mine] = data[mine] & 127 | one << 7
            parts, order = [(0x50, [first, *data[:mine]], 2 if case == "again" else 0)], [(0xA0, [first, *data])]
            want = "won" if one else "lost"
        words = i2c.order(*parts)
        before = list(target.registers)
        await chip.write(DATA, 512, words)
        await chip.send(0, 512)
        while wires.now == (1, 1):
            await Timer(20, "ns")
        await Timer(rng.randrange(1, 120), "ns")
        other = SoftController(wires, speed)
        other.again = 1.2e9 / speed                         # a quicker repeated START than that of the chip is in the host note
        got = await other.run(order)
        code, where = i2c.answer(await answer(chip, 0), words, 512)
        await Timer(5, "us")
        text = f"turn {turn}: chip {parts} gives {code, where}, the other one {order} gives {got}"
        assert int(dut.uio_oe.value) & 3 == 0, text
        assert (got == "lost") == (want == "won"), text
        assert code == (i2c.LOST if want == "lost" else i2c.OK), text
        count[want] += 1
        if want != "won":                                   # its transfer is whole
            registers = list(before)
            for part, (begin, what) in zip(got, order):
                if isinstance(what, int):
                    at = first
                    assert part == [True, *(before[at + j & 255] for j in range(what))], text
                else:
                    assert part == [True] * (1 + len(what)), text
                    for j, value in enumerate(what[1:]):
                        registers[first + j & 255] = value
            assert target.registers == registers, text
        if want == "lost":
            number = {"read": mine, "stop": mine + 2, "again": mine + 2, "other stop": mine + 2}[case]
            assert where == (int(case == "read" and len(parts[0][1] or ()) > 0), number), text
    dut._log.info(f"{case} at {speed / 1e3:.0f} kHz: {count}")


@cocotb.test()
@cocotb.parametrize(speed=[100e3, 400e3, 1e6])
async def i2c_time(dut, speed):
    """How long some orders take, from the mailbox to the answer and from the START to the STOP."""
    if WRONG:
        raise AssertionError("there is nothing to break here")
    chip = await fresh(dut, i2c.controller(SCL, SDA, speed=speed))
    wires = Wires(dut)
    SoftTarget(wires, 0x50, delay=300)
    for name, parts in (("write 1", [(0x50, [1, 2], 0)]), ("read 1", [(0x50, None, 1)]), ("write and read", [(0x50, [1], 8)]), ("write 32", [(0x50, [0, *range(32)], 0)]),
                        ("read 32", [(0x50, None, 32)])):  # fmt: skip
        words, at = i2c.order(*parts), len(wires.trace)
        await chip.write(DATA, 512, words)
        await chip.send(0, 512)
        assert await answer(chip, 0) >> 12 == 0
        trace = wires.trace[at:]
        dut._log.info(f"TIME {speed / 1e3:.0f} kHz {name}: {(trace[-1][0] - trace[0][0]) / US:.3f} us on the wires")


@cocotb.test()
@cocotb.parametrize(speed=[100e3, 400e3])
async def i2c_target(dut, speed):
    """Written and read by a controller with the least times, beside a second target. Every byte is told."""
    rng = draw(f"target {speed}")
    size = rng.choice((16, 64, 256))
    registers = [rng.randrange(256) for _ in range(size)]
    chip = await fresh(dut, i2c.target(0x2A, SCL, SDA, size=size, registers=registers, broken=WRONG))
    wires = Wires(dut)
    other = SoftTarget(wires, 0x2B, "other", 300)
    rival, told, late = SoftController(wires, speed), [], [0, False]

    async def host():
        while not late[1]:
            while not (await chip.status())["out"] >> 1 & 1 and not late[1]:
                await Timer(1, "us")
            if late[1]:
                return
            word = (await chip.read(MAILBOX, 1))[0]
            told.append(word)
            if late[0]:
                await Timer(rng.randrange(late[0]), "us")
    cocotb.start_soon(host())
    pointer, want = 0, []
    for k in range(25):
        late[0] = 200 if k > 18 else 0
        kind = rng.choice(("write", "read", "both", "other", "probe"))
        data = [rng.randrange(256) for _ in range(rng.randrange(1, 9))]
        if kind == "other":
            first = rng.randrange(256)
            assert await rival.run([(0x56, [first, *data]), (0x56, [first]), (0x57, len(data))]) == [[True] * (len(data) + 2), [True] * 2, [True, *data]]
            assert await rival.run([(0x58, [1, 2])]) == [[False]] or WRONG
        elif kind == "probe":
            assert await rival.run([(0x54, [])]) == [[True]]
        if kind in ("write", "both"):
            pointer = rng.randrange(size)
            sent = data if kind == "write" else []
            got = await rival.run([(0x54, [pointer, *sent])] + ([(0x55, len(data))] if kind == "both" else []))
            assert got[0] == [True] * (2 + len(sent)), got
            for value in sent:
                registers[pointer] = value
                want.append(value << 8 | pointer)
                pointer = (pointer + 1) % size
            if kind == "both":
                assert got[1] == [True] + [registers[(pointer + j) % size] for j in range(len(data))], got
                pointer = (pointer + len(data)) % size
        elif kind == "read":
            got = await rival.run([(0x55, len(data))])
            assert got == [[True] + [registers[(pointer + j) % size] for j in range(len(data))]], (got, pointer)
            pointer = (pointer + len(data)) % size
    await Timer(1, "ms")
    late[1] = True
    await Timer(1, "ms")
    assert told == want
    assert [w >> 8 for w in await chip.read(DATA, 256, size)] == registers
    got, periods = measure(wires.trace, speed)
    late, fell = 0, None
    for (_, c0, d0), (t, c1, d1) in zip(wires.trace, wires.trace[1:]):
        fell = t if c0 and not c1 else fell
        late = max(late, t - fell) if not c1 and d0 != d1 else late
    dut._log.info(f"SCL runs at {1e9 / min(periods):.1f} kHz at most, {size} registers, {len(want)} bytes told, SDA moves {late} ps after SCL fell at most")
    assert late <= TIMES[speed][7] * NS



@cocotb.test()
async def i2c_target_limit(dut):
    """The shortest low time of SCL that the target takes without stretching. It has to be below that of the table for 400 kHz."""
    if WRONG:
        raise AssertionError("there is nothing to break here")
    good = {}
    for low in range(1300, 450, -25):
        chip = await fresh(dut, i2c.target(0x2A, SCL, SDA, registers=range(100, 200)))
        rival = SoftController(Wires(dut), 1e6)
        rival.low, rival.first = low, 100
        for name, parts, want in (("write", [(0x54, [3, 9])], [[True] * 3]), ("read", [(0x55, 3)], [[True, 104, 105, 106]])):
            if await rival.run(parts) == want and good.get(name, low + 25) == low + 25:
                good[name] = low
            await Timer(20, "us")
    dut._log.info(f"SCL can be low for {good} ns and high for 260")
    assert max(good.values()) < 1300
