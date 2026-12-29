# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Six more protocols (tools/more/), each against a judge that another author wrote from the standard only
(test/more/*_judge.py). Through the pins, so it also runs on the gates. tools/more_a.sh runs it.

    SEED    any text. It changes all contents, clock errors and edges.
    WRONG   a mistake on purpose. more_a_mistakes.py has the list, and which tests each one has to fail:
            yes in one program of each protocol, ears in the receivers of NEC, LIN, S/PDIF and CEC, and more for
            CEC, one for each check of its program. tools/more_a.sh compares the results with that list.
    SHORT   yes: as little content as covers each side with a good and a damaged message, for the gates. GATES
            means SHORT too.
    TRACE   a file for a run of one test. It gets every settled state of all output pins, for more_a_compare.py."""

import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import Event, First, Lock, ReadOnly, ReadWrite, Timer
from cocotb.utils import get_sim_time

for folder in ("tools/more", "test/more"):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / folder))
from chip import DATA, MAILBOX  # noqa: E402
from test import power_up  # noqa: E402
import tape as keep  # noqa: E402
from standards import Wrong  # noqa: E402
import cec  # noqa: E402
import cec_judge  # noqa: E402
import dshot  # noqa: E402
import dshot_judge  # noqa: E402
import lin  # noqa: E402
import lin_judge  # noqa: E402
import mdio  # noqa: E402
import mdio_judge  # noqa: E402
from more_a_mistakes import MISTAKES  # noqa: E402
import nec  # noqa: E402
import nec_judge  # noqa: E402
import spdif  # noqa: E402
import spdif_judge  # noqa: E402

SEED = os.environ.get("SEED", "letterpress")
MISTAKE = os.environ.get("WRONG", "")
assert not MISTAKE or MISTAKE in MISTAKES, f"there is no mistake with the name {MISTAKE}"
WRONG, EARS = MISTAKE == "yes", MISTAKE == "ears"
SHORT = "yes" in (os.environ.get("SHORT"), os.environ.get("GATES"))
OUT, IN = 8, 8                                  # P8 is bit 2 of uo_out, and its input is bit 0 of `in`


def ps():
    return round(get_sim_time("ps"))


async def until(ready, what, every_us=1, most_ms=100):
    """Waits for something that the chip has to do. A program that stays silent fails here, and does not go on for ever."""
    end = ps() + most_ms * 1_000_000_000
    while not ready():
        assert ps() < end, f"{what}: nothing after {most_ms} ms"
        await Timer(every_us, "us")


def draw(name):
    return random.Random(f"{SEED} {name}")


class NoMistake(Exception):
    """A mistake that changes nothing. Not an AssertionError, which would look like a mistake that was found."""


def swapped(source, old, new):
    """For the mistakes. If the program changes, a mistake cannot get lost without a word."""
    if source.count(old) != 1 or old == new:
        raise NoMistake(f"{old!r} is {source.count(old)} times in the program")
    return source.replace(old, new)


def altered(alphabet, words):
    """The same for the words of an alphabet, {place: word}."""
    for place, word in words.items():
        if alphabet[place] == word:
            raise NoMistake(f"word {place} of the alphabet is {word} without the mistake")
        alphabet[place] = word


def shaker(rng, most):
    return lambda: rng.uniform(-most, most)


class Edges:
    """What one wire does, as [(ps, level), ...]. The first entry is its level now.
    On the gates the outputs change one after the other at the same time. ReadOnly comes when all of them are done."""

    def __init__(self, signal, bit):
        self.signals, self.bit = (signal,), bit
        self.begin()

    def begin(self):
        self.trace = [(ps(), self.level())]
        self.task = cocotb.start_soon(self.record())

    def level(self):
        return int(self.signals[0].value) >> self.bit & 1

    async def record(self):
        while True:
            await First(*(signal.value_change for signal in self.signals))
            await ReadOnly()
            if self.level() != self.trace[-1][1]:
                self.trace.append((ps(), self.level()))

    def cut(self):
        """The edges so far. The next ones go into a new trace."""
        trace, self.trace = self.trace, [(ps(), self.trace[-1][1])]
        return trace


class Pulls(Edges):
    """What the chip does to an open drain wire, P0 to P7: 0 while it pulls."""

    def __init__(self, dut, pin):
        self.signals, self.pin = (dut.uio_oe, dut.uio_out), pin
        self.begin()

    def level(self):
        enable, out = (int(signal.value) >> self.pin & 1 for signal in self.signals)
        return 1 - (enable & ~out & 1)


def said(pin):
    """Where the output of a pin is, for Edges."""
    return pin - 6


LEVELS = [0x1F]                                 # what the far end drives. A signal shows a new value only later


def put(dut, pin, level):
    """The far end drives an input pin, P8 to P12."""
    LEVELS[0] = LEVELS[0] & ~(1 << pin - 8) | level << pin - 8
    dut.__getattr__("in").value = LEVELS[0]


def refused(judge, *trace):
    """The reason why a judge does not take a trace."""
    try:
        judge(*trace)
    except Wrong as wrong:
        return str(wrong)
    raise AssertionError("the judge took a wrong signal")


async def play(edges, drive):
    """Plays [(ps, level), ...] from now on."""
    start = ps()
    for t, level in edges:
        wait = start + t - ps()
        if wait > 0:
            await Timer(round(wait), "ps")
        drive(level)


class FarEnd:
    """Runs a device of a judge: step() at every change of its signals and when it is due. ReadWrite comes when
    the outputs of the chip are done, and the device can still answer at the same time."""

    def __init__(self, device, signals, levels, drive):
        self.device, self.signals, self.levels, self.drive = device, signals, levels, drive
        self.over = Event()
        self.task = cocotb.start_soon(self.run())

    async def run(self):
        while not self.over.is_set():
            await ReadWrite()
            self.drive(self.device.step(ps(), self.levels()))
            waits = [self.over.wait(), *(signal.value_change for signal in self.signals)]
            if self.device.due is not None:
                waits.append(Timer(max(1, self.device.due - ps()), "ps"))
            await First(*waits)
        self.drive(None)

    async def stop(self):
        """Lets go of the wires. A rule that the device saw broken is raised here."""
        self.over.set()
        await self.task


class Wire:
    """One wire with pull-up between an output pin of the chip, the far end, and an input pin of the chip.
    What the chip hears comes `late` ps after the bus, as from a transceiver. `force` is a fault on the bus."""

    def __init__(self, dut, out_pin, in_pin, late):
        self.dut, self.bit, self.pin, self.late = dut, said(out_pin), in_pin, late
        self.other, self.force = 1, None
        self.trace = [(ps(), 1)]
        self.task = cocotb.start_soon(self.follow())

    def says(self):
        return int(self.dut.uo_out.value) >> self.bit & 1

    async def follow(self):
        while True:
            await self.dut.uo_out.value_change
            await ReadWrite()
            self.update()

    def update(self):
        level = self.says() & self.other if self.force is None else self.force
        if level != self.trace[-1][1]:
            self.trace.append((ps(), level))
            cocotb.start_soon(self.later(level))

    async def later(self, level):
        if self.late:
            await Timer(self.late, "ps")
        put(self.dut, self.pin, level)

    def drive(self, level):
        self.other = 1 if level is None else level
        self.update()

    async def fault(self, level, wait, width):
        """Holds the bus at a level, from `wait` ps on and for `width` ps."""
        await Timer(round(wait), "ps")
        self.force = level
        self.update()
        await Timer(round(width), "ps")
        self.force = None
        self.update()

    def cut(self):
        trace, self.trace = self.trace, [(ps(), self.trace[-1][1])]
        return trace


async def recorder(dut, path):
    """Lines with the time in ps and uo_out, uio_out and uio_oe, once all changes of that time are done."""
    signals = dut.uo_out, dut.uio_out, dut.uio_oe
    start, last = ps(), None
    with open(path, "w", buffering=1) as file:
        while True:
            await ReadOnly()
            state = " ".join(str(signal.value) for signal in signals)
            if state != last:
                file.write(f"{ps() - start} {state}\n")
            last = state
            await First(*(signal.value_change for signal in signals))


async def teach(dut, *lessons):
    """A chip with one program in every thread, given as (source, alphabet, names) or (source, alphabet)."""
    dut.spi.value = 0b100                       # a test that failed can leave the port of the host in the middle of a word
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    dut.ext_oe.value = 0
    LEVELS[0] = dut.__getattr__("in").value = 0x1F
    if os.environ.get("TRACE"):
        await Timer(1, "ns")
        cocotb.start_soon(recorder(dut, os.environ["TRACE"]))
    for thread, (source, alphabet, *names) in enumerate(lessons):
        await chip.write(DATA, 64 * thread, alphabet)
        size = await chip.load(thread, source, {"BASE": 64 * thread, **(names[0] if names else {})})
        dut._log.info(f"thread {thread}: a program of {size + 10} words with the loader")
    await chip.run((1 << len(lessons)) - 1)
    await Timer(30, "us")
    return chip


class Host:
    """Looks after all mailboxes at once, for tests where several threads work at the same time."""

    def __init__(self, chip, every_us):
        self.chip, self.every = chip, every_us
        self.waiting, self.got = [[] for _ in range(4)], [[] for _ in range(4)]
        self.over, self.lock = False, Lock()
        self.task = cocotb.start_soon(self.run())

    async def run(self):
        while not self.over:
            async with self.lock:
                now = await self.chip.status()
                for t in range(4):
                    if now["out"] >> t & 1:
                        self.got[t] += await self.chip.read(MAILBOX, t)
                    if self.waiting[t] and not now["in"] >> t & 1:
                        await self.chip.write(MAILBOX, t, [self.waiting[t].pop(0)])
            if not now["out"]:
                await Timer(self.every, "us")

    async def write(self, address, words):
        """Into the data memory, between two rounds of the mailboxes."""
        async with self.lock:
            await self.chip.write(DATA, address, words)

    async def read(self, address, count):
        async with self.lock:
            return await self.chip.read(DATA, address, count)

    async def stop(self):
        self.over = True
        await self.task


# ---- What the sigrok decoders have to print, see tape.py ----------------------------------------

async def slow_stop(dut, number, test, judges):
    """Like keep.stop, for slow protocols: keeps one of 60 samples. At 60 MHz the NEC decoder loses edges
    that it reads well at 1 MHz, and the tapes would be very large."""
    if number is None:
        return
    await keep.stop(dut, number, test, judges)
    Path("tapes/slow").mkdir(exist_ok=True)
    tape, note = Path(f"tapes/{number}.bin"), Path(f"tapes/{number}.json")
    whole = tape.read_bytes()
    thin = bytearray(3 * len(range(0, len(whole) // 3 * 3, 180)))
    for k in range(3):
        thin[k::3] = whole[k : len(whole) // 3 * 3 : 180]
    Path(f"tapes/slow/{number}.bin").write_bytes(thin)
    note.rename(f"tapes/slow/{number}.json")
    tape.unlink()


def mdio_tape(mdc, mdio, frames):
    """Each frame is (read, PHY, register, word), and the word is None if nobody answered."""
    expect = []
    for read, phy, reg, word in frames:
        line = f"{'READ: ' if read else 'WRITE:'} {0xFFFF if word is None else word:04X} PHYAD: {phy:02d} REGAD: {reg:02d}"
        expect += [line] if word is not None else ["TA invalid (bit2)", line + " ERROR"]
    return {"stack": [["mdio", {"mdc": keep.sent(mdc), "mdio": mdio}]], "show": "mdio=decode:frame-error", "expect": expect}


# ---- DShot600 -----------------------------------------------------------------------------------

@cocotb.test()
async def dshot600(dut):
    """Frames with random commands, one after the other and with pauses."""
    rng = draw("dshot")
    alphabet = dshot.sender(OUT)
    if WRONG:
        altered(alphabet, {52: 3 << 12})                                      # another polynomial
    chip = await teach(dut, (dshot.SENDER, alphabet))
    commands = [(0, 0), (2047, 1), (1046, 0), *((rng.randrange(2048), rng.randrange(2)) for _ in range(1 if SHORT else 40))]
    wire = Edges(dut.uo_out, said(OUT))
    assert wire.trace[0][1] == 0, "the wire does not rest low"
    for command, telemetry in commands:
        await chip.send(0, command << 1 | telemetry)
        if rng.random() < 0.3:
            await Timer(rng.randrange(1, 60), "us")
    await Timer(80, "us")
    edges = wire.cut()[1:]
    frames = [edges[k : k + 32] for k in range(0, len(edges), 32)]
    assert [dshot_judge.read(f) for f in frames] == [(c, bool(t)) for c, t in commands]
    gaps = [b[0][0] - a[-1][0] for a, b in zip(frames, frames[1:])]
    dut._log.info(f"dshot: {len(frames)} frames, the shortest pause between two is {min(gaps) / 1e6:.2f} us")


# ---- MDIO ------------------------------------------------------------------------------------------
MDC, MDIO = 2, 3


@cocotb.test()
async def mdio_controller(dut):
    """Writes and reads registers of PHYs with short and long delays. Some calls are for a PHY that is not there."""
    rng = draw("mdio")
    alphabet = mdio.controller(MDC, MDIO)
    if WRONG:
        altered(alphabet, {32 + 13: 1 << 14 | 14 << 10 | 1 << 7 | 15 << 3})     # keeps the wire after some addresses
    chip = await teach(dut, (mdio.CONTROLLER, alphabet))
    assert int(dut.uio_oe.value) >> MDC & 3 == 1, "MDC is driven at rest and MDIO is not"
    readings, count = [], 0
    clock, data = Edges(dut.bus, MDC), Edges(dut.bus, MDIO)

    def levels():
        out, oe = int(dut.uio_out.value), int(dut.uio_oe.value)
        return out >> MDC & 1, (out >> MDIO & 1 if oe >> MDIO & 1 else None)

    def drive(level):
        dut.ext_o.value = (level or 0) << MDIO
        dut.ext_oe.value = (level is not None) << MDIO

    for delay in (20_000,) if SHORT else (0, 20_000, 300_000, rng.randrange(20_000, 300_001)):
        if delay == 20_000:                 # a PHY without any delay moves in the same sample as MDC: not for a tape
            reel, readings = await keep.start(dut), []
        phy = rng.randrange(32)
        device = mdio_judge.Device(phy, {r: rng.randrange(65536) for r in range(32)}, delay=delay)
        model = dict(device.registers)
        side = FarEnd(device, (dut.uio_out, dut.uio_oe), levels, drive)
        for step in (0, 1, 3) if SHORT else range(12):                   # write, read, nobody there
            there = step % 4 != 3
            read, reg, value = (step if SHORT else rng.randrange(2)) if there else 1, rng.randrange(32), rng.randrange(65536)
            at = phy if there else (phy + rng.randrange(1, 32)) % 32
            await chip.send(0, mdio.request(read, at, reg))
            if not read:
                await chip.send(0, value)
            good = await chip.receive(0)
            want = model[reg] if read else value
            if not there:
                assert good == 0, "an answer from a PHY that is not there"
                readings.append((read, at, reg, None))
            else:
                assert good == 1, f"no answer from PHY {at}"
                got = await chip.receive(0)
                assert got == want, f"register {reg} of PHY {at}: {got:04x}, in it is {want:04x}"
                readings.append((read, at, reg, want))
                if not read:
                    model[reg] = value
            await Timer(1, "us")
            wires = clock.cut(), data.cut()
            if not there:
                assert "absent PHY" in refused(mdio_judge.read, *wires)
            else:
                assert mdio_judge.read(*wires) == ("read" if read else "write", at, reg, want)
            count += 1
        assert device.registers == model
        await side.stop()
    assert dut.clash.value == 0
    await keep.stop(dut, reel, "mdio", [mdio_tape(MDC, MDIO, readings)])
    dut._log.info(f"mdio: {count} frames, a quarter of them for a PHY that is not there")


# ---- NEC infrared ---------------------------------------------------------------------------------

def spdif_tape(channel, frames, status, first):
    """The tape begins half a unit before a block. The decoder takes the first subframe to find the speed."""
    expect = []
    for n, (left, right) in enumerate(frames):
        c = status >> n % 192 & 1
        for kind, sample in (("M" if n % 192 else "B", left), ("W", right)):
            expect += [f"Preamble {kind}", f"Audio 0x{sample:x}", f"C: {c}", f"P: {bin(sample).count('1') + c & 1}"]
    return {"stack": [["spdif", {"data": channel}]], "show": "spdif=preamble:samples:chan_stat:parity", "expect": expect[4:] + ["..."]}


def cec_tape(channel, messages):
    """Each message is (bytes that were on the wire, good). The last block of one that is not good has a NACK."""
    expect = []
    for blocks, good in messages:
        for k, byte in enumerate(blocks):
            expect += [f"0x{byte:02x}", "ACK" if good or k < len(blocks) - 1 else "NACK"]
        expect.append(":".join(f"{byte:02x}" for byte in blocks))
    return {"stack": [["cec", {"cec": channel}]], "show": "cec=bytes:ack:nack:frames:warnings", "expect": expect}


def lin_tape(channel, frames):
    """Each frame is (identifier, bytes), and all of them are right."""
    expect = []
    for identifier, data in frames:
        pid = lin_judge.pid(identifier)
        expect += ["Break condition", "Sync", f"ID: {identifier:02X} Parity: {pid >> 6} (ok)"]
        expect += [f"Data: 0x{byte:02X}" for byte in data] + [f"Checksum: 0x{lin_judge.checksum(pid, data):02X}"]
    return {"stack": [["uart", {"rx": channel, "baudrate": 19200}], ["lin", {"version": 2}]], "show": "lin", "expect": expect}


def nec_tape(channel, codes):
    """Each code is (address, command), or None for a repeat code."""
    expect = []
    for code in codes:
        if code is None:
            expect.append("Repeat code")
        else:
            a, c = code
            expect += [f"Address: 0x{a:02X}", f"Address#: 0x{a ^ 255:02X}", f"Command: 0x{c:02X}", f"Command#: 0x{c ^ 255:02X}"]
    return {"stack": [["ir_nec", {"ir": channel, "polarity": "active-high", "cd_freq": 38000}]],
            "show": "ir_nec=addr:addr-inv:cmd:cmd-inv:repeat-code:warnings", "expect": expect}


NEC_PPM, NEC_SHAKE = 30_000, 40_000_000         # 3 % is far more than a remote control needs. ps to each side


@cocotb.test()
async def nec_both(dut):
    """One sender, and three receivers with remote controls that are right, slow and fast. All at the same time."""
    rng = draw("nec")
    speaks, hears = nec.sender(OUT), [nec.receiver(IN + k) for k in range(2 if SHORT else 3)]
    if WRONG:
        altered(speaks, {48: speaks[48] * 107 // 100})                          # a carrier of 40.7 kHz
    names, receiver = {"WATCH": nec.watch()}, nec.RECEIVER
    if EARS:
        receiver = swapped(receiver, "br zero fits", "br always fits")    # does not look at the inverted bytes
    chip = await teach(dut, (nec.SENDER, speaks), *((receiver, h, names) for h in hears))
    host = Host(chip, 50)
    wire = Edges(dut.uo_out, said(OUT))
    assert wire.trace[0][1] == 0, "there is light at rest"
    reel = await keep.start(dut)

    codes = []
    for repeats in (0,) if SHORT else (1, 0):
        code = rng.randrange(256), rng.randrange(256)
        host.waiting[0] += [code[1] << 8 | code[0], repeats]
        codes += [code] + [None] * repeats

    async def remote(k, ppm):
        want = []
        kinds = ("sum", "right", "repeat", "cut", "right", "hole", "right")
        for kind in (("right",), ("cut", "repeat"))[k] if SHORT else kinds:
            address, command = rng.randrange(256), rng.randrange(256)
            edges = nec_judge.wave(address, command, kind == "repeat", False, ppm, shaker(rng, NEC_SHAKE), kind == "sum")
            if kind == "cut":
                edges = edges[: 2 * rng.randrange(1, 9 if SHORT else 33)]
            if kind == "hole":                                           # the mark of one bit is missing
                hole = 2 * rng.randrange(1, 33)
                del edges[hole : hole + 2]
            await play(edges, lambda level: put(dut, IN + k, level))
            want += {"right": [1, command << 8 | address], "repeat": [2]}.get(kind, [0])
            await Timer(rng.randrange(*((9500, 12_000) if kind == "cut" else (6000, 9000))), "us")   # 0 comes after 8.8 ms
            assert host.got[1 + k] == want, f"receiver {k}, {kind}: {host.got[1 + k]}, right is {want}"

    remotes = [cocotb.start_soon(remote(k, ppm)) for k, ppm in enumerate((0, -NEC_PPM, NEC_PPM)[: len(hears)])]
    for task in remotes:
        await task
    dut._log.info(f"nec: the receivers are done after {ps() / 1e9:.0f} ms")
    while ps() - wire.trace[-1][0] < (1e9 if SHORT else 45e9):
        await Timer(1, "ms")
    await host.stop()
    edges = wire.cut()[1:]
    starts = [0] + [k for k in range(2, len(edges), 2) if edges[k][0] - edges[k - 1][0] > 10e9] + [len(edges)]
    parts = [edges[a:b] for a, b in zip(starts, starts[1:])]
    assert [nec_judge.read(part, carrier=True) for part in parts] == codes
    for a, b in zip(parts, parts[1:]):
        assert abs(b[0][0] - a[0][0] - 110e9) < 1.1e9, "a code does not start 110 ms after the one before"
    await slow_stop(dut, reel, "nec", [nec_tape(keep.sent(OUT), codes)])


# ---- LIN ---------------------------------------------------------------------------------------------

LIN_SHAKE = 160_000                             # ps to each side: more, and the judge can refuse a right frame
LIN_LATE = 6_000_000                            # ps, the longest delay of a receiver in a LIN transceiver


async def lin_commander(dut, host):
    """The chip gives orders to a responder of the judge, which answers, stays silent, or makes mistakes."""
    rng = draw("lin commander")
    wire = Wire(dut, OUT, IN, rng.randrange(LIN_LATE + 1))
    bit, count, reel, right = lin_judge.BIT, 0, await keep.start(dut), []
    kinds = ["answer", "send"] * 4 + ["tape"] + ["sum", "answer", "silence", "send", "cut", "answer", "stop", "answer", "clash", "send", "clash", "answer"]
    if SHORT:
        kinds = ["answer", "sum"]
    for n, kind in enumerate(kinds):
        if kind == "tape":
            await Timer(2, "ms")
            await slow_stop(dut, reel, "lin", [lin_tape(keep.heard(IN), right)])
            continue
        identifier, size = rng.randrange(60), 1 if SHORT else (1, 8)[n] if n < 2 else rng.randrange(1, 9)
        data = bytes(rng.randrange(256) for _ in range(size))
        ppm = (0, -19_999, 19_999)[n % 3]
        device = lin_judge.Device(identifier, data, kind == "silence", kind == "sum", ppm, shaker(rng, LIN_SHAKE))
        begin = ps()
        if kind in ("send", "clash"):
            if kind == "clash":                                          # another node pulls for longer than a byte
                data = bytes(byte | 0x99 for byte in data)               # so that ones are pulled down for sure
            host.waiting[0] += [lin.order(identifier, size, send=True), *data]
            await until(lambda: not wire.says(), f"commander, {kind}")   # the break begins
            if kind == "clash":
                cocotb.start_soon(wire.fault(0, (37 + 10 * rng.uniform(0, size - 1)) * bit, 11 * bit))
            want = {"send": [1], "clash": [3]}[kind]
            await Timer(round((40 + 10 * (size + 1)) * bit) + 100_000_000, "ps")
        else:
            side = FarEnd(device, [dut.uo_out], wire.says, wire.drive)
            host.waiting[0].append(lin.order(identifier, size))
            want = [1, *data] if kind == "answer" else [0] if kind in ("silence", "cut") else [2]
            await until(lambda: device.due is not None, f"commander, {kind}")
            after, byte = device.due - ps(), 10 * bit / (1 + ppm / 1e6)
            if kind == "cut":
                there = rng.randrange(1, size + 1)
                cocotb.start_soon(wire.fault(1, after + byte * there, byte * (size + 1 - there)))
            if kind == "stop":
                cocotb.start_soon(wire.fault(0, after + byte * (rng.randrange(size + 1) + 0.9), byte / 10))
            await Timer(round(after + 14 * (size + 1) * bit) + 500_000_000, "ps")
            await side.stop()
        got, host.got[0] = host.got[0], []
        assert got == want, f"commander, {kind}: {got}, right is {want}"
        trace = wire.cut()
        if kind in ("answer", "send"):
            assert lin_judge.read(trace) == (identifier, data)
            right.append((identifier, data))
        elif kind == "silence":
            assert lin_judge.read(trace, header=True) == (identifier, None)
        else:
            dut._log.info(f"lin: {kind} after {(ps() - begin) / 1e9:.1f} ms, the judge says: {refused(lin_judge.read, trace)}")
        count += 1
    dut._log.info(f"lin: the commander gave {count} orders until {ps() / 1e9:.0f} ms")


async def lin_responder(dut, host, give, take, size):
    """The judge gives orders, also wrong ones, and the chip answers or takes what comes."""
    rng = draw("lin responder")
    wire = Wire(dut, OUT + 1, IN + 1, rng.randrange(LIN_LATE + 1))
    count = 0
    kinds = ["take", "give"] * 3 + ["sum", "take", "cut", "give", "stop", "take", "parity", "give", "sync", "take"]
    kinds += ["other", "give", "clash", "take", "break", "give", "break", "take", "header", "take"]
    if SHORT:
        kinds = ["give", "sum"]
    for n, kind in enumerate(kinds):
        ppm, most = rng.choice(((0, LIN_SHAKE), (-4600, LIN_SHAKE), (4600, LIN_SHAKE), (-4999, 0), (4999, 0)))
        reply = rng.choice((0, -19_999, 19_999))
        bit = lin_judge.BIT / (1 + ppm / 1e6)
        data = bytes(rng.randrange(256) for _ in range(size))
        shake = shaker(rng, most)
        want, pause = [], 100 if SHORT else rng.randrange(100, 2000)
        if kind in ("give", "clash"):
            if kind == "clash" or not SHORT and rng.random() < 0.7:                    # new bytes, in another place
                own = [rng.randrange(256) | (0x99 if kind == "clash" else 0) for _ in range(rng.randrange(1, 9))]
                place = 640 + 16 * rng.randrange(8)
                await host.write(place, [len(own), *own])
                host.waiting[1].append(place)
                lin_responder.own = own
                await Timer(200, "us")
            own = lin_responder.own
            edges = lin_judge.wave(give, None, ppm, shake)
            pause += round(12 * (len(own) + 1) * bit / 1e6)
            if kind == "clash":
                want = [3]
                cocotb.start_soon(wire.fault(0, (38 + 10 * rng.uniform(0, len(own) - 1)) * bit, 11 * bit))
        elif kind in ("parity", "sync"):
            wrong = [0x55, lin_judge.pid(take) ^ 1 << rng.choice((6, 7))] if kind == "parity" else [0x54, lin_judge.pid(take)]
            edges = [(0, 0), (round(14 * bit), 1)] + lin_judge.serial(wrong, 16 * bit, bit, shake)
            edges += lin_judge.answer(take, data, 37 * bit, bit, shake, False)
        else:
            identifier = take if kind != "other" else rng.choice([i for i in range(60) if i not in (give, take)])
            edges = lin_judge.wave(identifier, data, ppm, shake, kind == "sum", reply)
            byte = 10 * bit / (1 + reply / 1e6)
            if kind in ("take", "sum"):
                want = [1, *data] if kind == "take" else [2]
            if kind in ("cut", "break"):
                end = 37 * bit + byte * rng.randrange(1, size + 1) - bit / 2
                edges = [e for e in edges if e[0] < end]
                want = [0]
                pause = 12_000 if kind == "cut" else 0                   # or the next break comes at once
            if kind == "stop":
                cocotb.start_soon(wire.fault(0, 37 * bit + byte * (rng.randrange(size + 1) + 0.9), byte / 10))
                want = [2]
            if kind == "header":
                edges = [e for e in edges if e[0] < 25 * bit]            # nothing after the sync byte
        await play(edges, wire.drive)
        await Timer(round(bit) + 100_000_000 + pause * 1_000_000, "ps")
        if kind == "break":                                              # the next break comes in the middle
            wire.cut()
            continue
        got, host.got[1] = host.got[1], []
        if kinds[n - 1] == "break":
            assert got.pop(0) in (0, 2), "a frame that was cut by a break"
        assert got == want, f"responder, {kind}: {got}, right is {want}"
        trace = wire.cut()
        if kind in ("take", "other"):
            assert lin_judge.read(trace) == (identifier, data)
        elif kind == "give":
            assert lin_judge.read(trace) == (give, bytes(own))
        else:
            dut._log.info(f"lin: {kind}, the judge says: {refused(lin_judge.read, trace)}")
        count += 1
    dut._log.info(f"lin: the responder heard {count} headers until {ps() / 1e9:.0f} ms")


@cocotb.test()
async def lin_both(dut):
    """A commander and a responder on two buses at the same time. The far ends are the judge."""
    rng = draw("lin")
    give, take, *_ = rng.sample(range(60), 2)
    size = 1 if SHORT else rng.randrange(1, 9)
    commander, responder = lin.COMMANDER, lin.RESPONDER
    if WRONG:
        commander = swapped(commander, "xor r0 r2       ; which is inverted", "or r0 r2") # wrong parity for some identifiers
    if EARS:
        responder = swapped(responder, "shr r0 8\n        ldih r3 0", "ldi r0 0\n        ldih r3 0")  # drops carries
    more = {"GIVE": lin_judge.pid(give), "TAKE": lin_judge.pid(take), "COUNT": size}
    chip = await teach(
        dut, (commander, lin.bus(OUT, IN), lin.names(512)), (responder, lin.bus(OUT + 1, IN + 1), lin.names(528, **more))
    )
    lin_responder.own = [0x4F] if SHORT else [0x4F, 0x21]
    await chip.write(DATA, 640, [len(lin_responder.own), *lin_responder.own])
    host = Host(chip, 20)
    host.waiting[1].append(640)
    await Timer(100 if SHORT else 1000, "us")
    tasks = [cocotb.start_soon(lin_commander(dut, host)), cocotb.start_soon(lin_responder(dut, host, give, take, size))]
    for task in tasks:
        await task
    await host.stop()


# ---- S/PDIF -------------------------------------------------------------------------------------------
RING, HALF = 512, 256
START = 24                                      # frames that the receiver may need to find the preambles, half a ms


def spdif_status(rng):
    """Random channel status, but consumer, no compressed sound, and 48 kHz."""
    return rng.getrandbits(192) & ~(3 | 0xBF << 24) | 2 << 24


@cocotb.test()
async def spdif_sender(dut):
    """More than two blocks of random sound and channel status. The test fills the ring behind the chip."""
    rng = draw("spdif sender")
    alphabet, status = spdif.sender(OUT), spdif_status(rng)
    if WRONG:
        altered(alphabet, {33: alphabet[32]})                                      # the level before is not looked at
    chip = await teach(dut, (spdif.SENDER, alphabet, {"STATUS": 128}))
    frames = [(rng.getrandbits(24), rng.getrandbits(24)) for _ in range(12 if SHORT else rng.randrange(400, 512))]
    words = [w for left, right in frames for w in (left & 0xFFFF, left >> 16, right & 0xFFFF, right >> 16)]
    words += [0] * (12 if SHORT else -len(words) % HALF + 2 * HALF)      # the chip says some frames more than are looked at
    await chip.write(DATA, 128, [status >> 16 * k & 0xFFFF for k in range(12)])
    await chip.write(DATA, RING, words[: 2 * HALF])
    wire = Edges(dut.uo_out, said(OUT))
    assert wire.trace[0][1] == 0, "the wire does not rest low"
    host = Host(chip, 20)
    host.waiting[0].append(0)
    unit = 16_668 * 65_536 / alphabet[48]
    reel, given = None, 2
    await until(lambda: len(wire.trace) > 1, "sender", 10)
    start = wire.trace[1][0]
    second = start + (192 * 128 - 0.5) * unit                            # the next block
    while (len(wire.trace) == 1) or ps() < start + (len(frames) * 128 + 2) * unit:
        if keep.ON and reel is None and second - ps() < 20_000_000:
            await Timer(round(second - ps()), "ps")
            reel = await keep.start(dut)
        await Timer(5, "us")
        for half in host.got[0]:
            assert half == given % 2, "the halves of the ring do not take turns"
            if given * HALF < len(words):
                await host.write(RING + HALF * half, words[given * HALF : (given + 1) * HALF])
            given += 1
        host.got[0] = []
    await host.stop()
    if reel:
        await keep.stop(dut, reel, "spdif", [spdif_tape(keep.sent(OUT), frames[192:-1], status, 192)])
    edges = wire.cut()[1:]
    end = start + (len(frames) * 128 - 0.5) * unit
    assert edges and edges[-1][0] > end, f"the signal stops {(end - (edges[-1][0] if edges else start)) / 1e6:.1f} us before its end"
    last = min(k for k, (t, _) in enumerate(edges) if t > end)
    assert spdif_judge.read(edges[: last + 1], (status, status)) == frames
    dut._log.info(f"spdif: the judge read {len(frames)} frames, {(edges[last][0] - start) / 1e6:.0f} us")


@cocotb.test()
async def spdif_receiver(dut):
    """Signals of both polarities, with clocks at both ends of the tolerance and edges that shake, and wrong ones."""
    rng = draw("spdif receiver")
    alphabets = [spdif.receiver(IN, inverted) for inverted in (False, True)]
    if WRONG or EARS:
        for alphabet in alphabets:
            altered(alphabet, {33: alphabet[32]})                         # the level before is not looked at
    chip = await teach(dut, (spdif.RECEIVER, alphabets[0], {"STATE": 128}))
    await chip.write(DATA, 64, alphabets[1])
    host = Host(chip, 20)
    status = spdif_status(rng), spdif_status(rng)
    kinds = [("right", 0, 0, 0), ("right", -1000, 20_000, 1), ("right", 1000, 20_000, 0), ("parity", 0, 20_000, 1), ("hole", 1000, 20_000, 1),
             ("cut", -1000, 20_000, 0), ("right", rng.randrange(-1000, 1001), 20_000, 0)]
    kinds += [("start", rng.randrange(-1000, 1001), 20_000, rng.randrange(2)) for _ in range(12)]
    if SHORT:                                                            # one signal, right before and after the fault
        kinds = [("parity", rng.randrange(-1000, 1001), 20_000, rng.randrange(2))]
    signals, got, read, over = [], [], 0, []

    async def collect():
        nonlocal read
        while host.got[0]:
            half = host.got[0].pop(0)
            assert half == read % 2, "the halves of the ring do not take turns"
            got.extend(await host.read(RING + HALF * half, HALF))
            read += 1

    async def reader():
        while not over:
            await collect()
            await Timer(20, "us")

    task = cocotb.start_soon(reader())
    for kind, ppm, most, invert in kinds:
        frames = [(rng.getrandbits(24), rng.getrandbits(24)) for _ in range(rng.randrange(200, 260))]
        frames = frames[:40] if kind == "start" else frames[:48] if SHORT else frames
        spoil = rng.randrange(*((36, 42) if SHORT else (60, 300))) if kind == "parity" else None
        edges = spdif_judge.wave(frames, status, ppm, shaker(rng, most), invert, spoil)
        if kind in ("right", "start"):
            assert spdif_judge.read(edges, status) == frames
        else:
            if kind == "hole":
                spoil = rng.randrange(60, 300)
                at = min(k for k, (t, _) in enumerate(edges) if t > spdif_judge.UI * 64 * (spoil + 0.2))
                spoil = int(edges[at][0] / spdif_judge.UI * (1 + ppm / 1e6) / 64)
                del edges[at : at + 2]
            if kind == "cut":
                frames = frames[: rng.randrange(60, 150)]
                spoil = 2 * len(frames) - 1
                end = spdif_judge.UI * (128 * len(frames) - rng.randrange(8, 40))
                edges = [e for e in edges if e[0] < end]
            refused(spdif_judge.read, edges, status)
        signals.append((kind, frames, spoil))
        await play(edges, lambda level: put(dut, IN, level))
        await Timer(rng.randrange(20, 300), "us")
    await Timer(100, "us")
    over.append(True)
    await task
    await collect()
    pointer = (await host.read(128, 1))[0]                               # where the last signal was lost
    rest = pointer - RING - HALF * (read % 2)
    assert 0 <= rest < HALF, "the pointer is not in the half that is being filled"
    got += await host.read(RING + HALF * (read % 2), rest)
    await host.stop()

    # Runs of frames between gaps. Each one has to be a part of one signal, in the same order.
    runs = [[]]
    for left_low, left_high, right_low, right_high in zip(got[::4], got[1::4], got[2::4], got[3::4]):
        if left_high & 0x2000:
            runs.append([])
        else:
            runs[-1].append((left_low, left_high, right_low, right_high))
    where, lost = 0, []
    heard = {k: [] for k in range(len(signals))}
    for run in filter(None, runs):
        plain = [(a | (b & 255) << 16, c | (d & 255) << 16) for a, b, c, d in run]
        found = [(s, f) for s in range(where, len(signals)) for f in range(len(signals[s][1])) if signals[s][1][f] == plain[0]]
        assert found, "a frame that nobody sent"
        where, first = found[0]
        kind, frames, spoil = signals[where]
        assert frames[first : first + len(plain)] == plain, f"wrong frames from a signal with a {kind}"
        heard[where] += range(first, first + len(plain))
        for n, words in enumerate(run, first):
            for channel, high in enumerate((words[1], words[3])):
                sample = plain[n - first][channel]
                c = status[channel] >> n % 192 & 1
                parity = bin(sample).count("1") + c & 1
                want = parity << 11 | c << 10 | sample >> 16 | (channel and n % 192 == 191) << 14
                assert high == want, f"flags of frame {n}, channel {channel}: {high:04x}, right is {want:04x}"
    for k, (kind, frames, spoil) in enumerate(signals):
        missing = [n for n in range(len(frames)) if n not in heard[k]]
        lost.append(len(missing))
        late = [n for n in missing[:-1] if n >= START]
        assert missing[-1] == len(frames) - 1 or kind == "cut", "the last frame is not followed by a preamble, how was it checked?"
        if kind in ("right", "start"):
            assert not late, f"lost frames {late} of a right signal"
        else:
            assert set(late) <= set(range(spoil // 2, spoil // 2 + START)), f"lost frames {late}, the fault is in {spoil // 2}"
            assert spoil // 2 in missing, f"a frame with a {kind} was delivered"
            assert not SHORT or min(heard[k]) < spoil // 2 < max(heard[k]), "nothing was heard before or after the fault"
    dut._log.info(f"spdif: {len(got) // 4} frames in the ring. Of the signals were lost, at the start or at a fault: {lost}")


# ---- HDMI-CEC ------------------------------------------------------------------------------------------
BOX = 512                                       # and 48 words for every node
CEC_PPM, CEC_SHAKE = 35_000, 10_000_000         # with more the judge can refuse a right start bit


class CecBus:
    """The wire of one node, with everybody else on it."""
    pulls = 0

    def __init__(self, dut, thread, own):
        self.dut, self.thread, self.pin, self.box, self.own = dut, thread, 2 + thread, BOX + 48 * thread, own
        self.wire, self.chip = Edges(dut.bus, self.pin), Pulls(dut, self.pin)

    def drive(self, level):
        CecBus.pulls = CecBus.pulls & ~(1 << self.pin) | (level == 0) << self.pin
        self.dut.ext_o.value = 0
        self.dut.ext_oe.value = CecBus.pulls

    def cut(self):
        return self.wire.cut()[1:], self.chip.cut()[1:]

    async def falls(self, count):
        """Until the chip has pulled so many times since the last cut."""
        await until(lambda: sum(level == 0 for _, level in self.chip.trace[1:]) >= count, "speaker", 1, 2000)


CEC_MISTAKES = {                                # name in more_a_mistakes.py: what changes in the program
    "yes": [("say 0 0 0", "say 0 0 1")],                                 # a start bit that is too short
    "ears": [("br nonzero idle         ; not for this node", "")],       # answers for every address
    "deaf": [("bnl 0 refuse", ""), ("wide:   bl 0 refuse", "wide:")],
    "quits": [("br zero done", "jmp done")],
    "start-short": [("br negative idle        ; too short", "")],
    "start-long": [("jmp idle                ; too long", "")],
    "bit-shape": [("br bad idle             ; the message was cut", "")],
    "bit-watch": [("timer set r0 watch", "timer set r0")],
    "ack-missing": [("br negative idle        ; the bit did not come", "")],
    "ack-watch": [("timer set r1 watch", "timer set r1")],
    "all-missing": [("all:    read 1\n        getl r0 pop\n        br bad idle", "all:    read 1\n        getl r0 pop")],
    "all-rejected": [("bnl 7 idle              ; somebody rejected it", "")],
    "too-many": [("br zero idle            ; more than 16 blocks", "")],
}  # fmt: skip


async def cec_nodes(dut, owns):
    CecBus.pulls = 0
    source = cec.NODE
    for old, new in CEC_MISTAKES.get(MISTAKE, ()):
        source = swapped(source, old, new)
    chip = await teach(dut, *((source, cec.node(2 + t), cec.names(2 + t, BOX + 48 * t)) for t in range(len(owns))))
    for t, own in enumerate(owns):
        await chip.write(DATA, BOX + 48 * t + 32, [own])
    return Host(chip, 100), [CecBus(dut, t, own) for t, own in enumerate(owns)]


def cec_bytes(rng, first, blocks):
    return bytes([first, *(rng.randrange(256) for _ in range(blocks - 1))])


def cec_endless(message, ppm, jitter):
    """17 blocks, which the standard and the judge do not know: 16 from the judge without the end, and one more."""
    most = cec_judge.wave(message[:16], False, ppm, jitter)
    zero, one = (width * 1_000_000 / (1 + ppm / 1e6) for width in (1500, 600))
    most[-3] = (most[-3][0] + round(zero - one), 1)                      # the end of message bit of block 16
    more = cec_judge.wave(message[15:], False, ppm, jitter)[2 + 20 :]
    return most + [(most[-2][0] + t - more[0][0] + round(2_400_000_000 / (1 + ppm / 1e6)), level) for t, level in more]


async def cec_listens(host, bus, kinds, rng, sizes=(1, 2, 3)):
    """Goes on after a fault, so that the log shows each kind of message that finds a mistake."""
    faults = []
    for n, kind in enumerate(kinds):
        me, other = bus.own, rng.choice([a for a in range(15) if a != bus.own])
        to = {"all": 15, "rejected": 15, "silent all": 15, "other": rng.choice([a for a in range(15) if a not in (me, other)])}.get(kind, me)
        late = kind.startswith("late")                                   # the fault is in block two of three. In the first
        message = cec_bytes(rng, other << 4 | to, 3 if late else 17 if kind == "endless" else 1 if n and kinds[n - 1] == "endless" else rng.choice(sizes))
        ppm, shake = rng.choice((0, -CEC_PPM, CEC_PPM)), shaker(rng, CEC_SHAKE)
        if kind in ("short", "held"):                                    # only the start bit is wrong. The gap after it
            ppm = max(ppm, 0) if kind == "short" else min(ppm, 0)        # would be too long as well with a slow clock,
                                                                         # and hard to see with a fast one
        edges = cec_endless(message, ppm, shake) if kind == "endless" else cec_judge.wave(message, kind == "rejected", ppm, shake)
        pulse = rng.randrange(1, len(edges) // 2 - 1)                    # any but the start and the last acknowledge
        if late:                                                         # block it can hide behind a wrong address
            pulse = 10 + rng.randrange(1, 9)
        if kind == "cut":
            edges = edges[: 2 * (rng.randrange(1, 4) if SHORT else pulse) + 2]
        if kind in ("silent", "silent all"):                                         # the bit for the acknowledge does not come
            edges = edges[:-2]
        if kind == "middle":                                             # low for neither a zero nor a one
            pulse -= pulse % 10 == 0                                     # in an acknowledge the chip pulls as well
            edges[2 * pulse + 1] = (edges[2 * pulse][0] + 1_050_000_000, 1)
        if kind.endswith("hole"):
            del edges[2 * pulse : 2 * pulse + 2]
        if kind.endswith("long"):                                        # two bits melt together
            del edges[2 * pulse + 1 : 2 * pulse + 3]
        if kind in ("short", "held"):                                    # the start bit has a wrong length
            edges[1] = (3_200_000_000 if kind == "short" else 4_100_000_000, 1)
        if kind == "spike":                                              # a pulse on the quiet wire, not longer than a tick
            await play([(0, 0), (rng.randrange(1, 100) * 1_000_000, 1)], bus.drive)
            await Timer(20, "ms")
            bus.cut()
        await play(edges, bus.drive)
        await Timer(rng.randrange(*((3500, 4000) if SHORT else (8000, 12_000))), "us")
        got, host.got[bus.thread] = host.got[bus.thread], []
        want = [len(message), *message] if kind in ("mine", "all", "spike") else []
        wire, chip = bus.cut()
        try:
            assert got == want, f"{got}, right is {want}, wire {wire}, chip {chip}"
            if kind in ("mine", "all", "other", "spike"):
                assert cec_judge.read(wire, chip) == (message, [int(kind in ("all", "other"))] * len(message))
            elif kind == "silent":
                assert len(chip) == 2 * len(message) - 2, "an acknowledge without its bit"
        except (AssertionError, Wrong) as fault:
            faults.append(f"{kind} (message {n}{', after ' + kinds[n - 1] if n else ''}): {fault}")
            bus.dut._log.info(f"cec: node {bus.thread} caught by {faults[-1][:110]}")
    assert not faults, f"listener, {len(faults)} of {len(kinds)} messages, the first is {faults[0]}"


async def cec_speaks(host, bus, kinds, rng, sizes=(1, 2, 3)):
    """Returns what was on the wire, for the tape."""
    story, dut = [], bus.dut

    async def answer():
        await until(lambda: host.got[bus.thread], "speaker", 100, 2000)
        await Timer(3, "ms")                                             # the last bit ends
        got, host.got[bus.thread] = host.got[bus.thread], []
        return got

    for kind in kinds:
        me, other = bus.own, rng.choice([a for a in range(15) if a != bus.own])
        size = max(rng.choice(sizes), 1 + (kind == "nobody"))            # with two blocks or more it has to stop
        message = cec_bytes(rng, me << 4 | (15 if kind in ("all", "rejected") else other), size)
        # how many blocks the chip will say, and the acknowledge bits after them
        said, acks = {"one": (size, [0] * size), "all": (size, [1] * size)}.get(kind, (1, [1]))
        side = FarEnd(cec_judge.Device(other), [dut.uio_oe, dut.uio_out], bus.chip.level, bus.drive) if kind == "one" else None
        if kind == "busy":                                               # the wire is in use when the host asks
            to = rng.choice([me, 15, rng.choice([a for a in range(15) if a not in (me, other)])])
            first = cec_bytes(rng, other << 4 | to, 1)
            cocotb.start_soon(play(cec_judge.wave(first), bus.drive))
            await Timer(rng.randrange(1000, 25_000), "us")
        await host.write(bus.box + 16, message)
        host.waiting[bus.thread].append(size)
        if kind == "busy":
            await bus.falls(1 + (to == me))
            await Timer(1, "us")                                         # the recorder of the wire has seen it too
            *wire, (fell, _) = bus.cut()[0]
            assert cec_judge.read(wire) == (first, [int(to != me)])
            assert host.got[bus.thread] == ([1, *first] if to in (me, 15) else [])
            host.got[bus.thread].clear()
            story.append((first, to in (me, 15)))
            assert fell - wire[-2][0] >= 6 * 2.4e9, "the chip did not wait until the bus was free"
            bus.wire.trace = [(fell - 1, 1), (fell, 0)]
        if kind == "rejected":                                           # somebody pulls in the bit after a block
            said = rng.randrange(1, size + 1)
            acks = [1] * (said - 1) + [0]
            await bus.falls(10 * said + 1)
            await Timer(100, "us")
            bus.drive(0)
            await Timer(1400, "us")
            bus.drive(1)
        if kind in ("beaten", "beaten by all"):                          # a node with a smaller address, at the same time
            winner = cec_bytes(rng, rng.randrange(me) << 4 | (me if kind == "beaten" else 15), size)
            await bus.falls(1)
            await Timer(rng.randrange(1, 50), "us")
            await play(cec_judge.wave(winner), bus.drive)
        got = await answer()
        if side:
            await side.stop()
        wire = bus.cut()[0]
        if kind in ("beaten", "beaten by all"):
            want = [0x102, size, *winner]                                # it lost, and it heard the message of the winner
            assert got == want, f"speaker, {kind}: {got}, right is {want}"
            assert cec_judge.read(wire) == (winner, [int(kind != "beaten")] * size)
            story.append((winner, True))
            continue
        good, reading = kind in ("one", "all"), cec_judge.read(wire)     # refuses a message that ends without a reason
        assert reading == (message[:said], acks), f"speaker, {kind}: {reading}, right is {message[:said]}, {acks}"
        assert reading.cut == (said < size), "the end of message bit is wrong"
        assert got == [0x101 if good else 0x100], f"speaker, {kind}: {got}"
        story.append((message[:said], good))
    return story


async def cec_test(dut, kinds, sizes=(1, 2, 3)):
    """A node for every entry of kinds, and all of them work at the same time."""
    rng = draw(f"cec {[(who.__name__, rest) for who, rest in kinds]}")
    owns = [rng.randrange(2, 15) for _ in kinds]
    host, buses = await cec_nodes(dut, owns)
    reel = await keep.start(dut) if kinds[0][0] is cec_speaks else None
    await Timer(1, "ms")
    stories, faults = [None] * len(kinds), []

    async def node(k, who, rest, own):
        try:
            stories[k] = await who(host, buses[k], rest, own, sizes)
        except (AssertionError, Wrong) as fault:                         # the other nodes go on
            dut._log.info(f"cec: node {k} has found: {str(fault)[:110]}")
            faults.append(fault)

    tasks = [cocotb.start_soon(node(k, who, rest, random.Random(rng.random()))) for k, (who, rest) in enumerate(kinds)]
    for task in tasks:
        await task
    await host.stop()
    if faults:
        raise faults[0]
    if reel:
        await Timer(8, "ms")                                             # sigrok wants to see a quiet wire at the end
        await slow_stop(dut, reel, "cec", [cec_tape(bus.pin, story) for bus, story in zip(buses, stories) if story])
    dut._log.info(f"cec: {sum(len(rest) for _, rest in kinds)} messages on {len(kinds)} buses until {ps() / 1e9:.0f} ms")


@cocotb.test()
async def cec_initiator(dut):
    """The chip sends to a follower, to nobody, to all, to a bus in use, and against a node that wins."""
    if SHORT:                                                            # as long as the listener needs for a cut and a right one
        return await cec_test(dut, [(cec_speaks, ["one"]), (cec_speaks, ["nobody"]), (cec_listens, ["cut", "mine"])], (1,))
    await cec_test(dut, [
        (cec_speaks, ["one", "nobody", "beaten", "one"]),
        (cec_speaks, ["all", "rejected", "all", "one"]),
        (cec_speaks, ["beaten by all", "busy", "one"]),
    ])  # fmt: skip


@cocotb.test(skip=SHORT)
async def cec_follower(dut):
    """The chip hears messages for itself, for others and for all, and some that are cut."""
    await cec_test(dut, [
        (cec_listens, ["cut", "mine", "other", "mine"]),
        (cec_listens, ["mine", "all", "rejected", "mine"]),
        (cec_listens, ["silent", "mine", "cut", "all", "silent all", "mine"]),
    ])  # fmt: skip


@cocotb.test(skip=SHORT)
async def cec_damaged(dut):
    """The chip hears messages with a pulse that is wrong, and a right one after each."""
    await cec_test(dut, [
        (cec_listens, ["middle", "mine", "short", "mine", "late long", "mine"]),
        (cec_listens, ["hole", "all", "held", "mine"]),
        (cec_listens, ["long", "mine", "spike", "mine", "late hole", "mine"]),
    ])  # fmt: skip


@cocotb.test(skip=SHORT)
async def cec_longest(dut):
    """Messages of 16 blocks, one in each direction, and one with 17 that has to be ignored."""
    await cec_test(dut, [(cec_speaks, ["one"]), (cec_listens, ["mine"]), (cec_listens, ["endless", "mine"])], (16,))
