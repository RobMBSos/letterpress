# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""UART pin checks. CORE_SEED, BAUD, COUNT and ERR select the cases."""

import os
import random

import cocotb
from cocotb.triggers import Timer, ReadOnly
from cocotb.utils import get_sim_time

from chip import CONTROL, DATA, MAILBOX
from test import power_up
from core import uart


def now():
    return get_sim_time("ps")


async def delay(ps):
    await Timer(round(ps), "ps")


async def start(dut, cts=None, rts=None):
    dut.spi.value = 4
    dut.pull.value = 255
    dut.ext_oe.value = 0
    dut.ext_o.value = 0
    getattr(dut, "in").value = 1
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    tx = await chip.load(0, uart.sender(cts, rts), {"BASE": 0})
    rx = await chip.load(1, uart.receiver(8, rts), {"BASE": 64, "RING": 256})
    print(f"UART TX {tx}, RX {rx}, with loader {chip.top}")
    return chip


async def orders(chip, *blocks):
    await chip.write(DATA, 768, [word for pair in blocks for word in uart.order(*pair)])


async def observe(dut, trace):
    while True:
        await ReadOnly()
        level = int(dut.uo_out.value) >> 2 & 1
        if not trace or level != trace[-1][1]:
            trace.append((now(), level))
        await dut.uo_out.value_change


def levels(x, bits, parity, stops):
    data = [(x >> i) & 1 for i in range(bits)]
    if parity != "none":
        data.append({"even": sum(data) % 2, "odd": 1 - sum(data) % 2,
                     "mark": 1, "space": 0}[parity])
    return [0] + data + [1] * int(stops)


async def drive(dut, payload, period, bits, kind, stops, error=None, cts=0):
    for i, x in enumerate(payload):
        bits_out = levels(x, bits, kind, stops)
        if error and i == 0:
            bits_out[-2 if error == "parity" else -1] ^= 1
        for bit in bits_out:
            getattr(dut, "in").value = bit | (cts << 1)
            await delay(period)
        if error and i == 0:
            getattr(dut, "in").value = 1
            await delay(2 * period)
        if stops == 1.5:
            await delay(period / 2)


def check_tx(trace, values, period, bits, kind, stops):
    want = []
    t = 0
    previous = 1
    for value in values:
        for index, bit in enumerate(levels(value, bits, kind, stops)):
            if bit != previous:
                want.append((t, bit, index))
                previous = bit
            t += 1
        t += stops % 1
    assert len(trace) == len(want), (len(trace), len(want), trace[:12], want[:12])
    starts = []
    for (time, bit), (position, expected, index) in zip(trace, want):
        assert bit == expected
        if index == 0:
            if starts:
                span = (time - starts[-1]) / period
                assert position - last - .2 < span < position - last + 1, span
            starts.append(time)
            last = position
        offset = (time - starts[-1]) / period
        assert abs(offset - index) <= index * .01 + max(.0625, 16668 / period), (index, offset)
    return (starts[-1] - starts[0]) / (len(starts) - 1) / period if len(starts) > 1 else 0


