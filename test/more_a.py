# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Six more protocols (tools/more/), each against a judge that another author wrote from the standard only
(test/more/*_judge.py). Through the pins, so it also runs on the gates. tools/more_a.sh runs it.

    SEED    any text. It changes all contents, clock errors and edges.
    WRONG   yes: every program or alphabet gets a small mistake, so every test has to fail."""

import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import Event, First, Timer
from cocotb.utils import get_sim_time

for folder in ("tools/more", "test/more"):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / folder))
from chip import DATA  # noqa: E402
from test import power_up  # noqa: E402
import tape as keep  # noqa: E402
from standards import Wrong  # noqa: E402
import dshot  # noqa: E402
import dshot_judge  # noqa: E402
import mdio  # noqa: E402
import mdio_judge  # noqa: E402

SEED = os.environ.get("SEED", "letterpress")
WRONG = os.environ.get("WRONG") == "yes"
OUT, IN = 8, 8                                  # P8 is bit 2 of uo_out, and its input is bit 0 of `in`


def ps():
    return round(get_sim_time("ps"))


def draw(name):
    return random.Random(f"{SEED} {name}")


def shaker(rng, most):
    return lambda: rng.uniform(-most, most)


class Edges:
    """What one wire does, as [(ps, level), ...]. The first entry is its level now."""

    def __init__(self, signal, bit):
        self.signal, self.bit = signal, bit
        self.trace = [(ps(), int(signal.value) >> bit & 1)]
        self.task = cocotb.start_soon(self.record())

    async def record(self):
        while True:
            await self.signal.value_change
            now, level = ps(), int(self.signal.value) >> self.bit & 1
            if level != self.trace[-1][1]:
                if now == self.trace[-1][0] and len(self.trace) > 1:
                    self.trace.pop()            # two steps of the simulator in one instant
                else:
                    self.trace.append((now, level))

    def cut(self):
        """The edges so far. The next ones go into a new trace."""
        trace, self.trace = self.trace, [(ps(), self.trace[-1][1])]
        return trace


def said(pin):
    """Where the output of a pin is, for Edges."""
    return pin - 6


def put(dut, pin, level):
    """The far end drives an input pin, P8 to P12."""
    now = int(dut.__getattr__("in").value)
    dut.__getattr__("in").value = now & ~(1 << pin - 8) | level << pin - 8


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
            await Timer(wait, "ps")
        drive(level)


class FarEnd:
    """Runs a device of a judge: step() at every change of its signals and when it is due."""

    def __init__(self, device, signals, levels, drive):
        self.device, self.signals, self.levels, self.drive = device, signals, levels, drive
        self.over = Event()
        self.task = cocotb.start_soon(self.run())

    async def run(self):
        while not self.over.is_set():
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


async def teach(dut, source, alphabet, names=None):
    """A chip with one program in thread 0 and its alphabet at the start of the data memory."""
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    dut.ext_oe.value = 0
    dut.__getattr__("in").value = 0x1F
    await chip.write(DATA, 0, alphabet)
    size = await chip.load(0, source, {"BASE": 0, **(names or {})})
    await chip.run(1)
    await Timer(30, "us")
    dut._log.info(f"a program of {size + 10} words with the loader")
    return chip


# ---- What the sigrok decoders have to print, see tape.py ----------------------------------------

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
        alphabet[52] = 3 << 12                                           # another polynomial
    chip = await teach(dut, dshot.SENDER, alphabet)
    commands = [(0, 0), (2047, 1), (1046, 0), *((rng.randrange(2048), rng.randrange(2)) for _ in range(40))]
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
        alphabet[32 + 13] = 1 << 14 | 14 << 10 | 1 << 7 | 15 << 3        # keeps the wire after some addresses
    chip = await teach(dut, mdio.CONTROLLER, alphabet)
    assert int(dut.uio_oe.value) >> MDC & 3 == 1, "MDC is driven at rest and MDIO is not"
    readings, count = [], 0
    clock, data = Edges(dut.bus, MDC), Edges(dut.bus, MDIO)

    def levels():
        out, oe = int(dut.uio_out.value), int(dut.uio_oe.value)
        return out >> MDC & 1, (out >> MDIO & 1 if oe >> MDIO & 1 else None)

    def drive(level):
        dut.ext_o.value = (level or 0) << MDIO
        dut.ext_oe.value = (level is not None) << MDIO

    for delay in (0, 20_000, 300_000, rng.randrange(20_000, 300_001)):
        if delay == 20_000:                 # a PHY without any delay moves in the same sample as MDC: not for a tape
            reel, readings = await keep.start(dut), []
        phy = rng.randrange(32)
        device = mdio_judge.Device(phy, {r: rng.randrange(65536) for r in range(32)}, delay=delay)
        model = dict(device.registers)
        side = FarEnd(device, (dut.uio_out, dut.uio_oe), levels, drive)
        for step in range(12):
            there = step % 4 != 3
            read, reg, value = rng.randrange(2) if there else 1, rng.randrange(32), rng.randrange(65536)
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
