# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""External USB host and RP2350 service for the chip in device mode."""

from struct import pack

import cocotb

from core_round.usb_pins import BLOCK, BROKEN, DATA, MS, SHORT, expect, load, now, record, wait
from core_round import usb_model as m
from core import usb


def setup(bm, request, value=0, length=0):
    return pack("<BBHHH", bm, request, value, 0, length)


def flip(raw, index=-1):
    damaged = bytearray(raw)
    damaged[index] ^= 128
    return bytes(damaged)


class Device:
    def __init__(self, bus):
        self.b, self.chip = bus, bus.chip
        self.mouse = usb.Mouse()
        self.address = 0

    async def notices(self, required=False):
        seen = (await self.chip.status())["out"] & 3
        if required:
            m.require(seen, "missing processor notification")
        for thread in range(2):
            if seen & (1 << thread):
                await self.chip.receive(thread)

    async def snapshot(self):
        return await self.chip.read(DATA, BLOCK, 72)

    async def reset(self, interrupt=False, short=False):
        before = (await self.snapshot())[2]
        if interrupt:
            await self.b.send(m.token(m.SETUP, self.address))
            cut = m.wave(m.data(0, bytes(8)), now() + 2000)[:23]
            await self.b.drive(cut)
            await wait(m.BIT)
        start = now()
        # A powered function enters Default on reset (§9.1.1). On gates
        # only, shorten both phases to exercise recognition (§7.1.7.5).
        duration = 100000 if short else 10 * MS
        edges = await self.b.drive([(start, m.SE0), (start + duration, None)])
        record(self.b.name, "peer", edges, "reset")
        self.b.last = None
        self.mouse.reset()
        self.address = 0
        if short:
            await self.b.quiet(duration)
            print("USB abbreviated gate reset 100 us, recovery 100 us")
        else:
            await self.idle(10)
            # Subtract at simulator resolution. At 266 ms subtracting
            # float ns directly can make exactly 10 ms look too short.
            begin_ps, end_ps = (round(t*1000) for t, _ in edges)
            m.reset((end_ps-begin_ps)/1000, (round(now()*1000)-end_ps)/1000)
        await self.notices(True)
        block = await self.snapshot()
        m.require(block[2] != before, "reset counter unchanged")
        expect(block[56 if block[0] & 256 else 40] & 255, 255, "reset marker")
        await self.b.quiet(1)

    async def idle(self, ms):
        start = now()
        for i in range(ms):
            await wait(start + (i + .5) * MS - now())
            await self.b.send(b"")
        await self.b.quiet(start + ms * MS - now())

    async def response(self, expected=None):
        raw, _ = await self.b.take(100000, answer=True)
        if expected is not None:
            expect(raw, expected, self.b.name)
        return raw

    async def begin(self, request, address=None):
        await self.b.send(m.token(m.SETUP, self.address if address is None else address))
        await self.b.send(m.data(0, request))
        await self.response(m.ACK)

    async def read_request(self, request):
        await self.notices(True)
        block = await self.snapshot()
        off = 56 if block[0] & 256 else 40
        expect(bytes(v & 255 for v in block[off:off+8]), request, "SETUP RAM")
        return block

    async def reply(self, block, data, tokens=None):
        (place, values), (offset, order) = usb.reply(block, data, tokens)
        if values:
            await self.chip.write(DATA, place, values)
        await self.chip.write(DATA, BLOCK + offset, order)

    async def service(self, request):
        block = await self.read_request(request)
        data, tokens = self.mouse.request(request)
        await self.reply(block, data, tokens)

    async def inp(self, expected, ep=0, address=None):
        await self.b.send(m.token(m.IN, self.address if address is None else address, ep))
        if expected is None:
            await self.b.quiet(20 * m.BIT)
        else:
            await self.response(expected)

    async def out(self, packet, expected=m.ACK, **kw):
        await self.b.send(m.token(m.OUT, self.address))
        await self.b.send(packet, **kw)
        if expected is None:
            await self.b.quiet(20 * m.BIT)
        else:
            await self.response(expected)

    async def exchange(self, gen):
        """Use the independent host generator, serving each setup only after ACK."""
        request = result = None
        started = last = now()
        while True:
            try:
                op = gen.send(result)
            except StopIteration as done:
                return done.value
            result = None
            if isinstance(op, int):
                await self.idle(op)
                self.address = self.mouse.address
                continue
            if op.raw[0] == m.SETUP:
                started = last = now()
                request = True
            await self.b.send(op.raw)
            if op.reply:
                result = await self.response()
                if request is True:
                    expect(result, m.ACK, "SETUP")
                    request = m.parse(op.raw)[1]
                    await self.service(request)
                elif request:
                    length = int.from_bytes(request[6:], "little")
                    if not length:
                        m.require(now() - started <= 50 * MS, "no-data timeout")
                    else:
                        m.require(now() - last <= (50 if result == m.ACK else 500) * MS,
                                  "control phase timeout")
                    last = now()

    async def queue(self, payload):
        expect((await self.chip.read(DATA, BLOCK + 16))[0], 0, "READY")
        await self.chip.write(DATA, BLOCK + 8, usb.report(payload))
        self.mouse.now = payload


