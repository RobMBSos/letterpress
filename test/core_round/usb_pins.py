# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Pin adapter for the crossed low-speed tests. Times in ns except integer simulator ps."""

import json
import os
from collections import deque
from pathlib import Path
from random import Random

import cocotb
from cocotb.triggers import Event, First, ReadOnly, Timer
from cocotb.utils import get_sim_time

from chip import DATA, GATES
from test import power_up
from core import usb
from core_round import usb_model as m

SEED = os.getenv("CORE_SEED", "core-1")
BROKEN = os.getenv("BROKEN") == "yes"
SHORT = GATES or os.getenv("SHORT") == "yes"
BLOCK = 64
MS = 1_000_000
TAPE = os.getenv("USB_TAPES")


def now():
    return get_sim_time("ps") / 1000


async def wait(ns):
    if round(ns * 1000) > 0:
        await Timer(round(ns * 1000), "ps")


def expect(got, wanted, label):
    if got != wanted:
        raise AssertionError(f"{label} wanted {wanted!r}, got {got!r} at {now():.3f} ns")


def record(name, source, edges, raw):
    if TAPE:
        with Path(TAPE).open("a") as out:
            line = [name, source, edges, raw.hex() if isinstance(raw, bytes) else raw]
            out.write(json.dumps(line) + "\n")


class Bus:
    """D+ on P1 and D- on P0 so the model's J and K are the resolved bus levels."""

    def __init__(self, dut, chip, host, name):
        self.dut, self.chip, self.host, self.name = dut, chip, host, name
        self.rng = Random(SEED)
        self.ready = Event()
        self.pending = deque()
        self.last = self.active = None
        self.answers = []
        self.rate = self.jitter = 0
        self.frames = []
        self.traffic = []

    async def watch(self):
        dut = self.dut
        previous = None
        while True:
            await ReadOnly()
            oe = int(dut.uio_oe.value) & 3
            peer = int(dut.ext_oe.value) & 3
            level = int(dut.bus.value) & 3
            m.require(oe in (0, 3), f"partial drive {oe} at {now()}")
            m.require(not (peer and oe), f"both drivers active at {now()}")
            if not oe and not peer:
                expect(level, m.J, "released bus")
            if oe:
                if self.active is None:
                    self.active = []
                if previous != level and (self.active or level != m.J):
                    self.active.append((now(), level))
                previous = level
            elif self.active is not None:
                edges = self.active
                self.active = previous = None
                m.require(edges, "drove idle without a packet")
                edges.append((now(), None))
                self.pending.append(edges)
                self.ready.set()
            await First(dut.bus.value_change, dut.uio_oe.value_change, dut.ext_oe.value_change)

    async def quiet(self, ns):
        await wait(ns)
        m.require(not self.pending and self.active is None,
                  f"unexpected chip drive at {now()}, packets {list(self.pending)[:1]}")

    async def drive(self, edges):
        samples = []
        for t, state in edges:
            await wait(t - now())
            if state is not None:
                self.dut.ext_o.value = state
            self.dut.ext_oe.value = 0 if state is None else 3
            await ReadOnly()
            expect(int(self.dut.bus.value) & 3, m.J if state is None else state, "peer pin level")
            samples.append((now(), state))
            await wait(.001)
        return samples

    async def send(self, raw, delay=3, stuff=True, damaged=False, se0=None):
        """Generate each transition from a common epoch, without cumulative rounding."""
        start = max(now(), self.last[-2][0] + delay * m.BIT) if self.last else now()
        edges = m.wave(raw, start, m.BIT / (1 + self.rate), se0=se0, stuff=stuff)
        if self.jitter:
            # Alternate extremes on successive transitions. Keep EOP unperturbed.
            edges = [(t + (self.jitter if i % 2 else -self.jitter), v)
                     if 0 < i < len(edges)-3 else (t, v) for i, (t, v) in enumerate(edges)]
        self.last = await self.drive(edges)
        source = "stress" if abs(self.rate) > (.015 if self.host else .0005) else "peer"
        record(self.name, "fault" if damaged or not stuff else source, self.last, raw)

    async def take(self, limit, answer=False):
        if not self.pending:
            self.ready.clear()
            await First(self.ready.wait(), Timer(round(limit * 1000), "ps"))
            await wait(.001)
        m.require(self.pending, f"{self.name} no complete packet in {limit} ns, active={self.active}")
        edges = self.pending.popleft()
        if edges[0][1] == m.SE0 and edges[1][0] - edges[0][0] > 2500:
            record(self.name, "chip", edges, "reset")
            m.require(self.host and len(edges) <= 3 and edges[1][1] in (m.J, None), "invalid reset")
            return "reset", edges
        try:
            raw = m.decode(edges, self.host)
        except m.Wrong as exc:
            record(self.name, "chip", edges, "invalid")
            raise m.Wrong(f"{self.name} chip {exc}, first and last edges {edges[:3]} {edges[-3:]}") from exc
        record(self.name, "chip", edges, raw)
        if self.last:
            kind = ("host" if self.host else "device") if answer else None
            gap = m.gap(self.last, edges, kind)
            if answer:
                self.answers.append(gap)
        self.last = edges
        if not raw:
            self.frames.append(edges[0][0])
        else:
            self.traffic.append(edges[0][0])
        return raw, edges

    async def finish(self):
        await self.quiet(20 * m.BIT)
        self.watchdog.cancel()
        await wait(.001)
        if self.answers:
            print("USB", self.name, SEED, "response bits", len(self.answers),
                  round(min(self.answers), 4), round(max(self.answers), 4), flush=True)


async def load(dut, host, name):
    dut.spi.value = 4
    dut.pull.value = 0xfd
    dut.ext_o.value = dut.ext_oe.value = 0
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    program = usb.host if host else usb.device
    for thread, source, names, data in program(plus=1, minus=0, broken=BROKEN):
        for addr, words in data.items():
            await chip.write(DATA, addr, words)
        await chip.load(thread, source, names)
    b = Bus(dut, chip, host, name)
    b.watchdog = cocotb.start_soon(b.watch())
    await chip.run(3)
    await wait(30000)
    print("USB", name, "host" if host else "device", SEED, "broken", BROKEN, flush=True)
    return b
