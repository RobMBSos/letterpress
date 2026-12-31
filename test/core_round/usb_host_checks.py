# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""A mouse opposite the chip's USB host. Drive the documented orders over SPI."""

import cocotb

from core_round.usb_pins import BLOCK, BROKEN, DATA, MS, SHORT, expect, load, now, wait
from core_round.usb_device_checks import flip, setup
from core_round import usb_model as m
from core import usb


class Host:
    def __init__(self, b):
        self.b, self.chip = b, b.chip
        self.mouse = m.Mouse()
        self.address = 0
        self.unanswered = None
        self.poll_start = None

    async def reset(self):
        await self.chip.send(0, 0x8000 + 50)
        kind, edges = await self.b.take(55*MS)
        expect(kind, "reset", "root")
        end = edges[1][0]
        self.mouse.reset()
        await wait(end + 11*MS - now())
        expect(await self.chip.receive(0), 0, "root reset")
        await self.drain()
        m.reset(end - edges[0][0], now() - end, root=True)
        m.require(len(self.b.frames) >= 11, "reset frames missing")
        m.frames(self.b.frames, self.b.frames)
        print("USB reset ns", end - edges[0][0], "frames", len(self.b.frames))

    async def drain(self):
        while self.b.pending:
            raw, _ = await self.b.take(1000)
            expect(raw, b'', "unexpected host packet")

    async def tx(self, expected, answer=False):
        # During the 10 ms between polls, ten or more frame markers
        # may already be queued. Keep their timestamps for finish().
        deadline = now() + 3*MS
        while now() < deadline:
            raw, edges = await self.b.take(deadline-now(), answer)
            if raw or answer:
                break
        else:
            raise AssertionError(f"host packet {expected!r} absent before {deadline} ns")
        expect(raw, expected, "host packet")
        if self.unanswered is not None:
            m.timeout((edges[0][0] - self.unanswered)/m.BIT, True)
            self.unanswered = None
        return edges[0][0]

    async def reply(self, raw, delay=3, **kw):
        if raw is None:
            self.unanswered = self.b.last[-2][0]
        else:
            await self.b.send(raw, delay=delay, **kw)

    async def done(self, code, count=0, payload=None):
        word = await self.chip.receive(0, tries=1000)
        expect((word >> 12, word & 4095), (code, count), "host result")
        if payload:
            got = await self.chip.read(DATA, BLOCK+40, len(payload))
            expect(bytes(x & 255 for x in got), payload, "host RAM")
        await self.drain()

    async def begin(self, request, patience=500):
        await self.chip.write(DATA, BLOCK, usb.control(self.address, request, patience))
        await self.chip.send(0, 0)

    async def setup_stage(self, request, lost=False):
        for attempt in range(1 + lost):
            for raw in (m.token(m.SETUP, self.address), m.data(0, request)):
                await self.tx(raw)
                response = self.mouse.receive(raw)
            expect(response, m.ACK, "mouse setup")
            await self.reply(None if attempt < lost else response)

    async def control(self, request, expected=b'', lost=False, busy=0):
        """Check each stage, including the status direction and DATA1."""
        started = now()
        await self.begin(request)
        await self.setup_stage(request, lost)
        inp = m.token(m.IN, self.address)
        for _ in range(busy):
            self.mouse.busy = True
            await self.tx(inp)
            expect(self.mouse.receive(inp), m.NAK, "busy device")
            await self.reply(m.NAK)
        self.mouse.busy = False
        if expected is None:
            await self.tx(inp)
            expect(self.mouse.receive(inp), m.STALL, "unsupported request")
            await self.reply(m.STALL)
            await self.done(2)
            return
        chunks = [expected[i:i+8] for i in range(0, len(expected), 8)] or [b'']
        if expected and len(expected) < int.from_bytes(request[6:], "little") and not len(expected)%8:
            chunks.append(b'')
        for i, chunk in enumerate(chunks):
            await self.tx(inp)
            packet = self.mouse.receive(inp)
            expect(packet, m.data(1 ^ (i&1), chunk), "mouse data")
            await self.reply(packet)
            await self.tx(m.ACK, True)
            self.mouse.receive(m.ACK)
        if expected:
            for raw in (m.token(m.OUT, self.address), m.data(1)):
                await self.tx(raw)
                response = self.mouse.receive(raw)
            expect(response, m.ACK, "mouse status")
            await self.reply(response)
        await self.done(0, len(expected), expected)
        m.require(now() - started <= (500 if expected else 50)*MS, "control deadline")

    async def init_poll(self):
        await self.chip.write(DATA, BLOCK+11, [usb.token(self.address, 1), m.DATA[0]])

    async def poll(self):
        if self.poll_start is not None:
            await wait(self.poll_start + m.CONFIG[-1]*MS - now())
        self.poll_start = now()
        await self.chip.send(0, 0x4000)

    async def query(self):
        return await self.tx(m.token(m.IN, self.address, 1))

    async def finish(self):
        await self.drain()
        if self.b.frames:
            # Missing keep-alives may only be accounted for by traffic in that frame.
            for left, right in zip(self.b.frames, self.b.frames[1:]):
                n = round((right - left) / MS)
                m.require(n >= 1, "two keep-alives in a frame")
                boundaries = [left + i*(right-left)/n for i in range(n)] + [right]
                m.frames(boundaries, self.b.traffic + [left])
        await self.b.finish()