def validate_hid(config, report, size):
    """Independently count HID input bits and require a mouse application collection."""
    expect(config[4], 1, "interfaces")
    expect(config[13:15], bytes([1, 3]), "one HID endpoint")
    expect(config[18:20], b'\x09\x21', "HID descriptor")
    expect(config[27:31], b'\x07\x05\x81\x03', "interrupt IN endpoint")
    expect(config[31:33], bytes([size, 0]), "maximum packet")
    expect(report[:6], bytes.fromhex("05 01 09 02 a1 01"), "mouse application")
    i = width = count = total = depth = 0
    while i < len(report):
        tag = report[i]
        n = (0, 1, 2, 4)[tag & 3]
        m.require(i+1+n <= len(report) and tag != 0xfe, "invalid short item")
        value = int.from_bytes(report[i+1:i+1+n], "little")
        i += n+1
        if tag & 252 == 0x74:
            width = value
        elif tag & 252 == 0x94:
            count = value
        elif tag & 252 == 0x80:
            total += width * count
        elif tag == 0xa1:
            depth += 1
        elif tag == 0xc0:
            depth -= 1
            m.require(depth >= 0, "unbalanced collection")
    expect((depth, total), (0, 24), "mouse input report")
    m.require(3 <= size <= 8, "endpoint capacity")


@cocotb.test(skip=BROKEN or SHORT)
async def device_enumerate(dut):
    b = await load(dut, False, "device-enumerate")
    d, host = Device(b), m.Host()
    await d.reset()
    address = b.rng.randrange(1, 128)
    device, config, report, current = await d.exchange(host.enumerate(address))
    expect(device[17], 1, "one configuration")
    expect(len(current), 3, "GET_REPORT length")
    validate_hid(config, report, host.size)
    expect(await d.exchange(host.control(0x80, 8, length=1)), bytes([1]), "configuration")
    if config[15] == 1:
        expect(config[16], 2, "boot mouse")
        for protocol in (1, 0, 1):
            if protocol != 1 or d.mouse.protocol != 1:
                await d.exchange(host.control(0x21, 11, protocol))
            expect(await d.exchange(host.control(0xa1, 3, length=1)), bytes([protocol]), "protocol")
    await d.begin(setup(0x21, 10))
    await d.service(setup(0x21, 10))
    await b.send(m.token(m.IN, address))
    idle = await d.response()
    m.require(idle in (m.STALL, m.data(1)), "SET_IDLE")
    if idle != m.STALL:
        await b.send(m.ACK)
    expect(await d.exchange(host.poll()), None, "empty interrupt")
    for x in (1, 2):
        payload = bytes([x]) + b.rng.randbytes(2)
        await d.queue(payload)
        if x == 1:
            await d.idle(host.interval)
            await d.inp(m.data(0, payload), 1)  # deliberately lose the ACK
            await d.idle(host.interval)
            await d.inp(m.data(0, payload), 1)
            await b.send(flip(m.ACK), damaged=True)
        expect(await d.exchange(host.poll()), payload, "interrupt")
        await d.notices(True)
        expect(await d.exchange(host.control(0xa1, 1, 0x100, length=3)), payload, "GET_REPORT")
    await d.reset(interrupt=True)
    host = m.Host()  # the external host must also forget the previous address
    await d.inp(None, 1, address)
    await d.inp(None, 1, 0)
    expect(await d.exchange(host.control(0x80, 8, length=1)), bytes([0]), "reset configuration")
    expect(await d.exchange(host.control(0x80, 6, 0x100, length=8)), device[:8], "after reset")
    await b.finish()


