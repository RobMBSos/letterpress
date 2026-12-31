# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""SPI RTL pin checks. CORE_SEED selects data. Set LONG=5000 for streaming."""

import os
import random

import cocotb
from cocotb.triggers import Timer, with_timeout
from cocotb.utils import get_sim_time

from chip import DATA
from test import power_up
from core import spi

CLK = 16668


def now():
    return get_sim_time("ps")


async def delay(ps):
    await Timer(round(ps), "ps")


async def start(dut, drive=4, levels=0):
    dut.spi.value = 4
    dut.pull.value = 255
    dut.ext_oe.value = drive
    dut.ext_o.value = levels
    getattr(dut, "in").value = 31
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    return chip


def bits(words, width, lsb):
    shifts = range(width) if lsb else range(width-1, -1, -1)
    return [word >> shift & 1 for word in words for shift in shifts]


async def peripheral(dut, tx, back, mode, cs, lag, period, minimum):
    """Answer on actual change edges, inspect both sides at each sampling edge."""
    async def drive(value):
        if lag:
            await delay(lag)
        dut.ext_o.value = 4 * value

    sck = mode >> 1
    select = 1 << (cs + 3)
    while int(dut.bus.value) & select:
        await dut.bus.value_change
    begin = now()
    assert int(dut.bus.value) & 1 == sck
    edges = []
    mosi = int(dut.bus.value) & 2
    changed = begin
    sample = None
    n = 0
    if not mode & 1:
        dut.ext_o.value = 4 * back[0]
    while True:
        await dut.bus.value_change
        pins = int(dut.bus.value)
        if pins & select:
            break
        assert pins & 56 == 56 - select
        if pins & 2 != mosi:
            mosi = pins & 2
            changed = now()
            assert sample is None or changed - sample >= period / 4
        if pins & 1 == sck:
            continue
        sck ^= 1
        edges.append(now())
        if sck ^ (mode >> 1) ^ (mode & 1):
            sample = now()
            assert sample - changed >= period / 4
            assert mosi == 2 * tx[n], (n, pins, tx[n])
            n += 1
        elif n < len(back):
            cocotb.start_soon(drive(back[n]))
    assert len(edges) == 2 * len(tx) and n == len(tx)
    assert sck == mode >> 1
    assert min(edges[0] - begin, now() - edges[-1]) >= minimum
    widths = [v - u for u, v in zip(edges, edges[1:])]
    assert all(x >= period * .4 for x in widths)
    assert all(x <= period * .6 for x in widths[::2])
    return (edges[0] - begin) / 1000, (now() - edges[-1]) / 1000, min(widths) / 1000


async def transfer(dut, chip, rng, mode, width, lsb, hz, select, lag, count, timing):
    sent = [rng.randrange(1 << width) for _ in range(count)]
    back = [rng.randrange(1 << width) for _ in range(count)]
    config = spi.config(mode, width, lsb, hz, select, timing, timing, timing)
    await chip.write(DATA, 0, config)
    period = CLK * (1 + (config[49] & 15)) * 65536 / (config[48] or 65536)
    task = cocotb.start_soon(peripheral(dut, bits(sent, width, lsb), bits(back, width, lsb),
                                        mode, select, lag, period, max(period/2, timing*1000)))
    await chip.send(0, 0)
    for index in range(0, count, 448):
        chunk = sent[index:index+448]
        addr = 64 | (0x8000 if index + len(chunk) < count else 0)
        await chip.write(DATA, 64, spi.pack(chunk, width, lsb))
        await chip.send(0, addr)
        await chip.send(0, len(chunk))
        assert await chip.receive(0, 5000) == addr + len(chunk) * 2
        got = spi.unpack(await chip.read(DATA, 64, len(chunk) * 2), width, lsb)
        assert got == back[index:index+448], (mode, width, lsb, got[:5], back[index:index+5])
    times = await with_timeout(task, 5, "us")
    print("SPI controller", mode, width, lsb, hz, select, lag, count, "lead, tail, half ns", times)