@cocotb.test(skip=BROKEN or SHORT, timeout_time=350, timeout_unit="ms")
async def host_enumerate(dut):
    b = await load(dut, True, "host-enumerate")
    h = Host(b)
    await h.reset()
    await h.control(setup(0x80, 6, 0x100, 8), m.DEVICE[:8])
    addr = b.rng.randrange(1, 128)
    await h.control(setup(0, 5, addr))
    await wait(2*MS)
    h.address = addr
    for value, n, descriptor in ((0x100, 18, m.DEVICE), (0x200, 9, m.CONFIG[:9]),
                                 (0x200, 255, m.CONFIG)):
        await h.control(setup(0x80, 6, value, n), descriptor)
    await h.control(setup(0, 9, 1))
    await h.init_poll()
    await h.control(setup(0x81, 6, 0x2200, len(m.REPORT)), m.REPORT)
    await h.control(setup(0xa1, 1, 0x100, 3), bytes(3))
    await h.control(setup(0x80, 0xfe, 0, 1), None)
    inp = m.token(m.IN, addr, 1)
    await h.poll()
    previous = await h.query()
    expect(h.mouse.receive(inp), m.NAK, "empty mouse")
    await h.reply(m.NAK)
    await h.done(1)
    for i in range(2):
        payload = bytes([i+1]) + b.rng.randbytes(2)
        h.mouse.reports.append(payload)
        await h.poll()
        start = await h.query()
        m.require(abs(start-previous-10*MS) <= MS+5000, "interrupt poll interval")
        previous = start
        if i:
            # The mouse missed the preceding ACK and repeats the old DATA0.
            await h.reply(h.mouse.receive(inp))
            await h.tx(m.ACK, True)
            h.mouse.receive(m.ACK)
            await h.query()
        packet = h.mouse.receive(inp)
        expect(packet, m.data(i, payload), "report toggle")
        await h.reply(packet)
        await h.tx(m.ACK, True)
        if i:
            h.mouse.receive(m.ACK)
        await h.done(0, 3, payload)
        expect((await h.chip.read(DATA, BLOCK+12))[0] & 255, m.DATA[i^1], "next toggle")
    await h.control(setup(0xa1, 1, 0x100, 3), payload)
    await wait(4*MS)
    await h.finish()