async def case(dut, chip, baud, count, bits, kind, stops, err, error=None):
    rng = random.Random(os.getenv("CORE_SEED", "core-1"))
    await chip.run(0)
    tx, rx = uart.config(baud, bits, kind, stops)
    values = [rng.randrange(1 << bits) for _ in range(count)]
    far = [rng.randrange(1 << bits) for _ in range(count)]
    await chip.write(DATA, 0, tx + rx)
    await orders(chip, (512, count))
    await chip.write(DATA, 512, [uart.frame(x, bits, kind, stops) for x in values])
    await chip.run(3)
    period = 1e12 / baud
    await delay(24e6 + 2 * period)
    trace = []
    capture = cocotb.start_soon(observe(dut, trace))
    await chip.write(MAILBOX, 0, [768])
    await delay(37892)
    n = 1 + bits + (kind != "none")
    offset = err / (n + .5)
    await drive(dut, far, period / (1 + offset), bits, kind, stops, error)
    await delay(2e6 + (count * (n + stops) * max(offset, 0) + 3) * period)
    assert await chip.receive(0, 100) == 512 + count
    capture.cancel()
    num = (await chip.read(DATA, 64 + 61))[0]
    got = [uart.received(x, bits, kind) for x in await chip.read(DATA, 256, count)]
    wrong = [(i, f, g) for i, (f, g) in enumerate(zip(far, got))
             if (f, error if i == 0 else None) != g]
    assert not wrong and num == count, (baud, bits, kind, stops, err, num, wrong[:5])
    assert trace[0][1] == 1
    spacing = check_tx(trace[1:], values, period, bits, kind, stops)
    if baud == 3000000 and count == 256 and bits == 8 and kind == "none" and stops == 1:
        assert abs(spacing-10) < .003, spacing
    print(f"PASS {baud} {bits} {kind} {stops} n={num} offset={offset:+.5%} TX bits/frame={spacing:.5f}")


@cocotb.test()
async def duplex(dut):
    chip = await start(dut)
    baud = int(os.getenv("BAUD", "3000000"))
    for err in (float(x) for x in os.getenv("ERR", "0,+0.3125,-0.3125").split(",")):
        await case(dut, chip, baud, int(os.getenv("COUNT", "256")),
                   int(os.getenv("BITS", "8")), os.getenv("KIND", "none"),
                   float(os.getenv("STOPS", "1")), err)


@cocotb.test()
async def formats(dut):
    chip = await start(dut)
    for bits in range(5, 10):
        for kind in ("none", "even", "odd", "mark", "space"):
            for stops in (1, 1.5, 2):
                await case(dut, chip, 3000000, 10, bits, kind, stops, .3125 if stops != 2 else -.3125)