@cocotb.test(skip=BROKEN or SHORT)
async def device_control(dut):
    b = await load(dut, False, "device-control")
    d = Device(b)
    await d.reset(short=SHORT)
    addr = b.rng.randrange(1, 128)
    req = setup(0, 5, addr)
    await d.begin(req)
    await d.inp(m.NAK)
    await d.idle(45)  # processor has not even consumed the mailbox
    await d.inp(m.NAK)
    await d.service(req)
    await d.inp(m.data(1))
    await b.quiet(20*m.BIT)
    await d.inp(None, address=addr)
    await d.inp(m.data(1))
    await b.send(m.ACK)
    await d.idle(1)
    await wait(725000)
    d.address = addr
    await d.inp(None, address=0)
    await d.inp(None, ep=1)
    await d.begin(setup(0x80, 0xfe, length=1))
    await d.service(setup(0x80, 0xfe, length=1))
    await d.inp(m.STALL)
    req = setup(0xc0, 37, length=32)
    await d.begin(req)
    old = await d.read_request(req)
    await d.reply(old, b'0123456789ABCDEF')
    await d.inp(m.data(1, b'01234567'))
    await b.send(m.ACK)
    newer = setup(0xc0, 38, length=25)
    await d.begin(newer)  # replace the transfer midway
    await d.reply(old, b'expired')
    await d.inp(m.NAK)
    await d.reply(await d.read_request(newer), b'abcdefgh')
    for packet in (m.data(1, b'abcdefgh'), m.data(0)):
        await d.inp(packet)
        await b.send(m.ACK)
    await d.out(m.data(1))
    await d.out(m.data(1))  # lost status ACK
    await b.finish()


