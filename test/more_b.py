# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Programs against the fixed list B judges. Run tools/more_b.sh [name]."""

import base64
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import First, Timer
from cocotb.utils import get_sim_time

from chip import DATA
from test import power_up
import tape as keep

sys.path.insert(0, str(Path(__file__).resolve().parent / "more"))
import dmx_judge as dj
from more import dmx
import arinc429_judge as aj
from more import arinc429 as arinc

US = 1_000_000
BROKEN = os.getenv("BREAK") == "yes"


def seeds():
    seed = base64.b64decode(os.getenv("SEED64", "")).decode()
    for i in range(int(os.getenv("SEEDS", 1))):
        yield random.Random(f"{seed}/{i}")


def now():
    return get_sim_time("ps")


async def load(dut, source, alphabet, idle=1, **names):
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    dut.ext_oe.value = 0
    getattr(dut, "in").value = idle
    await chip.write(DATA, 0, alphabet)
    await chip.load(0, source, dict(BASE=0, **names))
    return chip


class Wire:
    def __init__(self, dut, width=1):
        self.signal = dut.uo_out
        self.width = width
        self.traces = [[] for _ in range(width)]
        self.sample()
        self.task = cocotb.start_soon(self.run())

    def sample(self):
        for i, trace in enumerate(self.traces):
            level = int(self.signal.value) >> (2 + i) & 1
            if not trace or trace[-1][1] != level:
                trace.append((now(), level))

    async def run(self):
        while True:
            await self.signal.value_change
            self.sample()

    def stop(self):
        self.task.cancel()
        return self.traces[0] if self.width == 1 else self.traces


async def drive(dut, *traces):
    start, value = now(), 0
    for at, i, bit in sorted((t, i, b) for i, trace in enumerate(traces) for t, b in trace):
        if start + at > now():
            await Timer(start + at - now(), "ps")
        value = value & ~(1 << i) | (bit or 0) << i
        getattr(dut, "in").value = value


def tape_start_number():
    if keep.ON and not keep.COUNT[0]:
        # Keep other test runs separate and leave their tapes in place.
        folder = Path("tapes/more_b")
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("*.json"):
            old.unlink()
            old.with_suffix(".bin").unlink(missing_ok=True)
        keep.COUNT[0] = max([0] + [int(p.stem) for p in Path("tapes").glob("*.bin")])


async def finish(dut, reel, name, judge):
    await keep.stop(dut, reel, name, [judge])
    if reel is not None:
        for ext in ("json", "bin"):
            path = Path(f"tapes/{reel}.{ext}")
            path.rename(path.parent / "more_b" / path.name)


@cocotb.test()
async def dmx512(dut):
    tape_start_number()
    for rng in seeds():
        size = 513 if os.getenv("FULL") == "yes" else rng.randint(8, 24)
        packets = [bytes([0]) + rng.randbytes(size - 1) for _ in range(2)]
        alphabet = dmx.alphabet(True)
        if BROKEN:
            alphabet[48] *= 2
        chip = await load(dut, dmx.TX, alphabet, COUNT=size)
        await chip.run(1)
        await Timer(40, "us")
        wire = Wire(dut)
        for packet in packets:
            await chip.write(DATA, 64, packet)
            # sigrok treats a leading mark over 88 us as a break, and
            # assumes 513 slots before looking for another break.
            reel = await keep.start(dut)
            await chip.send(0, 0)
            await Timer(max(1300, size * 52 + 180), "us")
            assert await chip.receive(0) == size
            await finish(dut, reel, "dmx", {"stack": [["dmx512", {"dmx": keep.sent(8)}]],
                     "show": "dmx512=data:error", "expect": [f"{b} / {hex(b)}" for b in packet]})
        assert [p.slots for p in dj.read(wire.stop(), now())] == packets
        tx = chip.top
        size = rng.randint(8, 24)
        chip = await load(dut, dmx.RX, dmx.alphabet(False), COUNT=size)
        await chip.run(1)
        for damage, off in zip((None, "stop", None, "stop2", "cut", None), (0, 0, 0.0204, 0, 0, -0.0196)):
            packet = rng.randbytes(size)
            edges = dj.wave(packet[:3] if damage == "cut" else packet, brk=88, mab=8, off=off, shake=dj.most_shake(off) * 0.95,
                            rng=rng, spoil=(0, 2, damage) if damage and damage != "cut" else None)
            await drive(dut, edges)
            await Timer(1300, "us")
            assert await chip.receive(0, 10) == (0 if damage else size)
            if not damage:
                assert bytes(await chip.read(DATA, 64, size)) == packet
        dut._log.info(f"DMX TX {tx} RX {chip.top} words, 2 packets sent, 3 received, 2 bad stops, 1 cut")


@cocotb.test()
async def arinc429(dut):
    for rng in seeds():
        for speed in (100_000, 12_500):
            def word():
                return aj.word(rng.randrange(256), rng.getrandbits(19), rng.randrange(4), rng.randrange(4))

            words = [word() for _ in range(3)]
            alphabet = arinc.alphabet(speed, True)
            if BROKEN:
                alphabet[52] = 0
            chip = await load(dut, arinc.TX, alphabet, idle=0)
            await chip.run(1)
            await Timer(40, "us")
            wire = Wire(dut, 2)
            for value in words:
                await chip.send(0, value & 65535)
                await chip.send(0, value >> 16 & 32767)
                await Timer(38 * 1_000_000 // speed, "us")
            assert [w.value for w in aj.read(*wire.stop(), speed)] == words
            tx = chip.top
            chip = await load(dut, arinc.RX, arinc.alphabet(speed, False), idle=0)
            await chip.run(1)
            for off, damage in [(0, None), (0, "parity"), (-0.01, None), (0, "short"),
                                (0, "both"), (0.01, None)]:
                value = word()
                traces = aj.wave([value], speed, off=off, shake=aj.most_shake(speed, off) * 0.9,
                                 rng=rng, spoil=(0, damage) if damage else None)
                await drive(dut, *traces)
                await Timer(5 * 1_000_000 // speed, "us")
                assert await chip.receive(0, 10) == int(not damage), (speed, off, damage)
                if not damage:
                    low, high = await chip.receive(0), await chip.receive(0)
                    assert low | high << 16 == value
            dut._log.info(f"ARINC {speed} TX {tx} RX {chip.top} words, 3 sent, 3 received, parity/short/both refused")
