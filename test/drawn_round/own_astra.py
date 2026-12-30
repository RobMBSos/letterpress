# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Independent pin checks for the programs. DRAW_SEED selects the data."""

import os
import random

import cocotb
from cocotb.triggers import ReadOnly, Timer
from cocotb.utils import get_sim_time

from chip import DATA
from test import power_up
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "drawn"))
import graycode as gray

US = 1_000_000
CLK = 16_668
SEED = os.getenv("DRAW_SEED", "draw-1")


def now():
    return get_sim_time("ps")


async def delay(ps):
    await Timer(ps, "ps")


async def start(dut, inputs=0, drive=0, outputs=0):
    dut.spi.value = 4
    dut.pull.value = 255
    dut.ext_oe.value = drive
    dut.ext_o.value = outputs
    getattr(dut, "in").value = inputs
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    return chip


async def observe(signal, mask, trace):
    while True:
        await ReadOnly()
        value = int(signal.value) & mask
        if not trace or value != trace[-1][1]:
            trace.append((now(), value))
        await signal.value_change


@cocotb.test()
async def graycode(dut):
    rng = random.Random(SEED)
    for n in range(2, 9):
        mask = (1 << n) - 1
        path = [-1] + [1] * 265 + [rng.choice((-1, 1)) for _ in range(60)]
        steps = [(d, 150 if i < 322 else [75000, 75000, 1500, 150][i - 322]) for i, d in enumerate(path)]
        chip = await start(dut)
        await chip.load(0, gray.source(n))
        await chip.write(DATA, 0, gray.moves(n, steps))
        await chip.run(1)
        await delay(2 * US)
        assert int(dut.uio_oe.value) == mask
        trace = []
        watcher = cocotb.start_soon(observe(dut.bus, mask, trace))
        await chip.send(0, len(steps))
        await delay(sum(t for _, t in steps) * CLK + 10 * US)
        assert await chip.receive(0, 5) == 0
        watcher.cancel()
        assert len(trace) == len(path) + 1 and trace[0][1] == 0, trace[:6]
        count = 0
        for i, (direction, clocks) in enumerate(steps):
            count += direction
            position = count & mask
            t, state = trace[i + 1]
            assert state == position ^ (position >> 1)
            if i:
                assert abs(t - trace[i][0] - clocks * CLK) <= 16 * CLK
        tx = chip.top
        chip = await start(dut, drive=mask)
        await chip.load(0, gray.counter(n))
        await chip.write(DATA, 256, gray.table(n))
        await chip.run(1)
        await delay(3 * US + rng.randrange(CLK))
        count = 0
        for i, d in enumerate(path):
            count += d
            pos = count & mask
            dut.ext_o.value = pos ^ (pos >> 1)
            await delay(1_670_000 + rng.randrange(2))
            if i in (0, 257, 305, len(path) - 1):
                assert await chip.read(DATA, 0, 2) == [count & 65535, 0]
        dut.ext_o.value = (pos ^ (pos >> 1)) ^ 3
        await delay(3 * US)
        assert await chip.read(DATA, 0, 2) == [count & 65535, 1]
        dut._log.info(f"Gray {n} bits, {len(path)} moves TX {tx} RX {chip.top} words, fault caught")
