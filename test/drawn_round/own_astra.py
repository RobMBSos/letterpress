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


from datetime import datetime
from cocotb.clock import Clock
from test import CLOCKS
import dcf77 as dcf

SECOND = 10**12


async def slow(dut, chip):
    CLOCKS.pop().stop()
    CLOCKS.append(Clock(dut.clk, SECOND // 1600, "ps"))
    CLOCKS[-1].start()
    chip.half = 4 * SECOND // 1600
    await delay(SECOND // 100)


def time_bits(rng, text, summer=False, change=False, announce=False, leap=False):
    dt = datetime.fromisoformat(text)
    weather, call = rng.randrange(16384), rng.randrange(2)
    bits = dcf.encode(dt, weather, call, summer, change, announce)
    # Check BCD via decimal digit strings, independently of the encoder.
    def decimal(start, end):
        return int(format(sum(b << i for i, b in enumerate(bits[start:end])), "x"))

    assert [decimal(a, b) for a, b in [(21, 28), (29, 35), (36, 42), (42, 45), (45, 50), (50, 58)]] == [
        dt.minute, dt.hour, dt.day, dt.isoweekday(), dt.month, dt.year % 100]
    assert bits[15:21] == [call, change, summer, not summer, announce, 1]
    assert sum(b << i for i, b in enumerate(bits[1:15])) == weather
    assert all(sum(bits[a:b]) % 2 == 0 for a, b in [(21, 29), (29, 36), (36, 59)])
    return bits, leap


@cocotb.test()
async def dcf77(dut):
    rng = random.Random(SEED)
    for date, times, states in [
        ("2026-03-29", ("01:59", "03:00", "03:01"), [(0, 1), (1, 1), (1, 0)]),
        ("2026-10-25", ("02:59", "02:00", "02:01"), [(1, 1), (0, 1), (0, 0)]),
        ("2026-12-31", ("23:58", "23:59", "00:00"), [(0, 0), (0, 0), (0, 0)]),
        ("2017-01-01", ("00:59", "01:00", "01:01"), [(0, 0, 1), (0, 0, 1, 1), (0, 0)])]:
        minutes = [time_bits(rng, date + "T" + t, *s) for t, s in zip(times, states)]
        if date == "2026-12-31":
            minutes[-1] = time_bits(rng, "2027-01-01T00:00")
        data = dcf.records(minutes)
        chip = await start(dut)
        await chip.load(0, dcf.sender())
        await chip.write(DATA, 0, data)
        await slow(dut, chip)
        await chip.run(1)
        trace = []
        watcher = cocotb.start_soon(observe(dut.uo_out, 4, trace))
        await chip.send(0, len(data))
        await delay((len(data) + 2) * SECOND)
        watcher.cancel()
        assert await chip.receive(0, 5) == 0
        origin = trace[1][0]
        expected = [(i * SECOND + delta, level) for i, bit in enumerate(data) if bit != 2
                    for delta, level in [(0, 4), ((bit + 1) * SECOND // 10, 0)]]
        assert [(t - origin, level) for t, level in trace[1:]] == expected
        dut._log.info(f"DCF {date} TX {chip.top} words, {len(minutes)} minutes, {len(data)} s at 1600 Hz")


@cocotb.test()
async def dcf_clock(dut):
    rng = random.Random(SEED)
    values = [time_bits(rng, f"2017-01-01T00:{i:02}", announce=True) for i in range(55, 60)]
    values.append(time_bits(rng, "2017-01-01T01:00", announce=True, leap=True))
    data = dcf.records(values)
    data[60 + 28] ^= 1       # wrong parity
    data[120 + 31] = 2      # missing mark
    data[180 + 59] = 0      # extra mark in the silent second
    data = [1, 0, 0, 2] + data + [0]
    chip = await start(dut)
    await chip.load(0, dcf.CLOCK)
    await slow(dut, chip)
    await chip.run(1)
    origin = now() + SECOND
    for i, bit in enumerate(data):
        if bit == 2:
            continue
        jitter = 13 * US if i % 2 else -13 * US
        await delay(origin + i * SECOND + (jitter if i else 0) - now())
        getattr(dut, "in").value = 1
        await delay((bit + 1) * SECOND // 10 + jitter)
        getattr(dut, "in").value = 0
    await delay(SECOND)
    count, = await chip.read(DATA, 0)
    log = await chip.read(DATA, 1, count)
    assert list(dcf.minutes(log)) == [values[0], values[5]]
    dut._log.info(f"DCF RX {chip.top} words, {count} marks logged, normal and leap, parity/missing/extra rejected")


import tdm_audio as tdm


async def audio_case(dut, rng, master, tx, slots, width, delayed, frames):
    size = slots * width
    data, programs = tdm.setup(master, tx, slots, width, frames, delayed)
    values = [rng.getrandbits(width) & (~255 if width == 32 else -1) for _ in range(slots * frames)]
    bits = [v >> j & 1 for v in values for j in reversed(range(width))]
    if delayed:
        bits.insert(0, 0)
    chip = await start(dut, drive=(0 if master else 3) | (0 if tx else 4), outputs=1)
    for i, program in enumerate(programs):
        await chip.load(i, program)
    await chip.write(DATA, 0, data)
    if tx:
        await chip.write(DATA, 128, tdm.pack(values, width))
    await chip.run(3 if master else 1)
    await delay(50 * US + rng.randrange(CLK))
    trace = []
    watcher = cocotb.start_soon(observe(dut.bus, 7, trace))
    if master:
        await chip.send(1, 0)
    else:
        # Attach in mid-frame. The first clock without LRCK is not data.
        dut.ext_o.value = 0
        await delay(400_000)
        dut.ext_o.value = 1
        await delay(400_000)
    if master and tx:
        await delay(len(bits) * 801_000 + 5 * US)
    else:
        for i, bit in enumerate(bits):
            if master:
                await wait_fall(dut)
                await delay(1 if i % 2 else 30_000)
                dut.ext_o.value = bit << 2
            else:
                index = i // size
                high = [1, size // 2, size - 1][index % 3]
                lr = int(i % size < high and index < frames)
                pins = lr << 1 | (int(dut.ext_o.value) & 4)
                dut.ext_o.value = pins
                late = 30_000 if i % 2 else 0
                if late:
                    await delay(late)
                dut.ext_o.value = lr << 1 | bit << 2
                await delay(400_000 - late)
                dut.ext_o.value = 1 | lr << 1 | bit << 2
                await delay(400_000)
        if not master:
            dut.ext_o.value = int(dut.ext_o.value) & 4
        await delay(3 * US)
    watcher.cancel()
    samples = []
    last_change = last_rise = last_clock = 0
    for (prev, a), (time, b) in zip(trace, trace[1:]):
        if (a ^ b) & 6:
            assert not b & 1 and time - last_rise >= 10_000
            last_change = time
        if (a ^ b) & 1:
            assert time - last_clock >= 35_000
            last_clock = time
            if b & 1:
                assert time - last_change >= 10_000
                last_rise = time
                samples.append(b >> 1)
    if not master:
        samples = samples[1:]
    assert len(samples) == len(bits), (len(samples), len(bits), trace[:12], trace[-6:])
    for i, b in enumerate(samples):
        if master:
            assert b & 1 == int(i % size == 0 and i < frames * size)
        if i >= delayed:
            assert b >> 1 == bits[i], (i, samples[:10], bits[:10], trace[:10])
    assert await chip.receive(0, 5) == 0
    if master:
        assert await chip.receive(1, 5) == 0
    if not tx:
        got = tdm.unpack(await chip.read(DATA, 128, len(values) * width // 16), width)
        assert values == got, (values[:8], got[:8])
    dut._log.info(f"TDM master={master} tx={tx} delayed={delayed} {slots}x{width} {frames} frames "
                  f"{chip.top} words {len(programs)} threads/voices BCK {tdm.BCK} Hz")


async def wait_fall(dut):
    while not int(dut.bus.value) & 1:
        await dut.bus.value_change
    while True:
        await dut.bus.value_change
        if not int(dut.bus.value) & 1:
            return


@cocotb.test()
async def tdm_audio(dut):
    rng = random.Random(SEED)
    for slots, width in [(8, 32), (16, 16), (4, 24)]:
        for master in (True, False):
            for tx in (True, False):
                for delayed in (True, False):
                    role = ("m" if master else "s") + ("t" if tx else "r")
                    if role in os.getenv("AUDIO", "mt mr st sr").split():
                        await audio_case(dut, rng, master, tx, slots, width, delayed,
                                         int(os.getenv("FRAMES", 20)))
