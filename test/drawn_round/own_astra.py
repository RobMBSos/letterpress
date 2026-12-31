# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Independent pin checks for the programs. DRAW_SEED selects the data.

tools/box.sh "cd test && export DRAW_SEED=draw-1 && make -j1 SIM=verilator COCOTB_TEST_MODULES=drawn_round.own_astra"
Split with COCOTB_TEST_FILTER=graycode, dcf, tdm_audio, pdi_programmer,
pdi_target, pdi_silent or lpc (one filter at a time). PDI selects Hz for either
role. PDI_GUARD=1 runs only the first programmer read with its 128 idle bits.
For TDM export AUDIO=mt,
mr, st or sr for master/slave and transmit/receive. BCK selects Hz.
PHASES=1 checks both sides of each slave phase in a four-clock slot.
HALVES=4 exercises the SPI ring. FORMATS=1 selects delayed alone.
For LPC export LCLK in Hz, DIRECT=1 for rising-edge output and
LPC_ROLE=1 for host or 0 for peripheral. LPC_ROLE=reads LPC_TAPES=1
also records both roles' no-wait reads at 1 GHz in tapes/lpc-610*.bin
with 8 channels, LAD0..3 at 0..3, LCLK at 4 and LFRAME# at 5.
"""

import os
import random
import sys
from datetime import datetime
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import First, ReadOnly, Timer, with_timeout
from cocotb.utils import get_sim_time

from chip import DATA
from test import CLOCKS, power_up

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "drawn"))
import avr_pdi as pdi
import dcf77 as dcf
import graycode as gray
import lpc
import tdm_audio as tdm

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
async def dcf_gap(dut):
    # Start 50 ms into the low after second 58. Second 59 is silent.
    minute = time_bits(random.Random(SEED), "2026-03-29T03:01", summer=True)
    chip = await start(dut)
    await chip.load(0, dcf.CLOCK)
    await slow(dut, chip)
    await chip.run(1)
    origin = now() + 16 * SECOND // 10
    for i, bit in enumerate(dcf.records([minute]) + [0]):
        if bit != 2:
            await delay(origin + i * SECOND - now())
            getattr(dut, "in").value = 1
            await delay((bit + 1) * SECOND // 10)
            getattr(dut, "in").value = 0
    await delay(SECOND)
    count, = await chip.read(DATA, 0)
    assert list(dcf.minutes(await chip.read(DATA, 1, count))) == [minute]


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


async def service(chip, tx, box, words, halves, deadline, sending):
    if sending:
        await sending
    received = []
    times = []
    for i in range(halves - 2 if tx else halves):
        assert await chip.receive(box) == i % 2
        t = now()
        addr = 128 + (i % 2) * tdm.HALF
        if tx:
            await chip.write(DATA, addr, words[(i+2)*tdm.HALF:(i+3)*tdm.HALF])
        else:
            received.extend(await chip.read(DATA, addr, tdm.HALF))
        times.append(now() - t)
    # A status poll can just miss an event. Allow two polls and the
    # mailbox read before the transfer, using the same SPI timing.
    worst = max(times) + 3 * 4_950_000
    assert worst < deadline, (worst, deadline)
    return received, worst


async def audio_case(dut, rng, master, tx, slots, width, delayed, frames, bck,
                     phase=None, halves=0):
    size = slots * width
    if halves:
        frames = halves * tdm.HALF * 16 // size
    half = round(500_000 * US / bck)
    data, programs = tdm.setup(master, tx, slots, width, None if halves else frames,
                               delayed, bck=bck)
    values = [rng.getrandbits(width) & (~255 if width == 32 else -1) for _ in range(slots * frames)]
    bits = [v >> j & 1 for v in values for j in reversed(range(width))]
    if delayed:
        bits.insert(0, 0)
    if master:
        bits.insert(0, 0)  # low LRCK seen at a rise before the first frame
    prefix = 1 if tx else rng.randrange(32, 99)
    anchor = now()
    chip = await start(dut, drive=(0 if master else 3) | (0 if tx else 4),
                       outputs=1 if master or tx else 3)
    for i, program in enumerate(programs):
        await chip.load(i, program)
    await chip.write(DATA, 0, data)
    words = tdm.pack(values, width)
    if tx:
        await chip.write(DATA, 128, words[:2 * tdm.HALF])
    await chip.run((1 << len(programs)) - 1)
    await delay(50 * US + rng.randrange(CLK))
    trace = []
    watcher = cocotb.start_soon(observe(dut.bus, 7, trace))
    sender = None
    if master:
        if tx:
            await chip.send(1, 0)
        else:
            sender = cocotb.start_soon(chip.send(1, 0))
    else:
        if phase is not None:
            await delay((anchor + phase - now() - prefix * 2 * half) % (4 * CLK) + 4 * CLK)
        for _ in range(prefix):
            dut.ext_o.value = 0
            await delay(half)
            dut.ext_o.value = 1
            await delay(half)
    if halves:
        service_task = cocotb.start_soon(service(chip, tx, int(master and tx), words, halves,
                                                 tdm.HALF * 16 * 2 * half, sender))
    if master and tx:
        period = CLK * 65536 * 2 / round(bck * 65536 / 30e6)
        await delay(round(len(bits) * period) + 5 * US)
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
                late = 30_000 if i % 2 and not tx else 0
                if late:
                    await delay(late)
                dut.ext_o.value = lr << 1 | bit << 2
                await delay(half - late)
                dut.ext_o.value = 1 | lr << 1 | bit << 2
                await delay(half)
        if not master:
            dut.ext_o.value = int(dut.ext_o.value) & 4
        await delay(3 * US)
    watcher.cancel()
    samples = []
    edges = [t for (_, a), (t, b) in zip(trace, trace[1:]) if (a ^ b) & 1]
    shortest = min(b - a for a, b in zip(edges, edges[1:]))
    assert shortest >= (18_000 if tx else 35_000), shortest
    if master:
        tick = CLK * 65536 / round(bck * 65536 / 30e6)
        assert abs(edges[-1] - edges[0] - (len(edges) - 1) * tick) <= CLK
    last_change = last_rise = 0
    setup = hold = US
    for (_, a), (time, b) in zip(trace, trace[1:]):
        if (a ^ b) & 6:
            assert not b & 1, (time, a, b, trace[:10])
            hold = min(hold, time - last_rise)
            last_change = time
        if (a ^ b) & 1:
            if b & 1:
                setup = min(setup, time - last_change)
                last_rise = time
                samples.append(b >> 1)
                if halves and len(samples) == len(bits) + (0 if master else prefix):
                    break
    assert min(hold, setup) >= 10_000, (setup, hold)
    if not master:
        samples = samples[prefix:]
    assert len(samples) == len(bits), (len(samples), len(bits), trace[:12], trace[-6:])
    if master:
        assert not samples.pop(0) & 1, "LRCK high at the first rise"
        bits.pop(0)
    for i, b in enumerate(samples):
        if master:
            assert b & 1 == int(i % size == 0 and (halves > 0 or i < frames * size))
        if i >= delayed:
            assert b >> 1 == bits[i], (i, samples[:10], bits[:10], trace[:10])
    if halves:
        received, worst = await service_task
        dut._log.info(f"ring {halves} halves, worst service {worst} ps, budget {tdm.HALF*32*half} ps")
    else:
        assert await chip.receive(0, 5) == 0
        if master:
            assert await chip.receive(1, 5) == 0
        if not tx:
            received = await chip.read(DATA, 128, len(words))
    if not tx:
        got = tdm.unpack(received, width)
        assert values == got, (values[:8], got[:8])
    dut._log.info(f"TDM master={master} tx={tx} delayed={delayed} {slots}x{width} {frames} frames "
                  f"{chip.top} words {len(programs)} threads/voices BCK {bck} Hz "
                  f"phase {phase} half/setup/hold {shortest}/{setup}/{hold} ps")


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
    phases = [None]
    if os.getenv("PHASES"):
        phases = [i * CLK + offset for i in range(4) for offset in (1, CLK - 1)]
    halves = int(os.getenv("HALVES", 0))
    layouts = [(8, 32), (16, 16), (4, 24)]
    for slots, width in layouts[:1] if halves or phases != [None] else layouts:
        for master in (True, False):
            for tx in (True, False):
                for delayed in (True, False):
                    role = ("m" if master else "s") + ("t" if tx else "r")
                    if (role in os.getenv("AUDIO", "mt mr st sr").split()
                            and str(int(delayed)) in os.getenv("FORMATS", "01")):
                        for phase in phases:
                            await audio_case(dut, rng, master, tx, slots, width, delayed,
                                             int(os.getenv("FRAMES", 20)),
                                             int(os.getenv("BCK", tdm.BCK)), phase, halves)


def pdi_frame(byte):
    data = [(byte >> i) & 1 for i in range(8)]
    return [0] + data + [sum(data) % 2, 1, 1]


def transactions(rng):
    # Explicit peer bytes from XMEGA AU figure 32-14.
    yield "LDCS", dict(address=2), [0x82], [0], 128
    yield "STCS", dict(address=2, value=6), [0xc2, 6], [], 0
    yield "KEY", dict(value=pdi.KEY), [0xe0, 0xff, 0x88, 0xd8, 0xcd, 0x45, 0xab, 0x89, 0x12], [], 0
    yield "LDCS", dict(address=0), [0x80], [2], 2
    yield "STCS", dict(address=1, value=0x59), [0xc1, 0x59], [], 0
    yield "LDCS", dict(address=1), [0x81], [1], 2
    for size in range(1, 5):
        addr = rng.randrange(8, 230)
        args = dict(address=addr, size=size, length=size)
        raw = list(rng.randbytes(size))
        field = [addr] + [0] * (size - 1)
        value = int.from_bytes(bytes(raw), "little")
        yield "STS", dict(args, value=value), [0x40 + 5 * (size - 1)] + field + raw, [], 0
        yield "LDS", args, [5 * (size - 1)] + field, raw, 2
        yield "ST", dict(mode=2, value=addr, size=size), [0x68 + size - 1] + field, [], 0
        yield "LD", dict(mode=2, size=size), [0x28 + size - 1], field, 2
        yield "ST", dict(size=size, value=value), [0x60 + size - 1] + raw, [], 0
        yield "LD", dict(size=size), [0x20 + size - 1], raw, 2
    yield "STCS", dict(address=2, value=4), [0xc2, 4], [], 0
    for count, size in [(1, 2), (3, 4), (0, 1), (2, 3)]:
        raw = list(rng.randbytes(count + 1))
        for store in (True, False):
            yield "ST", dict(mode=2, value=5), [0x68, 5], [], 0
            yield "REPEAT", dict(value=count, size=size), [0xa0 + size - 1, count] + [0] * (size - 1), [], 0
            if store:
                value = int.from_bytes(bytes(raw), "little")
                yield "ST", dict(mode=1, repeat=count + 1, value=value), [0x64] + raw, [], 0
            else:
                yield "LD", dict(mode=1, repeat=count + 1), [0x24], raw, 8

    for mode in (0, 2):
        yield "ST", dict(mode=2, value=5), [0x68, 5], [], 0
        first, last = rng.randrange(256), rng.randrange(256)
        yield "REPEAT", dict(value=1), [0xa0, 1], [], 0
        yield "ST", dict(mode=mode, repeat=2, value=last * 256 + first), [0x60 + 4 * mode, first, last], [], 0
        yield "REPEAT", dict(value=1), [0xa0, 1], [], 0
        yield "LD", dict(mode=mode, repeat=2), [0x20 + 4 * mode], [last, last], 8


async def stable_high(dut):
    last = None
    while True:
        await ReadOnly()
        pin = int(dut.bus.value) & 1
        oe = int(dut.uio_oe.value) & 1
        if last is not None and int(dut.bus.value) & 2:
            assert last == (pin, oe), (now(), last, pin, oe)
        last = pin, oe
        await First(dut.bus.value_change, dut.uio_oe.value_change)


@cocotb.test()
async def pdi_target(dut):
    hz = int(os.getenv("PDI", 125_000))
    half = round(500_000 * US / hz)
    rng = random.Random(SEED)
    chip = await start(dut, drive=3, outputs=1)
    image, source = pdi.target(rng.randbytes(256), hz=hz)
    await chip.write(DATA, 0, image)
    await chip.load(0, source)
    await chip.run(1)
    await delay(50 * US)

    monitoring = cocotb.start_soon(stable_high(dut))

    async def pulse(sent, expect=None, pause=False):
        dut.ext_oe.value = 2 if sent is None else 3
        dut.ext_o.value = sent or 0
        await delay(50 * US if pause else half)
        pin = int(dut.bus.value) & 1
        oe = int(dut.uio_oe.value) & 1
        assert oe == int(expect is not None), (ctx, now(), pin, oe, sent, expect)
        if expect is not None:
            assert pin == expect, (ctx, now(), pin, expect)
        dut.ext_o.value = 2 | (sent or 0)
        await delay(half)
        assert int(dut.bus.value) & 1 == pin
        assert int(dut.uio_oe.value) & 1 == oe

    ctx = "enable"
    for _ in range(16):
        await pulse(1)
    cases = list(transactions(rng))
    for ctx in cases:
        _, _, request, reply, guard = ctx
        for byte in request:
            for bit in pdi_frame(byte):
                await pulse(bit)
        if reply:
            for i in range(guard):
                await pulse(None, pause=i == 1 and guard > 2)
            request_ctx = ctx
            for index, byte in enumerate(reply):
                for position, bit in enumerate(pdi_frame(byte)):
                    ctx = request_ctx, index, position
                    await pulse(None, bit)
            await pulse(None)
    for fault in (9, 10, 11):
        ctx = "bad bit", fault
        bad = pdi_frame(0x82)
        bad[fault] ^= 1
        for bit in bad + pdi_frame(0x82) + [1] * 10 + [0] * 12 + [1] + pdi_frame(0x82):
            await pulse(bit)
        for _ in range(8):
            await pulse(None)
        for bit in pdi_frame(4):
            await pulse(None, bit)
        await pulse(None)
    # Force one high data bit low. The target must release, ignore a
    # fresh LDCS, then answer again after the two BREAKs.
    ctx = "collision"
    for bit in pdi_frame(0x82):
        await pulse(bit)
    for _ in range(8):
        await pulse(None)
    for bit in pdi_frame(4)[:3]:
        await pulse(None, bit)
    dut.ext_o.value = 0
    dut.ext_oe.value = 3
    await delay(half)
    assert int(dut.uio_oe.value) & int(dut.uio_out.value) & 1
    assert not int(dut.bus.value) & 1
    dut.ext_o.value = 2
    await delay(half)
    for bit in [1] * 8 + pdi_frame(0x82) + [1] * 10 + ([0] * 12 + [1]) * 2 + pdi_frame(0x82):
        await pulse(bit)
    for _ in range(8):
        await pulse(None)
    for bit in pdi_frame(4):
        await pulse(None, bit)
    await pulse(None)
    monitoring.cancel()
    assert await chip.read(DATA, 269) == [1]
    dut._log.info(f"PDI target {hz} Hz, {chip.top} words, {len(cases)} instructions, "
                  "3 faults, collision and recovery")


@cocotb.test()
async def pdi_programmer(dut):
    hz = int(os.getenv("PDI", 125_000))
    period = 2 * CLK * 65536 / round(hz * 65536 / 30e6)
    rng = random.Random(SEED)
    cases = list(transactions(rng))
    script, replies, wire = [], {}, []
    for name, args, request, reply, guard in cases:
        encoded = pdi.instruction(name, **args)
        assert encoded == request + [pdi.RX] * len(reply)
        script.extend(encoded)
        wire.extend((b, None) for b in request)
        if reply:
            wire.append((None, guard if guard == 2 else guard + rng.randrange(3)))
            for i, b in enumerate(reply, len(script) - len(reply)):
                replies[i] = b
                wire.append((None, pdi_frame(b)))
            wire.append((None, 1))
    for length in (2, 3, 4):
        address = rng.randrange(1 << (8 * length))
        script.extend(pdi.instruction("LDS", length=length, address=address))
        replies[len(script) - 1] = rng.randrange(256)
        wire.extend((b, None) for b in [4 * (length - 1), *address.to_bytes(length, "little")])
        wire += [(None, 12), (None, pdi_frame(replies[len(script) - 1])), (None, 1)]
    for fault in (9, 10, 11):
        script.extend([0x82, pdi.RX, pdi.BREAK, pdi.BREAK])
        answer = pdi_frame(4)
        answer[fault] ^= 1
        replies[len(script) - 3] = 260
        wire += [(0x82, None), (None, 8), (None, answer), (None, 1),
                 (pdi.BREAK, None), (pdi.BREAK, None)]
    script.append(pdi.BREAK)
    wire.append((pdi.BREAK, None))
    script.extend([0xc2, 5])
    wire += [(0xc2, None), (5, None)]
    if os.getenv("PDI_GUARD"):
        cases = cases[:1]
        script = [0x82, pdi.RX]
        wire = [(0x82, None), (None, 128), (None, pdi_frame(0)), (None, 1)]
        replies = {1: 0}
    chip = await start(dut)
    image, clock, programs = pdi.programmer(script, hz=hz)
    await chip.write(DATA, 0, image)
    await chip.write(DATA, 960, clock)
    for i, source in enumerate(programs):
        await chip.load(i, source)
    await chip.run(3)
    await delay((150 if hz < 25_000 else 50) * US)
    monitoring = cocotb.start_soon(stable_high(dut))
    armed = []
    monitor = cocotb.start_soon(observe(dut.uio_oe, 1, armed))
    await chip.send(0, 0)
    last = []

    async def bit(sent, received=None, start=False):
        # Enter in the low half. Change our drive only while low.
        dut.ext_oe.value = int(received is not None)
        dut.ext_o.value = received or 0
        for _ in range(16):
            while not int(dut.bus.value) & 2:
                await with_timeout(dut.bus.value_change, 200 * US, "ps")
            if not last:
                monitor.cancel()
                assert armed[-1][1] == 1 and US < now() - armed[-1][0] <= 100 * US, armed
            if last:
                assert abs(now() - last[-1] - period) < CLK, (ctx, now() - last[-1], period)
            last.append(now())
            pin = int(dut.bus.value) & 1
            oe = int(dut.uio_oe.value) & 1
            if not (start and pin):
                assert oe == int(sent is not None), (ctx, len(last), pin, oe, sent, received)
                assert pin == (sent if sent is not None else
                               received if received is not None else 1), (ctx, len(last), pin, sent)
            while int(dut.bus.value) & 2:
                await with_timeout(dut.bus.value_change, 200 * US, "ps")
            if not (start and pin):
                return
        raise AssertionError((ctx, "missing start"))

    ctx = "enable"
    for _ in range(16):
        await bit(1)
    for ctx in wire:
        value, response = ctx
        if value is not None:
            for i, b in enumerate([0] * 12 if value == pdi.BREAK else pdi_frame(value)):
                await bit(b, start=i == 0)
            if value == pdi.BREAK:
                # A bus keeper holds the last zero until driven high.
                dut.pull.value = 254
                await bit(1)
                dut.pull.value = 255
        elif isinstance(response, int):
            for _ in range(response):
                await bit(None)
        else:
            for b in response:
                await bit(None, b)
    assert await chip.receive(0, 100 if hz < 25_000 else 10) == 0
    monitoring.cancel()
    got = await chip.read(DATA, 256, len(script))
    assert all(got[i] == b for i, b in replies.items()), [(i, got[i], b) for i, b in replies.items() if got[i] != b]
    dut._log.info(f"PDI programmer {hz} Hz, {chip.top} words, {len(cases)} instructions, {len(replies)} reply bytes, "
                  f"{len(last)} clocks")


@cocotb.test()
async def pdi_silent(dut):
    chip = await start(dut)
    image, clock, programs = pdi.programmer([0x82, pdi.RX])
    await chip.write(DATA, 0, image)
    await chip.write(DATA, 960, clock)
    for i, program in enumerate(programs):
        await chip.load(i, program)
    await chip.run(3)
    await delay(50 * US)
    await chip.send(0, 0)
    await delay(18_000 * US)
    assert await chip.receive(0, 5) == 2
    assert not int(dut.uio_oe.value) & 1


@cocotb.test()
async def pdi_faults(dut):
    # Check the deliberate parity fault separately from a real collision.
    hz = int(os.getenv("PDI", 125_000))
    for broken in (False, True):
        chip = await start(dut)
        image, clock, programs = pdi.programmer([0xc2, 6], broken=broken, hz=hz)
        await chip.write(DATA, 0, image)
        await chip.write(DATA, 960, clock)
        for i, program in enumerate(programs):
            await chip.load(i, program)
        await chip.run(3)
        await delay(50 * US)
        await chip.send(0, 0)
        shown = []
        while len(shown) < 12:
            while not int(dut.bus.value) & 2:
                await with_timeout(dut.bus.value_change, 200 * US, "ps")
            level = int(dut.uio_out.value) & 1
            if shown or int(dut.uio_oe.value) & 1 and not level:
                shown.append(level)
            while int(dut.bus.value) & 2:
                await with_timeout(dut.bus.value_change, 200 * US, "ps")
            # Force data bit 1 low for the whole cell.
            if not broken:
                dut.ext_oe.value = int(len(shown) == 2)
        expected = pdi_frame(0xc2)
        expected[9] ^= broken
        assert shown == expected, shown
        assert await chip.receive(0, 200) == int(not broken)
    dut._log.info(f"PDI {hz} Hz, collision reported and deliberate parity error visible")


async def lpc_edges(dut, host, trace):
    # A 60 MHz capture can merge LCLK with the end of START 6 ns later.
    # Record the actual edges for an independent 1 GHz sigrok reading.
    lines = getattr(dut, "in")
    while True:
        await ReadOnly()
        frame = int(dut.uo_out.value) >> 3 if host else int(lines.value) >> 1
        value = (frame & 1) << 5 | (int(lines.value) & 1) << 4 | (int(dut.bus.value) & 15)
        trace.append((int(now()), value))
        await First(lines.value_change, dut.uo_out.value_change, dut.bus.value_change)


async def lpc_case(dut, rng, host, kind, write, waits=0, error=False, silent=False,
                   abort=False, size=1, fast=False, phase=None,
                   early=False, frame_early=False, running=False):
    direct = bool(int(os.getenv("DIRECT", "0")))
    rate = int(os.getenv("LCLK", lpc.RATE))
    digits = {"io": 4, "mem": 8, "fw": 7}[kind]
    address = rng.getrandbits(4 * digits) & -size
    payload = rng.randbytes(size)
    select = rng.randrange(16)
    head = ([13 + int(write), select] if kind == "fw" else
            [0, (4 if kind == "mem" else 0) | 2 * write])
    head += [int(c, 16) for c in f"{address:0{digits}x}"]
    if kind == "fw":
        head += [{1: 0, 2: 1, 4: 2, 16: 4, 128: 7}[size]]
    nibbles = [x for b in payload for x in (b % 16, b // 16)]
    request = head + (nibbles if write else []) + [15]
    response = [6 if waits > 8 else 5] * waits + [10 if error else 0]
    response += ([] if write else nibbles) + [15]
    data, programs = lpc.setup(host, kind, write, address if host else 0,
                               payload if host == write else bytes(size), select if host else 0,
                               waits, waits > 8, error, silent, direct=direct)
    anchor = now()
    chip = await start(dut, inputs=6)
    for i, program in enumerate(programs):
        await chip.load(i, program)
    await chip.write(DATA, 0, data)
    await chip.run(15)
    await delay(50 * US + rng.randrange(CLK))
    lines = getattr(dut, "in")
    if host and not running:
        await chip.send(0, 0)
        await delay(US)
    record = (os.getenv("LPC_TAPES") and not (fast or write or waits or silent or abort)
              and kind != "fw")
    if record:
        Path("tapes").mkdir(exist_ok=True)
        number = 61000 + 2 * host + (kind == "mem")
        raw = []
        recording = cocotb.start_soon(lpc_edges(dut, host, raw))
        dut._log.info(f"LPC tape {number}, {kind} address {address:x} data {payload.hex()}")
    half = 15_152 if fast else round(500_000 * US / rate)
    changes, enable, strobe = [], [], []
    monitors = [cocotb.start_soon(observe(signal, mask, trace)) for signal, mask, trace in [
        (dut.uio_out, 15, changes), (dut.uio_oe, 15, enable), (dut.uo_out, 8, strobe)]]
    if phase is not None:
        await delay((anchor + phase - now()) % (4 * CLK) + 4 * CLK)
    if running:
        # Keep clocking across the mailbox write. No parallel SPI access.
        async def submit():
            await delay(half // 2)
            await chip.send(0, 0)
        sender = cocotb.start_soon(submit())
    lines.value = 7
    if frame_early:
        await delay(2000)
        lines.value = 5
        await delay(half - 2000)
    else:
        await delay(half)
    origin = now()
    if host and not fast:
        for _ in range(32):
            lines.value = 6
            await delay(half)
            if not int(dut.uo_out.value) & 8:
                break
            assert not int(dut.uio_oe.value) & 15, "LAD driven before START"
            lines.value = 7
            await delay(half)
            origin = now()
        else:
            raise AssertionError("no START")
    actual, peer_slots = [], set()

    async def clock(owner, nibble=15, frame=1, following=None):
        peer = owner is not None and owner != host
        if peer:
            peer_slots.add(len(actual))
            if not fast:
                assert not int(dut.uio_oe.value) & 15
        lines.value = 4 | frame << 1
        dut.ext_oe.value = 15 if peer else 0
        dut.ext_o.value = nibble
        if not (host and not fast and not actual):
            await delay(half)
        oe = int(dut.uio_oe.value) & 15
        value = int(dut.bus.value) & 15
        if host:
            level = int(dut.uo_out.value) >> 3 & 1
            if not fast:
                assert level == frame, (len(actual), level, frame)
        if not fast:
            assert oe == (15 if owner == host else 0), (len(actual), oe, owner, host)
            assert value == nibble, (len(actual), value, nibble, request, response)
        actual.append(value)
        lines.value = 5 | frame << 1
        if early and peer and following is not None:
            await delay(2000)
            dut.ext_o.value = following
            if len(actual) == 1:
                lines.value = 7
            await delay(half - 2000)
        elif not host and len(actual) == 1:
            await delay(6000)
            lines.value = 7
            await delay(half - 6000)
        else:
            await delay(half)

    for i, nibble in enumerate(request):
        await clock(True, nibble, int(i != 0), request[i + 1] if i + 1 < len(request) else None)
    await clock(None)
    if silent or abort:
        for i in range(3):
            await clock(None if silent else False, 15 if silent else response[i])
        for i in range(4):
            await clock(True if i == 3 else None, 15, 0)
        await clock(None)
    else:
        for i, nibble in enumerate(response):
            await clock(False, nibble, 1, response[i + 1] if i + 1 < len(response) else None)
        await clock(None)
    if running:
        await sender
    if record:
        recording.cancel()
        raw.append((int(now()), 0))
        with Path(f"tapes/lpc-{number}.bin").open("wb") as stream:
            for (t, pins), (end, _) in zip(raw, raw[1:]):
                stream.write(bytes([pins]) * ((end + 999) // 1000 - (t + 999) // 1000))
    for task in monitors:
        task.cancel()
    if fast:
        assert actual[:len(request)] != request
        dut._log.info(f"LPC 33 MHz expected {request}, actual {actual[:len(request)]}, "
                      f"{60/33:.3f} clocks/nibble, minimum letter 2")
        return
    for when, driven in enable:
        if driven:
            assert (when - origin) // (2 * half) not in peer_slots
    assert await chip.receive(0, 5) == (15 if silent or abort else 10 if host and error else 0)
    want = response[waits:] if host else request
    if not (host and silent):
        assert await chip.read(DATA, 512, len(want)) == want
    # Relative to the preceding rising edge, including the first start.
    def offsets(trace):
        return [(t - origin + half) % (2 * half) for t, _ in trace[1:]]

    all_edges = offsets(changes) + offsets(enable) + offsets(strobe)
    release = [dt for dt, ((_, a), (_, b)) in zip(offsets(enable), zip(enable, enable[1:])) if a & ~b]
    assert all(2000 <= dt <= 2 * half - 7000 for dt in all_edges), (all_edges, half, phase)
    assert not int(dut.uio_oe.value) & 15
    lad = offsets(changes) + offsets(enable)
    if not direct:
        assert all(dt >= half for dt in lad), lad
    if silent or abort:
        dut._log.info(f"LPC abort host={host}, last output {max(all_edges or [0])} ps, "
                      f"last release {max(release or [0])} ps")
    return chip.top, max(all_edges or [0]), max(release or [0]), max(lad or [0])


@cocotb.test()
async def lpc_hold(dut):
    # First SYNC to DATA change 2 ns after a rise, before the next
    # chip clock. Also change each address digit that early.
    rng = random.Random(SEED)
    for host in (True, False):
        if os.getenv("LPC_ROLE", str(int(host))) != str(int(host)):
            continue
        half = round(500_000 * US / int(os.getenv("LCLK", lpc.RATE)))
        phase = (-4300 - (28 if host else 4) * half) % CLK
        await lpc_case(dut, rng, host, "mem", False, early=True, phase=phase)
        for i in range(4):
            await lpc_case(dut, rng, host, "io", False, 8, error=True, early=True,
                           frame_early=not host, phase=i * CLK + 1)


@cocotb.test()
async def lpc_start(dut):
    await lpc_case(dut, random.Random(SEED), False, "mem", False, frame_early=True)


@cocotb.test()
async def lpc_running(dut):
    for i in range(4):
        await lpc_case(dut, random.Random(SEED + str(i)), True, "mem", False,
                       phase=i * CLK + 1, running=True)


@cocotb.test()
async def lpc_bus(dut):
    rng = random.Random(SEED)
    await lpc_case(dut, rng, True, "mem", False, fast=True)
    for host in (True, False):
        if os.getenv("LPC_ROLE") == "reads":
            for kind in ("io", "mem"):
                await lpc_case(dut, rng, host, kind, False)
            continue
        if os.getenv("LPC_ROLE", str(int(host))) != str(int(host)):
            continue
        cases = []
        subset = os.getenv("LPC_SET", "all")
        if subset == "long":
            cases.append(await lpc_case(dut, rng, host, "io", False, 63))
        if subset == "short":
            for kind, write, waits in [("mem", False, 0), ("io", True, 12), ("io", False, 8)]:
                cases.append(await lpc_case(dut, rng, host, kind, write, waits, error=waits == 8))
        for kind in ("io", "mem"):
            if subset in ("all", kind):
                for write in (False, True):
                    for waits in (*range(9), 12):
                        cases.append(await lpc_case(dut, rng, host, kind, write, waits, error=waits == 1))
        if subset in ("all", "fw"):
            for write in (False, True):
                for size in ([1, 2, 4] if write else [1, 2, 4, 16, 128]):
                    cases.append(await lpc_case(dut, rng, host, "fw", write, size=size))
        if cases:
            ordinary = list(map(max, zip(*cases)))
            dut._log.info(f"LPC regular host={host}, words, latest output/release/LAD in ps {ordinary}")
        if subset in ("all", "short", "abort"):
            for phase in ([i * CLK + 1 for i in range(4)] if subset == "abort" else [None]):
                if host or subset != "abort":
                    cases.append(await lpc_case(dut, rng, host, "io", False, silent=True, phase=phase))
                if not host:
                    cases.append(await lpc_case(dut, rng, host, "mem", False, 8, abort=True, phase=phase))
        words, changed, released, lad = map(max, zip(*cases))
        rate = int(os.getenv("LCLK", lpc.RATE))
        dut._log.info(f"LPC host={host} {words} words, {len(cases)} cycles at {rate} Hz, "
                      f"last output {changed} ps, LAD {lad} ps, release {released} ps, "
                      f"setup {2*round(500_000*US/rate)-changed} ps")