@cocotb.test(skip=SHORT)
async def host_setup(dut):
    h = Host(await load(dut, True, "host-setup"))
    await h.control(setup(0x80, 6, 0x100, 8), m.DEVICE[:8], lost=True, busy=2)
    if not BROKEN:
        request = setup(0x80, 6, 0x100, 8)
        await h.begin(request, patience=2)
        await h.setup_stage(request)
        # PATIENCE counts the NAK ending the order, per the corrected
        # host contract. USB does not assign a retry count here.
        for _ in range(2):
            await h.tx(m.token(m.IN, 0))
            await h.reply(m.NAK)
        await h.done(1)
    await h.finish()


@cocotb.test(skip=SHORT or BROKEN)
async def host_out(dut):
    h = Host(await load(dut, True, "host-out"))
    body = h.b.rng.randbytes(19)
    req = setup(0x40, 35, length=len(body))
    await h.chip.write(DATA, BLOCK+40, body)
    await h.begin(req)
    await h.setup_stage(req)
    for n in range(3):
        for answer in ((None, m.ACK) if n == 1 else (m.ACK,)):
            await h.tx(m.token(m.OUT, 0))
            await h.tx(m.data(1 ^ (n & 1), body[n*8:n*8+8]))
            await h.reply(answer)
    await h.tx(m.token(m.IN, 0))
    await h.reply(m.data(1))
    await h.tx(m.ACK, True)
    await h.done(0, len(body))
    await h.finish()


async def polling(dut, name):
    h = Host(await load(dut, True, name))
    await h.init_poll()
    return h


@cocotb.test(skip=BROKEN or SHORT)
async def host_damage(dut):
    h = await polling(dut, "host-damage")
    for i, fault in enumerate(("CRC16", "PID", "stuff", "truncated", "lost")):
        payload = b'\xff\xff' + h.b.rng.randbytes(1)
        good = m.data(i&1, payload)
        bad = {"CRC16": flip(good), "PID": flip(good, 0), "stuff": good,
               "truncated": good[:2], "lost": None}[fault]
        await h.poll()
        first = await h.query()
        await h.reply(bad, damaged=True, stuff=fault != "stuff")
        retry = await h.query()  # an ACK instead of retry is a failure
        print("USB", fault, "retry ns", retry-first, flush=True)
        m.require(abs(retry-first-MS) < MS/2, "retry outside next frame")
        await h.reply(good)
        await h.tx(m.ACK, True)
        await h.done(0, 3, payload)
    await h.poll()
    for _ in range(3):
        await h.query()
        await h.reply(None)
    await h.done(3)
    await h.poll()
    await h.query()
    await h.reply(m.STALL)
    await h.done(2)
    await h.finish()


async def margins(dut, name, cases):
    h = await polling(dut, name)
    for i, (rate, jitter, delay) in enumerate(cases):
        await h.poll()
        await h.query()
        h.b.rate, h.b.jitter = rate, jitter
        print("USB host peer rate offset", rate, "edge ns", jitter, "answer bits", delay, flush=True)
        payload = b'\xff\xff' + h.b.rng.randbytes(6)
        await h.reply(m.data(i&1, payload), delay=delay)
        await h.tx(m.ACK, True)
        await h.done(0, 8, payload)
    await h.finish()


@cocotb.test(skip=BROKEN or SHORT)
async def host_rates(dut):
    await margins(dut, "host-rates", [(r, 0, 3) for r in (-.0149, .0149)])


@cocotb.test(skip=BROKEN or SHORT)
async def host_claim(dut):
    await margins(dut, "host-claim", [(r, 0, 3) for r in (-.0149, .0149, -.049, .049)])


@cocotb.test(skip=BROKEN or SHORT)
async def host_edges(dut):
    await margins(dut, "host-edges", [(0, -119, 3), (0, 119, 3)])


@cocotb.test(skip=BROKEN or SHORT)
async def host_wait(dut):
    await margins(dut, "host-wait", [(0, 0, d) for d in (2.01, 6.49, 15.99)])


@cocotb.test(skip=not SHORT or BROKEN)
async def host_smoke(dut):
    h = Host(await load(dut, True, "host-smoke"))
    await h.control(setup(0x80, 6, 0x100, 8), m.DEVICE[:8])
    await h.finish()