@cocotb.test()
async def corners(dut):
    chip = await start(dut)
    for baud in (3000000, 1000000, 115200, 19200, 9600, 1200, 300):
        for err in (-.3125, .3125):
            n = min(256, max(1, baud // 11000))
            await case(dut, chip, baud, n, 8, "none", 1, err)


@cocotb.test()
async def faults(dut):
    chip = await start(dut)
    for problem in ("parity", "framing"):
        await case(dut, chip, 3000000, 6, 9, "even", 1, 0, problem)
    await chip.run(0)
    tx, rx = uart.config(3000000)
    await chip.write(DATA, 0, tx + rx)
    brk = [uart.frame(0x55)] + uart.send_break(29) + [uart.frame(0x42)]
    await orders(chip, (512, len(brk)))
    await chip.write(DATA, 512, brk)
    await chip.run(3)
    await delay(25e6)
    trace = []
    capture = cocotb.start_soon(observe(dut, trace))
    await chip.write(MAILBOX, 0, [768])
    pin = getattr(dut, "in")
    bit = 1e12 / 3000000
    pin.value = 0
    await delay(bit / 4)
    pin.value = 1
    await delay(bit * 1.4)
    await drive(dut, [0x67], bit, 8, "none", 1)
    pin.value = 0
    await delay(49 * bit)
    pin.value = 1
    await delay(bit)
    await drive(dut, [0x98], bit, 8, "none", 1)
    await delay(2e6)
    capture.cancel()
    assert await chip.receive(0) == 512 + len(brk)
    widths = [(b[0] - a[0]) / bit for a, b in zip(trace, trace[1:]) if not a[1]]
    assert max(widths) >= 29, widths
    count = (await chip.read(DATA, 125))[0]
    got = [uart.received(x) for x in await chip.read(DATA, 256, count)]
    assert got == [(0x67, None), (None, "break"), (0x98, None)], got
    print("Short start ignored, one break and recovery, sent break bits", max(widths))


@cocotb.test()
async def flow(dut):
    chip = await start(dut, 9, 9)
    tx, rx = uart.config(3000000)
    await chip.write(DATA, 0, tx + rx)
    await orders(chip, (512, 4), (513, 2))
    await chip.write(DATA, 512, [uart.frame(0x55)] * 4)
    pin = getattr(dut, "in")
    pin.value = 3
    await chip.run(3)
    await delay(25e6)
    trace = []
    capture = cocotb.start_soon(observe(dut, trace))
    await chip.write(MAILBOX, 0, [768])
    await delay(5e6)
    assert len(trace) == 1
    pin.value = 1
    bit = 1e12 / 3000000
    await delay(6 * bit)
    pin.value = 3
    await delay(16 * bit)
    assert len(trace) == 11, trace
    pin.value = 1
    assert await chip.receive(0) == 516
    capture.cancel()
    assert len(trace) == 41
    assert int(dut.uo_out.value) & 8 == 0
    await drive(dut, range(256), bit, 8, "none", 1)
    assert int(dut.uo_out.value) & 8
    assert (await chip.read(DATA, 125))[0] == 256
    assert [uart.received(x)[0] for x in await chip.read(DATA, 256, 256)] == list(range(256))
    await chip.write(DATA, 127, [510])
    await chip.send(0, 0xffff)
    await delay(1e6)
    assert int(dut.uo_out.value) & 8 == 0
    await drive(dut, [42], bit, 8, "none", 1)
    assert (await chip.read(DATA, 125))[0] == 257
    assert uart.received((await chip.read(DATA, 256))[0]) == (42, None)
    print("CTS pause and resume, RTS with 256 outstanding, ring wrap OK")

    # CTS stays high through a full RX ring and host drain. The TX
    # mailbox also receives a block for later, ahead of the RTS update.
    await chip.write(DATA, 127, [257 + 254])
    pin.value = 3
    trace = []
    capture = cocotb.start_soon(observe(dut, trace))
    await chip.write(MAILBOX, 0, [768])
    await delay(5e6)
    await chip.write(MAILBOX, 0, [770])
    await drive(dut, range(256), bit, 8, "none", 1, cts=1)
    assert int(dut.uo_out.value) & 8
    assert (await chip.read(DATA, 125))[0] == 513
    ring = await chip.read(DATA, 256, 256)
    assert [uart.received(x) for x in ring[1:] + ring[:1]] == [(v, None) for v in range(256)]
    await chip.write(DATA, 127, [513 + 254])
    await chip.send(0, 0xffff)
    await delay(2e6)
    assert not int(dut.uo_out.value) & 8
    assert len(trace) == 1
    pin.value = 1
    assert await chip.receive(0) == 516
    assert await chip.receive(0) == 515
    capture.cancel()
    assert len(trace) == 61
    print("RTS resumed within 2 us while CTS held two blocks, six TX frames preserved")


@cocotb.test()
async def ceiling(dut):
    chip = await start(dut)
    for baud in map(int, os.getenv("RATES", "4000000,4500000").split(",")):
        for err in (-.1875, .1875):
            await case(dut, chip, baud, 64, 5, "none", 1, err)
            await case(dut, chip, baud, 64, 9, "odd", 1, err)


@cocotb.test()
async def margin(dut):
    """Sweep both signs until the first wrong sample in this fixed message."""
    chip = await start(dut)
    for sign in (-1, 1):
        for percent in (3.29, 3.5, 4, 4.5, 5, 5.5, 6):
            try:
                await case(dut, chip, 3000000, 64, 8, "none", 1, sign * percent * .095)
            except AssertionError as exc:
                assert exc.args and str(exc).startswith("(3000000, 8, 'none'"), exc
                assert percent > 3.29, exc
                print("First observed 8N1 RX error at", sign * percent, "percent")
                break


@cocotb.test()
async def stream(dut):
    """Continuous wire, concurrent SPI drain through multiple ring wraps."""
    chip = await start(dut)
    count = int(os.getenv("COUNT", "2000"))
    for spec in os.getenv("CASES", "2938656:8:none").split(","):
        speed, width, kind = spec.split(":")
        baud, bits = int(speed), int(width)
        n = bits + 1 + (kind != "none")
        for err in map(float, os.getenv("ERR", ".3125,-.3125").split(",")):
            rng = random.Random(os.getenv("CORE_SEED", "core-1") + spec)
            data = [rng.randrange(1 << bits) for _ in range(count)]
            tx, rx = uart.config(baud, bits, kind)
            await chip.run(0)
            await chip.write(DATA, 0, tx + rx)
            await chip.run(3)
            period = 1e12 / baud / (1 + err/(n+.5))
            await delay(25e6 + 2 * period)
            sender = cocotb.start_soon(drive(dut, data, period, bits, kind, 1))
            got = []
            while True:
                if not sender.done():
                    await delay((n+1)*period*26)
                else:
                    await delay(2e6 + 2*period)
                num = (await chip.read(DATA, 125))[0]
                take = num - len(got)
                assert 0 <= take <= 256, ("host fell behind", take)
                if not take and sender.done():
                    break
                while take:
                    head = len(got) % 256
                    part = min(take, 256-head)
                    words = await chip.read(DATA, 256+head, part)
                    got.extend(uart.received(w, bits, kind) for w in words)
                    take -= part
            await sender
            bad = next(((i, x, y) for i, (x, y) in enumerate(zip(data, got))
                        if (x, None) != y), None)
            print("Stream", spec, err, len(got), "first wrong", bad, flush=True)
            assert len(got) == count and bad is None, (len(got), bad)


@cocotb.test()
async def recovery(dut):
    chip = await start(dut)
    for baud in map(int, os.getenv("RATES", "3000000,2938656,2531877").split(",")):
        for bits, kind in ((6, "none"), (5, "none"), (8, "none"), (9, "odd")):
            n = 1 + bits + (kind != "none")
            for drift in (.3125, -.3125):
                await chip.run(0)
                tx, rx = uart.config(baud, bits, kind)
                await chip.write(DATA, 0, tx + rx)
                await chip.run(3)
                pin = getattr(dut, "in")
                period = 1e12 / baud / (1 + drift / (n+.5))
                await delay(25e6 + 2*period)
                expected = []
                for i in range(32):
                    value = 0x19 if i < 16 else i
                    pin.value = 0
                    await delay(period * (n + 1 + (.1, .001, .5, 9.5)[i % 4]))
                    pin.value = 1
                    await delay(period)
                    await drive(dut, [value], period, bits, kind, 1)
                    await delay(2*period + i*971)
                    expected.extend([(None, "break"), (value, None)])
                await delay(2e6 + 3*period)
                num = (await chip.read(DATA, 125))[0]
                got = [uart.received(x, bits, kind) for x in await chip.read(DATA, 256, num)]
                print("Recovery", baud, bits, kind, drift, num, flush=True)
                assert got == expected, (got[:10], expected[:10])


@cocotb.test()
async def sample_bounds(dut):
    """Bound the physical sample positions over every fast RX divider bin."""
    from math import ceil, floor

    # Simulation has 16668 ps clocks, slightly slower than ideal. Include
    # both clocks and both ends of each rounded phase increment interval.
    ticks = 65536
    scale = ticks * 16 / 60e6
    min_low = 16
    edge = high = 100
    for rate in range(round(19200*scale), round(3e6*scale)+1):
        shortest = (1e12 / 16668) * scale / (rate + .5)
        longest = 60e6 * scale / (rate - .5)
        min_low = min(min_low, floor(shortest / (1 + .3125/6.5))*rate // ticks)
        for n in range(6, 12):
            delta = .3125 / (n+.5)
            fast = shortest / (1 + delta)
            slow = longest / (1 - delta)
            # Tick eight of the stop bit. A start can arrive anywhere
            # between two ticks, and tick edges round to chip clocks.
            early = (16*n+7)*ticks // rate
            late = ceil((16*n+8)*ticks / rate)
            edge = min(edge, early - n*slow, (n+1)*fast - late)
            # Three matcher clocks, 2..5 to GET, then BL and WAIT.
            wait = ceil((16*n+11)*ticks / rate) + 16
            high = min(high, (n+2)*fast - wait)
    print("Minimum start ticks", min_low, "stop margin clocks", edge, "break margin clocks", high)
    assert min_low >= 11 and edge > 0 and high > 0


def verify_blocks(trace, expected, period, bits, kind, stops):
    """Check all transitions independently of the permissible gaps between commands."""
    pos = 1
    starts = []
    assert trace[0][1] == 1
    for value in expected:
        first = trace[pos][0]
        if starts:
            minimum = 1 + bits + (kind != "none") + stops
            assert (first-starts[-1])/period >= minimum-.12, (first, starts[-1], minimum)
        starts.append(first)
        prev = 1
        for bit, level in enumerate(levels(value, bits, kind, stops)):
            if level != prev:
                t, got = trace[pos]
                assert got == level and abs((t-first)/period - bit) < .15, (value, bit, t, got)
                pos += 1
                prev = level
    assert pos == len(trace), (pos, trace[pos:])
    return starts


@cocotb.test()
async def pairs(dut):
    """Time the single word of the pending order against each part of a frame."""
    use_flow = int(os.getenv("FLOW", "1"))
    pin = 9 if use_flow else None
    chip = await start(dut, pin, pin)
    phases = int(os.getenv("PHASES", "12"))
    width = int(os.getenv("BITS", "8"))
    kind = os.getenv("KIND", "none")
    stops = float(os.getenv("STOPS", "1"))
    count = 6
    values = [0] * count + [0x15, 3, 0x1e]
    for baud in map(int, os.getenv("RATES", "115200,500000,1000000,2000000,3000000").split(",")):
        period = 1e12 / baud
        frame = (1 + width + (kind != "none") + stops)*period
        await chip.run(0)
        tx, rx = uart.config(baud, width, kind, stops)
        await chip.write(DATA, 0, tx + rx)
        await orders(chip, (512, count), (518, 2), (520, 1))
        await chip.write(DATA, 512, [uart.frame(x, width, kind, stops) for x in values])
        await chip.run(3)
        await delay(25e6+2*period)
        for early in (False, True):
            first = [768, 770] if early else [768]
            trace = []
            capture = cocotb.start_soon(observe(dut, trace))
            epoch = now()
            await chip.write(MAILBOX, 0, first)
            await delay(frame*count)
            assert await chip.receive(0) == 518
            if early:
                assert await chip.receive(0) == 520
            capture.cancel()
            base = verify_blocks(trace, values[:8 if early else 6], period, width, kind, stops)
            for index in (2, 5):
                refused = 0
                for phase in range(phases):
                    trace = []
                    capture = cocotb.start_soon(observe(dut, trace))
                    start_at = now()
                    await chip.write(MAILBOX, 0, first)
                    # The mailbox header and its one address word take 3.2 us.
                    at = start_at + base[index] - epoch + (phase+.5)*frame/phases
                    await delay(at - now() - 3200000)
                    await chip.write(MAILBOX, 0, [772 if early else 770])
                    err = (await chip.read(CONTROL, 3))[0]
                    # An order at the boundary can be accepted after the
                    # first reply. Retry only on an explicit refusal.
                    assert await chip.receive(0) == 518
                    if not early:
                        await chip.write(MAILBOX, 0, [772])
                    assert await chip.receive(0) == 520
                    # A queued half stop can delay taking an order.
                    # The software refusal is final after both replies.
                    rejected = (await chip.read(DATA, 62))[0]
                    if not early:
                        assert (err, rejected) == (0, 0), (baud, index, phase, err, rejected)
                    elif err or rejected:
                        assert (err, rejected) == ((0, 773) if use_flow else (2, 0))
                        refused += 1
                    if err or rejected:
                        verify_blocks(trace, values[:8], period, width, kind, stops)
                        if err:
                            await chip.write(CONTROL, 3, [2])
                        if rejected:
                            await chip.write(DATA, 62, [0])
                        await chip.send(0, 772)
                    assert await chip.receive(0, 200) == 521
                    capture.cancel()
                    assert not (await chip.read(CONTROL, 3))[0], (baud, index, phase)
                    assert not (await chip.read(DATA, 62))[0], (baud, index, phase, "rejected")
                    verify_blocks(trace, values, period, width, kind, stops)
                if early:
                    assert refused, "no early third order observed"
                print("orders", use_flow, baud, width, kind, stops, "frame", index+1,
                      "order", 3 if early else 2, "phases", phases, "refused", refused, flush=True)


@cocotb.test()
async def credits(dut):
    """Sweep a late RTS wake across the last available credit, including in-flight bytes."""
    chip = await start(dut, 9, 9)
    pin = getattr(dut, "in")
    bit = 1e12/3000000
    tx, rx = uart.config(3000000)
    await chip.write(DATA, 0, tx + rx)
    await orders(chip, (512, 3), (515, 3), (512, 2))
    await chip.write(DATA, 512, [uart.frame(x) for x in range(6)])
    await chip.run(3)
    await delay(25e6)
    rts = []

    async def watch_rts():
        while True:
            await ReadOnly()
            level = (int(dut.uo_out.value) >> 3) & 1
            if not rts or rts[-1][1] != level:
                rts.append((now(), level))
            await dut.uo_out.value_change

    async def last_byte(value, cts):
        await delay(3200000)
        await drive(dut, [value], bit, 8, "none", 1, cts=cts)

    capture = cocotb.start_soon(watch_rts())
    await drive(dut, range(254), bit, 8, "none", 1)
    await delay(2e6)
    assert rts[-1][1] == 1
    total = 254
    for stage in range(3):
        if stage == 1:
            pin.value = 3
            await chip.write(MAILBOX, 0, [768])
            await chip.write(MAILBOX, 0, [770])
        if stage == 2:
            pin.value = 1
            await delay(40e6)  # second completion blocked by the first
        for ns in range(0, 6700, 50):
            # Drain one entry, then allow one more in-flight byte. Move
            # the wake from a full frame before to a full frame after it.
            first = (total-254) & 255
            assert uart.received((await chip.read(DATA, 256+first))[0]) == (first, None)
            await chip.write(DATA, 127, [total+1])
            mark = len(rts)
            incoming = cocotb.start_soon(last_byte(total & 255, stage == 1))
            if ns:
                await delay(ns*1000)
            await chip.write(MAILBOX, 0, [0xffff])
            await incoming
            await delay(2e6)
            total += 1
            assert (await chip.read(DATA, 125))[0] == total
            assert rts[-1][1] == 1, (stage, ns, total, rts[mark:])
            assert [v for _, v in rts[mark:]] in ([], [0, 1]), (stage, ns, rts[mark:])
        print("credit sweep stage", stage, "producer", total, "134 phases OK", flush=True)
    assert await chip.receive(0) == 515
    assert await chip.receive(0) == 518
    await drive(dut, [0xa1, 0xb2], bit, 8, "none", 1)
    mark = len(rts)
    await chip.write(MAILBOX, 0, [0xffff, 0xffff, 772, 0xffff])
    assert await chip.receive(0) == 514
    assert len(rts) == mark and rts[-1][1] == 1
    await chip.write(DATA, 127, [total+2+254])
    await chip.send(0, 0xffff)
    await delay(2e6)
    assert rts[-1][1] == 0
    assert (await chip.read(CONTROL, 3))[0] == 0
    capture.cancel()


@cocotb.test()
async def adjacent(dut):
    """Both unpolled overflow and the shortest documented sequence of wakes and orders."""
    chip = await start(dut, 9, 9)
    for baud in (115200, 3000000):
        tx, rx = uart.config(baud)
        await chip.run(0)
        await chip.write(DATA, 0, tx + rx)
        words = [uart.frame(x) for x in (4, 17, 0, 0x55)]
        await orders(chip, (512, 2), (514, 2), (516, 2), (512, 1))
        await chip.write(DATA, 512, words + [0, 0xffff])
        await chip.run(3)
        bit = 1e12/baud
        await delay(25e6+2*bit)
        # A burst with no status checks can overflow the input box.
        # If the second pointer is refused, there must be an error and
        # only the first two bytes. Never accept a partial order.
        burst = [0xffff, 768, 0xffff, 770, 0xffff]
        trace = []
        capture = cocotb.start_soon(observe(dut, trace))
        await chip.write(MAILBOX, 0, burst)
        await delay(55*bit)
        assert await chip.receive(0) == 514
        err = (await chip.read(CONTROL, 3))[0]
        if (await chip.status())["out"] & 1:
            assert await chip.receive(0) == 516
        else:
            assert err == 2, (baud, "silent overflow")
            verify_blocks(trace, [4, 17], bit, 8, "none", 1)
            await chip.write(CONTROL, 3, [2])
            await chip.send(0, 770)
            assert await chip.receive(0) == 516
        capture.cancel()
        verify_blocks(trace, [4, 17, 0, 0x55], bit, 8, "none", 1)
        if err:
            await chip.write(CONTROL, 3, [2])
        for i in range(24):
            trace = []
            capture = cocotb.start_soon(observe(dut, trace))
            for word in burst:
                await chip.send(0, word)
            await delay((i+.5)/24*10*bit)
            for _ in range(3):
                await chip.send(0, 0xffff)
            assert await chip.receive(0) == 514
            assert await chip.receive(0) == 516
            assert not (await chip.read(CONTROL, 3))[0], (baud, i)
            capture.cancel()
            verify_blocks(trace, [4, 17, 0, 0x55], bit, 8, "none", 1)
            trace = []
            capture = cocotb.start_soon(observe(dut, trace))
            await chip.write(MAILBOX, 0, [772])
            await delay((i+.5)/24*16*bit)
            for word in (0xffff, 774, 0xffff):
                await chip.send(0, word)
            assert await chip.receive(0) == 518
            assert await chip.receive(0) == 513
            assert not (await chip.read(CONTROL, 3))[0], (baud, i, "break")
            capture.cancel()
            assert (trace[2][0]-trace[1][0])/bit >= 15.9
            verify_blocks(trace[2:], [4], bit, 8, "none", 1)
        print("Adjacent pairs, wakeups and breaks OK", baud, flush=True)


@cocotb.test()
async def too_early(dut):
    """Reject the third descriptor with CTS held, and expose raw mailbox overflows."""
    for flow_pin in (9, None):
        chip = await start(dut, flow_pin, flow_pin)
        tx, rx = uart.config(115200)
        await chip.write(DATA, 0, tx + rx)
        await orders(chip, (512, 4), (516, 1), (517, 1))
        values = [0, 1, 2, 3, 0x55, 0x77]
        await chip.write(DATA, 512, [uart.frame(x) for x in values])
        pin = getattr(dut, "in")
        pin.value = 3
        await chip.run(3)
        await delay(50e6)
        trace = []
        capture = cocotb.start_soon(observe(dut, trace))
        await chip.send(0, 768)
        await chip.send(0, 770)
        await delay(5e6)
        await chip.write(MAILBOX, 0, [772])
        await delay(5e6)
        if flow_pin:
            assert await chip.read(DATA, 61, 2) == [771, 773]
            assert not (await chip.read(CONTROL, 3))[0]
            await chip.write(DATA, 62, [0])
        else:
            assert (await chip.read(CONTROL, 3))[0] & 2
            await chip.write(CONTROL, 3, [2])
        pin.value = 1
        assert await chip.receive(0) == 516
        assert await chip.receive(0) == 517
        await chip.send(0, 772)
        assert await chip.receive(0) == 518
        capture.cancel()
        verify_blocks(trace, values, 1e12/115200, 8, "none", 1)
        assert not (await chip.read(CONTROL, 3))[0]
        print("Third order visibly rejected and retried", flow_pin, flush=True)