@cocotb.test()
async def controller(dut):
    chip = await start(dut)
    print("SPI controller words", await chip.load(0, spi.controller()))
    await chip.run(1)
    await delay(2e6)
    rng = random.Random(os.getenv("CORE_SEED", "core-1"))
    if os.getenv("LONG"):
        await transfer(dut, chip, rng, 0, 8, False, 15000000, 0, 20000, int(os.getenv("LONG")), 0)
        return
    for mode in range(4):
        for lag in (0, 6000, 20000):
            for lsb in (False, True):
                await transfer(dut, chip, rng, mode, 8, lsb, 15000000, lag // 10000, lag, 13, 0)
    for mode in range(4):
        await transfer(dut, chip, rng, mode, 11, False, 132500, 0, 20000, 4, 0)
    for width in range(4, 33):
        await transfer(dut, chip, rng, width % 4, width, bool(width & 1), 3000000,
                       width % 3, 20000, 4, 10000)


async def clock_in(dut, mode, values, rate, lsb=False, lead=None, tail=None, cut=0, idle=0):
    """Controller with independently timed select. Sample MISO five ns before the edge."""
    half = round(5e11 / rate)
    polarity = mode >> 1
    phase = mode & 1
    if idle:
        await delay(idle)
    stream = bits(values, 8, lsb)
    if cut:
        stream = stream[:-cut]
    result = []
    dut.ext_o.value = polarity | (0 if phase else stream[0] << 1)
    await delay((lead if lead is not None else half) - (0 if phase else 5000))
    for i, bit in enumerate(stream):
        if phase:
            dut.ext_o.value = (polarity ^ 1) | bit << 1
            await delay(half - 5000)
        elif i:
            dut.ext_o.value = polarity | bit << 1
            await delay(half - 5000)
        result.append(int(dut.bus.value) >> 2 & 1 if int(dut.uio_oe.value) & 4 else None)
        await delay(5000)
        dut.ext_o.value = (polarity ^ (not phase)) | bit << 1
        if not phase or i + 1 != len(stream):
            await delay(half)
        if not phase and i + 1 == len(stream):
            dut.ext_o.value = polarity | bit << 1
    await delay(tail if tail is not None else half)
    dut.ext_o.value = 8 | polarity
    await delay(200000)
    assert not int(dut.uio_oe.value) & 4, "MISO enabled after select"
    return result


async def target_case(dut, style, mode, rate, lsb, lead=None, idle=2000000):
    rng = random.Random(os.getenv("CORE_SEED", "core-1"))
    chip = await start(dut, 11, 8 | (mode >> 1))
    tx = rng.randbytes(256)
    look = rng.randbytes(256)
    words = await chip.load(0, spi.target(style))
    await chip.load(3, spi.guard())
    await chip.write(DATA, 0, spi.target_config(mode))
    await chip.write(DATA, 256, spi.answers(look, lsb))
    await chip.write(DATA, 768, spi.outgoing(tx, lsb))
    await chip.run(9)
    await delay(25e6)
    rx = bytearray()
    cuts = list(range(8)) * 3 + [0] if os.getenv("CUTS") else (0, 3, 0)
    for i, cut in enumerate(cuts):
        payload = rng.randbytes(1 + i // 8 if os.getenv("CUTS") else 10)
        before = len(rx)
        back = bytearray(tx[before:before+len(payload)])
        if style in ("command", "delayed"):
            pos = 1 if style == "command" else 2
            if len(back) > pos:
                back[pos] = look[payload[0]]
        got = await clock_in(dut, mode, payload, rate, lsb, lead, cut=cut, idle=idle + 12307 * i if os.getenv("CUTS") else idle)
        expected = bits(back, 8, lsb)[:len(got)] if style != "receive" else [None] * len(got)
        mismatch = [(i, u, v) for i, (u, v) in enumerate(zip(got, expected)) if u != v]
        assert not mismatch, (style, mode, rate, cut, mismatch[:5])
        rx.extend(payload[:-1] if cut else payload)
    await delay(3e6)
    counter, selects = await chip.read(DATA, 59, 2)
    assert (counter, selects) == (len(rx), len(cuts)), (style, mode, rate, counter, selects)
    heard = spi.incoming(await chip.read(DATA, 512, len(rx)), lsb)
    assert heard == rx, (style, mode, rate, heard.hex(), rx.hex())
    print("SPI target", style, mode, rate, "lsb", lsb, "lead", lead, "idle", idle, "words", words)


@cocotb.test()
async def target(dut):
    for style in os.getenv("STYLE", "receive,stream,command,delayed").split(","):
        for rate in map(int, os.getenv("SCK", "250000").split(",")):
            for mode in map(int, os.getenv("MODES", "0,1,2,3").split(",")):
                await target_case(dut, style, mode, rate, bool(mode & 1),
                                  int(os.getenv("LEAD", "1000000")), int(os.getenv("IDLE", "2000000")))


def as_bytes(samples):
    assert all(x is not None for x in samples), samples
    return bytes(sum(x << (7 - i) for i, x in enumerate(samples[n:n+8]))
                 for n in range(0, len(samples), 8))


async def flash_case(dut, mode, rate, only=None):
    rng = random.Random(os.getenv("CORE_SEED", "core-1"))
    chip = await start(dut, 11, 8 | (mode >> 1))
    contents = bytearray(rng.randbytes(512))
    front = await chip.load(0, spi.flash())
    back = await chip.load(1, spi.worker())
    await chip.load(3, spi.guard())
    await chip.write(DATA, 0, spi.flash_config(mode))
    await chip.write(DATA, 512, contents)
    await chip.run(11)
    await delay(25e6)

    async def x(command, n=0, cut=0):
        sample = await clock_in(dut, mode, bytes(command) + bytes(n), rate, lead=2000000, cut=cut, idle=2000000)
        if not n:
            return sample
        return as_bytes(sample[-8*n:])

    async def ready():
        for _ in range(20):
            if await x([5], 1) == b'\x00':
                return
        raise AssertionError("flash stuck busy")

    for opcode, cmd, expected in (
        (0x9f, [0x9f], b'\xef\x40\x14'),
        (0x90, [0x90, 0, 0, 0], b'\xef\x13'),
        (5, [5], bytes(3)),
        (3, [3, 0xab, 0xff, 0xfe], contents[-2:] + contents[:3]),
        (11, [11, 0, 0, 0xff, 0x3a], contents[255:261]),
    ):
        if only is not None and opcode != only:
            continue
        reply = await x(cmd, len(expected))
        assert reply == expected, (mode, rate, cmd, expected.hex(), reply.hex())
        print("flash", mode, rate, hex(opcode), reply.hex())
    if only is not None:
        return
    assert await x([0x90, 0, 0, 0], 24) == b'\xef\x13' * 12
    assert await x([0x90, 0, 0, 1], 24) == b'\x13\xef' * 12
    assert await x([0x9f], 24) == b'\xef\x40\x14' * 8
    for cmd in ([3, 0xff, 0xff, 0xfe], [11, 0xff, 0xff, 0xfe, 0x5a]):
        count = int(os.getenv("WRAP", "16"))
        assert await x(cmd, count) == bytes(contents[(i-2) % 512] for i in range(count))
    assert all(v is None for v in await x([0x42, 0x55, 0xaa]))
    await x([2, 0, 0, 0, 0])
    await x([32, 0, 0, 0])
    assert await x([3, 0, 0, 0], 4) == contents[:4]
    await x([6])
    assert await x([5], 2) == b'\x02\x02'
    await x([4])
    assert await x([5], 1) == b'\x00'
    await x([6])
    await x([2, 0, 0, 0, 0, 0], cut=3)
    assert await x([3, 0, 0, 0], 4) == contents[:4]
    await x([6])
    data = rng.randbytes(int(os.getenv("PAGE", "6")))
    await x([2, 0, 1, 0xfe, *data])
    assert await x([5], 1) == b'\x03'
    await x([6])
    await ready()
    for i, b in enumerate(data):
        contents[256 + (254 + i) % 256] &= b
    assert await x([3, 0, 1, 0], 4) == contents[256:260]
    assert bytes(v & 255 for v in await chip.read(DATA, 512, 512)) == contents
    await x([6])
    await x([32, 0, 0, 0])
    status = await x([5], 32)
    assert status[0] == 3 and status[-1] == 0
    assert status == bytes([3]) * status.count(3) + bytes(status.count(0)), status
    await ready()
    assert await chip.read(DATA, 512, 512) == [255] * 512
    print("SPI flash", mode, rate, "words", front, back, "programmed", len(data),
          "WEL BUSY page wrap partial erase and read OK")


@cocotb.test()
async def flash(dut):
    for mode in map(int, os.getenv("MODES", "0,3").split(",")):
        for rate in map(int, os.getenv("SCK", "250000").split(",")):
            await flash_case(dut, mode, rate, int(os.getenv("ONLY"), 0) if os.getenv("ONLY") else None)


@cocotb.test()
async def limits(dut):
    """Stop each sweep at the first discrepancy. No limit is inferred above a failure."""
    style_names = os.getenv("SWEEP", "receive,stream,command,delayed").split(",")
    for name in style_names:
        last = None
        for rate in map(int, os.getenv("SCK", "500000,750000,1000000,1250000,1500000,2000000").split(",")):
            try:
                if name.startswith("0x"):
                    await flash_case(dut, 0, rate, int(name, 0))
                else:
                    await target_case(dut, name, 0, rate, False, 1000000)
            except AssertionError as exc:
                print("Limit", name, "pass", last, "fail", rate, str(exc)[:160], flush=True)
                assert last is not None, exc
                break
            last = rate
        else:
            print("Passed through", name, last, flush=True)


@cocotb.test()
async def ring(dut):
    """Overlap DMA for a consumed half of each ring with the next 256 bytes."""
    rng = random.Random(os.getenv("CORE_SEED", "core-1"))
    mode = int(os.getenv("MODE", 0))
    rate = int(os.getenv("SCK", 500000))
    chip = await start(dut, 11, 8 | (mode >> 1))
    tx, rx = rng.randbytes(1024), rng.randbytes(1024)
    def words(payload):
        return [a << 8 | b for a, b in zip(payload[::2], payload[1::2])]

    await chip.load(0, spi.target("packed"))
    await chip.load(3, spi.guard())
    await chip.write(DATA, 0, spi.target_config(mode))
    await chip.write(DATA, 768, words(tx[:512]))
    await chip.run(9)
    await delay(25e6)
    transfer_task = cocotb.start_soon(clock_in(dut, mode, rx, rate, lead=1000000))
    for base in range(0, 512, 128):
        while True:
            count = (await chip.read(DATA, 59))[0]
            assert count < base + 256, "host too late"
            if count >= base + 128:
                break
            await delay(max(1, base + 126 - count) * 16e12 / rate)
        index = base % 256
        if base + 256 < 512:
            await chip.write(DATA, 768 + index, words(tx[2*base+512:2*base+768]))
        data = await chip.read(DATA, 512 + index, 128)
        assert data == words(rx[2*base:2*base+256])
    assert as_bytes(await transfer_task) == tx
    assert await chip.read(DATA, 59, 2) == [512, 1]
    print("SPI target duplex 1024 bytes in one select", mode, rate, "Hz, DMA rings OK")


@cocotb.test()
async def selects(dut):
    """Move select by 50 ns per step. Check repeated two-byte transfers."""
    for style in ("receive", "stream", "command", "delayed"):
        chip = await start(dut, 11, 8)
        await chip.load(0, spi.target(style))
        await chip.load(3, spi.guard())
        await chip.write(DATA, 0, spi.target_config())
        await chip.write(DATA, 256, [0xa500] * 256)
        await chip.write(DATA, 768, [0xa500] * 256)
        expected = [None] * 16 if style == "receive" else bits([0xa5, 0xa5], 8, False)
        lead = 1000
        for field in ("lead", "idle"):
            last = None
            for ns in range(1500 if field == "idle" else 600, 0, -50):
                if field == "idle" and ns < 200:
                    break
                await chip.run(0)
                await chip.run(9)
                await delay(25e6)
                results = []
                for i in range(4):
                    results.extend(await clock_in(dut, 0, [0x93, 0x2e], 500000,
                                                  lead=(ns if field == "lead" else lead) * 1000,
                                                  idle=(2000 if field == "lead" else ns - 200) * 1000))
                await delay(3e6)
                counts = await chip.read(DATA, 59, 2)
                heard = spi.incoming(await chip.read(DATA, 512, 8))
                if counts != [8, 4] or results != expected * 4 or heard != b'\x93\x2e' * 4:
                    assert last is not None, (style, field, ns, counts, heard, results[:8])
                    print("First failure", style, field, ns, "ns")
                    break
                last = ns
            print("Shortest passing", style, field, last, "ns", flush=True)
            if field == "lead":
                lead = last


@cocotb.test()
async def gaps(dut):
    """Minimum block, preloaded RAM, different selects and mode changes."""
    chip = await start(dut)
    await chip.load(0, spi.controller())
    for i, idle in enumerate((0, 0, 10000)):
        await chip.write(DATA, 64 * i, spi.config(i, select=i, idle=idle))
    await chip.write(DATA, 256, spi.pack([0x06, 0x04, 0x05]))
    await chip.run(1)
    await delay(2e6)

    async def watch():
        times = []
        prev = 56
        while len(times) < 6:
            await dut.bus.value_change
            level = int(dut.bus.value) & 56
            if prev != level:
                assert level == (56 if len(times) % 2 else 56 - (8 << (len(times) // 2)))
                times.append(now())
                prev = level
        return times

    capture = cocotb.start_soon(watch())
    for i in range(3):
        for word in (64*i, 256 + 2*i, 1):
            await chip.send(0, word)
        assert await chip.receive(0) == 258 + 2*i
    times = await with_timeout(capture, 5, "us")
    gaps = [(times[i] - times[i-1])/1000 for i in (2, 4)]
    assert gaps[0] >= 33.333 and gaps[1] >= 10000
    print("Three one-byte commands, measured idle ns, minimum and 10 us setting", gaps)


@cocotb.test()
async def packed_ends(dut):
    """Stop after each bit of a 16-bit pair. Check the odd byte and the next select."""
    rng = random.Random(os.getenv("CORE_SEED", "core-1"))
    for mode in range(4):
        chip = await start(dut, 11, 8 | (mode >> 1))
        tx = rng.randbytes(512)
        words = await chip.load(0, spi.target("packed"))
        guard = await chip.load(3, spi.guard())
        await chip.write(DATA, 0, spi.target_config(mode))
        await chip.write(DATA, 768, [a << 8 | b for a, b in zip(tx[::2], tx[1::2])])
        await chip.run(9)
        await delay(25e6)
        expected = []
        for i in range(16):
            raw = rng.randbytes(3 + i // 8)
            start_byte = 2 * len(expected)
            cut = 7 - i % 8
            result = await clock_in(dut, mode, raw, 4000000, lead=1000000, cut=cut, idle=3500000)
            assert result == bits(tx[start_byte:start_byte+len(raw)], 8, False)[:len(result)]
            complete = raw[:-1] if cut else raw
            expected.extend(a << 8 | b for a, b in zip(complete[::2], complete[1::2] + b'\x00'))
            await delay(4e6)
            state = await chip.read(DATA, 59, 5)
            assert state[:2] == [len(expected), i+1], (mode, i, state)
            if len(complete) & 1:
                assert state[3:5] == state[:2], state
        assert await chip.read(DATA, 512, len(expected)) == expected
        print("packed ends OK", mode, words, "words and guard", guard)