@cocotb.test(skip=BROKEN or SHORT)
async def device_out(dut):
    b = await load(dut, False, "device-out")
    d = Device(b)
    await d.reset(short=SHORT)
    payload = b.rng.randbytes(64)
    req = setup(0x40, 31, length=len(payload))
    await d.begin(req)
    block = await d.read_request(req)
    for i in range(0, len(payload), 8):
        packet = m.data(1 ^ ((i//8) & 1), payload[i:i+8])
        if i == 0:
            await d.out(flip(packet), None, damaged=True)
        await d.out(packet)
        await d.out(packet)
        await d.notices(True)
        expect((await d.chip.read(DATA, BLOCK + 1))[0], i+8, "duplicate OUT count")
    expect(bytes(v & 255 for v in await d.chip.read(DATA, BLOCK+72, 64)), payload, "OUT RAM")
    await d.inp(m.NAK)
    await d.reply(block, b'')
    await d.inp(m.data(1))
    await b.send(m.ACK)
    await b.finish()


@cocotb.test(skip=SHORT)
async def device_damage(dut):
    b = await load(dut, False, "device-damage")
    d = Device(b)
    await d.reset(short=SHORT)
    req = setup(0xc0, 0xff, 0xffff, 8)
    packet = m.data(0, req)
    if not BROKEN:
        before = (await d.snapshot())[0] & 0xff00
        for address, raw, stuff in ((1, packet, True), (0, flip(packet), True),
                                    (0, flip(packet, 0), True), (0, packet, False),
                                    (0, m.data(0, req[:-1]), True)):
            await b.send(m.token(m.SETUP, address))
            await b.send(raw, stuff=stuff, damaged=True)
            await b.quiet(20*m.BIT)
            expect((await d.snapshot())[0] & 0xff00, before, "damaged SETUP changed state")
    await d.begin(req)
    payload = bytes.fromhex("ffff00f0f8ff80ff")
    await d.reply(await d.read_request(req), payload)
    token = m.token(m.IN, 0)
    for bad in (flip(token), flip(token, 0), token[:2], m.token(m.IN, 127), m.token(m.IN, 0, 7)):
        await b.send(bad, damaged=True)
        await b.quiet(20*m.BIT)
    await d.inp(m.data(1, payload))
    await b.send(m.ACK)
    await d.out(m.data(1))
    await b.finish()


@cocotb.test(skip=not SHORT or BROKEN)
async def device_smoke(dut):
    b = await load(dut, False, "device-smoke")
    d = Device(b)
    await d.reset(short=SHORT)
    req = setup(0x80, 6, 0x100, 8)
    await d.begin(req)
    await d.inp(m.NAK)
    await d.service(req)
    await b.send(m.token(m.IN, 0))
    packet = await d.response()
    expect(packet[:3], b'\x4b\x12\x01', "descriptor")
    expect(len(packet), 11, "descriptor length")
    await b.send(m.ACK)
    await d.out(m.data(1))
    await b.finish()


@cocotb.test(skip=BROKEN or SHORT)
async def device_wait(dut):
    """Infer the ACK acceptance window from the next data PID and contents."""
    b = await load(dut, False, "device-wait")
    d = Device(b)
    await d.reset(short=SHORT)
    req = setup(0xc0, 0x55, length=16)
    for delay, accepted in ((2.01, True), (7.49, True), (15.99, True), (18.01, False),
                            (16.8, True), (17.6, False)):
        await d.begin(req)
        payload = b.rng.randbytes(16)
        await d.reply(await d.read_request(req), payload)
        first = m.data(1, payload[:8])
        await d.inp(first)
        await b.send(m.ACK, delay=delay)
        await b.quiet(20*m.BIT)
        print("USB device ACK at", delay, "bits, expect advance", accepted, flush=True)
        await d.inp(m.data(0, payload[8:]) if accepted else first)
        await b.quiet(20*m.BIT)
    await b.finish()


async def receive_margin(d, cases):
    b = d.b
    await d.reset()
    for rate, jitter in cases:
        b.rate, b.jitter = rate, jitter
        print("USB device peer rate offset", rate, "edge ns", jitter, flush=True)
        request = setup(0xc0, 0xff, 0xffff, 8)
        await d.begin(request)
        payload = b.rng.randbytes(8)
        await d.reply(await d.read_request(request), payload)
        await d.inp(m.data(1, payload))
        await b.send(m.ACK)
        await d.out(m.data(1))
    await b.finish()


@cocotb.test(skip=BROKEN or SHORT)
async def device_rates(dut):
    await receive_margin(Device(await load(dut, False, "device-rates")),
                         [(r, 0) for r in (-.00049, .00049)])


@cocotb.test(skip=BROKEN or SHORT)
async def device_claim(dut):
    await receive_margin(Device(await load(dut, False, "device-claim")),
                         [(r, 0) for r in (-.00049, .00049, -.049, .049)])


@cocotb.test(skip=BROKEN or SHORT)
async def device_edges(dut):
    await receive_margin(Device(await load(dut, False, "device-edges")), [(0, -119), (0, 119)])
