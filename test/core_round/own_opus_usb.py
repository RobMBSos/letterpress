# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Quick tests of usb (tools/core/) by its own author. They are not the judges of the round. The packets and their times are read by
test/standards.py. test/core_round/own_opus.sh runs them, SEED and WRONG as in own_opus.py."""

from collections import Counter

import cocotb
from cocotb.triggers import Event, ReadOnly, Timer

from own_opus import DATA, MAILBOX, MS, NS, SEED, US, WRONG, answer, draw, fresh, ps, thin  # noqa: F401
import standards as s
import tape as keep
import usb

BIT = 1e12 / 1.5e6                              # ps
NAMES = {v: k for k, v in usb.PIDS.items()}
BLOCK = 64


def line(pid, what):
    """A packet as the decoder of sigrok writes it."""
    if pid in (s.IN, s.OUT, s.SETUP):
        return f"{NAMES[pid]} ADDR {what[0]} EP {what[1]}"
    return NAMES.get(pid, pid) + ("" if pid not in (s.DATA0, s.DATA1) else "".join([" [", *(f" {byte:02X}" for byte in what), " ]"]))


def readings(bus, requests):
    """Two judges: whole requests as (setup, data or None for a STALL) or reports, asked by the test, and every packet of the wires."""
    asked = []
    for setup, data in requests:
        text = lambda some: "".join(f" {byte:02X}" for byte in some or b"")
        if setup:
            asked.append(f"SETUP {'in' if setup[0] & 0x80 else 'out'}: [{text(setup)} ][{text(data)} ] : {'STALL' if data is None else 'ACK'}")
        else:
            asked.append(f"BULK in: [{text(data)} ] : ACK")
    wires = {"signalling": "low-speed"}
    stack = [["usb_signalling", {"dp": 0, "dm": 1, **wires}], ["usb_packet", wires]]
    whole = {"stack": [*stack, ["usb_request", {}]], "show": "usb_request", "expect": asked}
    return [{**keep.usb(0, 1, bus.lines), "stack": stack}, whole]


class Bus:
    """D+ on P0 and D- on P1. Hears every packet, and says packets from outside of the chip."""

    def __init__(self, dut, rng, rate=1.0, shake=0):
        self.dut, self.rng, self.rate, self.shake = dut, rng, rate, shake
        dut.pull.value = 0xFE                   # D- is pulled up: a device of low speed
        self.level, self.trace, self.packets, self.alive, self.new, self.mine = "J", [], [], [], Event(), False
        self.edge = 0                           # the last time that both low became J
        self.lows, self.fell, self.lines = [], 0, []
        cocotb.start_soon(self.run())

    async def run(self):
        while True:
            await self.dut.bus.value_change
            await ReadOnly()
            level = {1: "K", 2: "J", 0: "0"}.get(int(self.dut.bus.value) & 3, "both high")
            if level == self.level:
                continue
            self.level = level
            self.trace.append((ps() / NS, level))
            if level == "0":
                self.fell = ps()
            if level == "J" and len(self.trace) > 1 and self.trace[-2][1] == "0":
                trace, self.trace, self.edge = self.trace, [], ps()
                if len(trace) == 2:
                    self.alive.append((ps(), ps() - self.fell))
                elif not self.mine:
                    self.packets.append((trace[0][0] * NS, self.read(trace), ps()))
                    self.lines.append(line(*self.packets[-1][1]))
                    self.new.set()

    def read(self, trace):
        try:
            return s.usb_read(s.usb_packet(trace)[0])
        except Exception as error:              # noqa: BLE001
            return "damaged", str(error)

    async def say(self, bits, hurt=None):
        """Says one packet. hurt(wave) may change its edges."""
        wave = s.usb_wave(bits, self.rate, lambda: self.rng.uniform(-self.shake, self.shake))
        wave = hurt(wave) if hurt else wave
        try:
            self.lines.append(line(*s.usb_read(bits)))
        except s.Wrong:                         # damaged on purpose, and never on a tape
            self.lines.append("damaged")
        self.mine, start = True, ps()
        await self.play(wave, start)
        self.mine, self.trace = False, []

    async def play(self, wave, start):
        for at, level in wave:
            await Timer(max(1, start + round(at * NS) - ps()), "ps")
            self.dut.ext_o.value = {"K": 1, "J": 2}.get(level, 0)
            self.dut.ext_oe.value = 0 if level == "Z" else 3
        await Timer(1, "ns")

    async def keep_alive(self):
        """Both low for two bits. It means nothing."""
        self.mine = True
        await self.play([(0, "0"), (2 * BIT / NS, "J"), (3 * BIT / NS, "Z")], ps())
        self.mine, self.trace = False, []

    async def next(self, bits=18):
        """The next packet of the chip, if it begins within so many bits after the last end."""
        end = self.edge + bits * BIT
        while not self.packets:
            if ps() > end and not self.trace:
                return None
            await Timer(200, "ns")
        return self.packets.pop(0)


class SoftHost:
    def __init__(self, bus):
        self.bus, self.gaps, self.seen, self.address = bus, [], Counter(), 0

    async def rest(self, bits=None):
        await Timer(round((bits or self.bus.rng.uniform(2.1, 7)) * BIT), "ps")

    async def hear(self):
        got = await self.bus.next()
        if got is None:
            return None, None
        start, (pid, data), _ = got
        gap = (start - self.before) / BIT
        self.gaps.append(gap)
        assert pid != "damaged", data
        assert 2 <= gap <= 6.5, f"the device answers after {gap:.2f} bits"
        self.seen[NAMES[pid]] += 1
        return NAMES[pid], data

    async def into(self, endpoint=0, acknowledge=True, address=None):
        """An IN. Gives (name, data)."""
        if self.bus.rng.random() < 0.3:
            await self.bus.keep_alive()
            await self.rest()
        await self.bus.say(s.usb_token(s.IN, self.address if address is None else address, endpoint))
        self.before = self.bus.edge
        name, data = await self.hear()
        if name in ("DATA0", "DATA1") and acknowledge:
            await self.rest()
            await self.bus.say(s.bits_of([s.ACK]))
        await self.rest(20 if not (name and acknowledge) else None)
        return name, data

    async def out(self, pid, toggle, data, hurt=None, bits=None, address=None):
        await self.bus.say(s.usb_token(pid, self.address if address is None else address, 0))
        await self.rest()
        await self.bus.say(bits or s.usb_data(usb.PIDS[toggle], bytes(data)), hurt)
        self.before = self.bus.edge
        name, _ = await self.hear()
        await self.rest(None if name else 20)
        return name

    async def many(self, act, most=400):
        for _ in range(most):
            got = await act()
            if (got[0] if isinstance(got, tuple) else got) != "NAK":
                return got
            await Timer(self.bus.rng.randrange(1, 100), "us")
        raise AssertionError("NAK for ever")

    async def control(self, setup, data=b""):
        """A whole control transfer. Gives the bytes, or None after a STALL."""
        assert await self.out(s.SETUP, "DATA0", setup) == "ACK"
        length, toggle, back = setup[6] | setup[7] << 8, 1, b""
        if setup[0] & 0x80 and length:
            while len(back) < length:
                name, part = await self.many(self.into)
                if name == "STALL":
                    return None
                assert name == f"DATA{toggle}", f"{name}, asked was DATA{toggle}"
                toggle, back = 1 - toggle, back + part
                if len(part) < 8:
                    break
            assert await self.many(lambda: self.out(s.OUT, "DATA1", b"")) == "ACK"
            return back
        for k in range(0, len(data), 8):
            name = await self.many(lambda: self.out(s.OUT, f"DATA{toggle}", data[k : k + 8]))
            if name == "STALL":
                return None
            assert name == "ACK"
            toggle = 1 - toggle
        name, part = await self.many(self.into)
        if name == "STALL":
            return None
        assert (name, part) == ("DATA1", b"")
        return b""


class Processor:
    """The host of the chip behind the device."""

    def __init__(self, chip, slow=0):
        self.chip, self.mouse, self.slow, self.setups, self.resets, self.over = chip, usb.Mouse(), slow, 0x100, 0, False
        self.requests, self.reports, self.words = [], [], []
        cocotb.start_soon(self.run())

    async def run(self):
        while not self.over:
            if self.words:
                await self.chip.write(DATA, BLOCK + usb.REPORT, self.words[0])
                self.words.pop()
            box = (await self.chip.status())["out"]
            if not box & 3:
                if self.reports and self.mouse.configuration:
                    if not (await self.chip.read(DATA, BLOCK + usb.READY))[0]:
                        await self.chip.write(DATA, BLOCK + usb.REPORT, usb.report(self.reports.pop(0)))
                await Timer(2, "us")
                continue
            for thread in (0, 1):
                if box >> thread & 1:
                    await self.chip.read(MAILBOX, thread)
            block = await self.chip.read(DATA, BLOCK, 72)
            if block[usb.RESETS] != self.resets:
                self.resets = block[usb.RESETS]
                self.mouse.reset()
            if block[usb.SETUPS] == self.setups:
                continue
            self.setups = block[usb.SETUPS]
            at = usb.REQUEST + 16 * (self.setups >> 8 & 1)
            setup = block[at : at + 8]
            if setup[0] == 0xFF:
                continue
            self.requests.append(bytes(setup))
            if self.slow:
                await Timer(self.slow, "us")
            data, tokens = self.mouse.request(setup)
            for at, words in usb.reply(block, data, tokens):
                if words:
                    await self.chip.write(DATA, at if at == 256 else BLOCK + at, words)

    async def put(self, words):
        """Writes to REPORT. Only one task may use the SPI of the chip."""
        self.words.append(words)
        while self.words:
            await Timer(1, "us")


def get(kind, value, index, length):
    return bytes([kind, 6, value & 255, value >> 8, index, 0, length & 255, length >> 8])


REQUESTS = (                                    # (setup, data that come back, or None for a STALL), one after the other
    ([0x80, 0, 0, 0, 0, 0, 2, 0], b"\0\0"),
    ([0x81, 0, 0, 0, 0, 0, 2, 0], b"\0\0"),
    ([0x81, 10, 0, 0, 0, 0, 1, 0], b"\0"),
    ([0xA1, 3, 0, 0, 0, 0, 1, 0], b"\1"),
    ([0x21, 11, 0, 0, 0, 0, 0, 0], b""),        # SET_PROTOCOL to the one of the start
    ([0xA1, 3, 0, 0, 0, 0, 1, 0], b"\0"),
    ([0x21, 10, 0, 0, 0, 0, 0, 0], b""),        # SET_IDLE for ever
    ([0x21, 10, 0, 4, 0, 0, 0, 0], None),       # and with a time
    ([0xA1, 1, 0, 1, 0, 0, 8, 0], bytes(3)),
    ([2, 3, 0, 0, 0x81, 0, 0, 0], b""),         # halt endpoint 1
    ([0x82, 0, 0, 0, 0x81, 0, 2, 0], b"\1\0"),
    ([2, 1, 0, 0, 0x81, 0, 0, 0], b""),
    ([0x82, 0, 0, 0, 0x81, 0, 2, 0], b"\0\0"),
    ([0x82, 12, 0, 0, 0x81, 0, 2, 0], None),    # SYNCH_FRAME
    ([0x81, 6, 0, 0x21, 0, 0, 9, 0], usb.Mouse.HID),
    ([0, 9, 0, 0, 0, 0, 0, 0], b""),
    ([0x81, 10, 0, 0, 0, 0, 1, 0], None),       # only with a configuration
    ([0x80, 8, 0, 0, 0, 0, 1, 0], b"\0"),
)


async def reset(bus, ms=10):
    bus.dut.ext_o.value, bus.dut.ext_oe.value = 0, 3
    await Timer(ms * 1000, "us")
    bus.dut.ext_o.value = 2
    await Timer(667, "ns")
    bus.dut.ext_oe.value = 0
    await Timer(100, "us")
    bus.trace, bus.alive = [], []


async def attach(dut, rng, rate, shake, slow=0):
    chip = await fresh(dut, usb.device(broken=WRONG))
    bus = Bus(dut, rng, rate, shake)
    await Timer(5, "us")
    return chip, bus, SoftHost(bus), Processor(chip, slow)


@cocotb.test()
@cocotb.parametrize(rate=[1.0, 0.99, 1.01], slow=[0, 300])
async def usb_device_enumerates(dut, rate, slow):
    rng = draw(f"enumerate {rate} {slow}")
    chip, bus, host, processor = await attach(dut, rng, rate, rng.choice((0, 40)), slow)
    assert (await host.into())[0] is None, "an answer before the first reset"
    await reset(bus, 10 if rate == 1.0 else 1)
    mouse = usb.Mouse
    assert await host.control(get(0x80, 0x100, 0, 64)) == mouse.DEVICE
    assert await host.control([0, 5, 77, 0, 0, 0, 0, 0]) == b""
    assert (await host.into())[0] is None, "the old address still answers"
    host.address = 77
    await Timer(200, "us")
    assert await host.control(get(0x80, 0x100, 0, 18)) == mouse.DEVICE
    assert await host.control(get(0x80, 0x100, 0, 8)) == mouse.DEVICE[:8]
    assert await host.control(get(0x80, 0x200, 0, 9)) == mouse.CONFIGURATION[:9]
    assert await host.control(get(0x80, 0x200, 0, 255)) == mouse.CONFIGURATION
    assert await host.control(get(0x80, 0x300, 0, 255)) is None
    assert (await host.into(1))[0] is None, "endpoint 1 before SET_CONFIGURATION"
    assert await host.control([0, 9, 1, 0, 0, 0, 0, 0]) == b""
    assert await host.control(get(0x81, 0x2200, 0, 200)) == mouse.REPORT
    assert await host.control([0x21, 10, 0, 0, 0, 0, 0, 0]) == b""
    assert await host.control([0xA1, 1, 0, 1, 0, 0, 3, 0]) == bytes(3)
    assert await host.control([0x80, 8, 0, 0, 0, 0, 1, 0]) == b"\1"
    assert await host.into(1) == ("NAK", None)
    want = [bytes(rng.randrange(256) for _ in range(3)) for _ in range(5)]
    processor.reports += want
    toggle = 0
    for k, report in enumerate(want):
        await Timer(60, "us")
        if k == 2:                              # the acknowledge is lost: the same again
            assert await host.many(lambda: host.into(1, acknowledge=False)) == (f"DATA{toggle}", report)
        name, data = await host.many(lambda: host.into(1))
        assert (name, data) == (f"DATA{toggle}", report)
        toggle = 1 - toggle
    await Timer(60, "us")
    assert await host.into(1) == ("NAK", None)
    assert dut.clash.value == 0
    dut._log.info(f"GAPS {min(host.gaps):.2f} to {max(host.gaps):.2f} bits, {dict(host.seen)}")
    await reset(bus, 1)                         # a reset forgets all
    assert (await host.into())[0] is None
    host.address = 0
    assert await host.control(get(0x80, 0x100, 0, 18)) == mouse.DEVICE
    processor.over = True


@cocotb.test()
async def usb_device_damage(dut):
    """Damaged packets, lost ones, wrong addresses, repeated SETUP and OUT. Nothing of it may be answered or change anything."""
    rng = draw("damage")
    chip, bus, host, processor = await attach(dut, rng, 1.003, 20)
    await reset(bus, 1)
    want = usb.Mouse.DEVICE

    def flip(bits):
        k = rng.randrange(8, len(bits))
        return [b ^ (i == k) for i, b in enumerate(bits)]

    for turn in range(30):
        kind = turn % 7
        setup = get(0x80, 0x100, 0, 18)
        good = s.usb_data(s.DATA0, setup)
        if kind == 0:
            assert await host.out(s.SETUP, "DATA0", setup, bits=flip(good)) is None
        elif kind == 1:                         # a wrong name
            assert await host.out(s.SETUP, "DATA0", setup, bits=[good[0] ^ 1, *good[1:]]) is None
        elif kind == 2:                         # the end is cut off
            cut = rng.randrange(12, 60)
            assert await host.out(s.SETUP, "DATA0", setup, bits=good[:cut]) is None
        elif kind == 3:
            assert await host.out(s.SETUP, "DATA0", setup, address=rng.randrange(1, 128)) is None
        elif kind == 4:                         # a token with a wrong check sum, and the data after it
            await bus.say(flip(s.usb_token(s.SETUP, 0, 0)))
            await host.rest()
            await bus.say(good)
            host.before = bus.edge
            assert await host.hear() == (None, None)
        elif kind == 5:                         # a token and no data, the next token 18 bits later
            await bus.say(s.usb_token(s.SETUP, 0, 0))
            await Timer(round(rng.uniform(18.1, 22) * BIT) - round(1 * BIT), "ps")
        else:                                   # seven ones
            def still(wave):
                k = rng.randrange(6, len(wave) - 6)
                return [e for e in wave if not wave[k][0] <= e[0] < wave[k][0] + 8 * 667 or e[1] in "0Z"]
            got = await host.out(s.SETUP, "DATA0", setup, hurt=still)
            assert got is None, f"{got}"
        assert await host.control(setup) == want, f"turn {turn}"
    assert processor.requests == [bytes(setup)] * 30, len(processor.requests)
    assert dut.clash.value == 0
    # OUT data: a repeated packet is acknowledged and not taken twice
    data = bytes(rng.randrange(256) for _ in range(19))
    processor.over = True
    await Timer(200, "us")
    assert await host.out(s.SETUP, "DATA0", [0x21, 9, 0, 2, 0, 0, 19, 0]) == "ACK"
    for k, toggle in ((0, 1), (0, 1), (8, 0), (16, 1), (16, 1)):
        assert await host.out(s.OUT, f"DATA{toggle}", data[k : k + 8]) == "ACK"
    block = await chip.read(DATA, BLOCK, 100)
    assert block[usb.COUNT] == 19 and bytes(block[usb.TAKEN : usb.TAKEN + 19]) == data
    assert await host.into() == ("NAK", None)
    for at, words in usb.reply(block, b""):
        if words:
            await chip.write(DATA, BLOCK + at, words)
    assert await host.into() == ("DATA1", b"")
    # a refused one, and the next SETUP goes on
    assert await host.out(s.SETUP, "DATA0", [0x21, 9, 0, 2, 0, 0, 19, 0]) == "ACK"
    for at, words in usb.reply(await chip.read(DATA, BLOCK, 72), None):
        if words:
            await chip.write(DATA, BLOCK + at, words)
    assert await host.out(s.OUT, "DATA1", data[:8]) == "STALL"
    assert await host.into() == ("STALL", None)
    assert await host.out(s.SETUP, "DATA0", [0x21, 9, 0, 2, 0, 0, 19, 0]) == "ACK"
    assert await host.into() == ("NAK", None)
    dut._log.info(f"GAPS {min(host.gaps):.2f} to {max(host.gaps):.2f} bits, {dict(host.seen)}")


@cocotb.test()
async def usb_device_ends(dut):
    """Data that end with a full packet, an early status, a SETUP in the middle of another transfer, short lows, and how long the chip
    waits: 16 bits have to be enough for the far end, and after 18 it is too late."""
    rng = draw("ends")
    chip, bus, host, processor = await attach(dut, rng, 0.998, 0)
    await reset(bus, 1)
    data = bytes(rng.randrange(256) for _ in range(40))
    processor.mouse.request = lambda setup: (data[: min(setup[2], setup[6])], None)
    for size, asked in ((8, 64), (16, 17), (24, 24), (40, 255), (0, 5), (3, 2)):
        before = host.seen["DATA0"] + host.seen["DATA1"]
        assert await host.control([0xC0, 1, size, 0, 0, 0, asked, 0]) == data[: min(size, asked)]
        count = min(size, asked)
        assert host.seen["DATA0"] + host.seen["DATA1"] - before == -(-count // 8) + (count < asked and count % 8 == 0)
    for _ in range(4):                          # stop somewhere, and begin again
        assert await host.out(s.SETUP, "DATA0", [0xC0, 1, 40, 0, 0, 0, 40, 0]) == "ACK"
        for k in range(rng.randrange(1, 5)):
            assert await host.many(host.into) == (f"DATA{1 - k % 2}", data[8 * k : 8 * k + 8])
        if rng.random() < 0.5:
            assert await host.out(s.OUT, "DATA1", b"") == "ACK"
        assert await host.control([0xC0, 1, 11, 0, 0, 0, 64, 0]) == data[:11]
    dut.ext_o.value, dut.ext_oe.value = 0, 3    # too short for a reset
    await Timer(40, "us")
    dut.ext_oe.value = 0
    await Timer(10, "us")
    bus.trace = []
    assert await host.control([0xC0, 1, 11, 0, 0, 0, 64, 0]) == data[:11]
    # the acknowledge comes late
    for bits, taken in ((14, True), (15.9, True), (18.05, False), (19, False)):
        assert await host.out(s.SETUP, "DATA0", [0xC0, 1, 40, 0, 0, 0, 40, 0]) == "ACK"
        first = await host.many(lambda: host.into(acknowledge=False))
        await bus.say(s.usb_token(s.IN, 0, 0))
        host.before = bus.edge
        assert await host.hear() == first       # not acknowledged: the same again
        await Timer(round(bits * BIT) - (ps() - bus.edge), "ps")
        await bus.say(s.bits_of([s.ACK]))
        await host.rest(20)
        assert (await host.into())[1] == data[8 * taken : 8 * taken + 8], f"an acknowledge after {bits} bits"
    # and the data after a token
    for bits, taken in ((14, True), (15.9, True), (18.05, False), (19, False)):
        await bus.say(s.usb_token(s.SETUP, 0, 0))
        await Timer(round(bits * BIT) - (ps() - bus.edge), "ps")
        await bus.say(s.usb_data(s.DATA0, bytes([0xC0, 1, 3, 0, 0, 0, 3, 0])))
        host.before = bus.edge
        assert (await host.hear())[0] == ("ACK" if taken else None), f"data after {bits} bits"
        await host.rest(20)
    assert dut.clash.value == 0
    processor.over = True


@cocotb.test()
async def usb_device_requests(dut):
    """The standard and class requests from the side of the device, and a halted endpoint."""
    rng = draw("requests")
    chip, bus, host, processor = await attach(dut, rng, 1.002, 40)
    await reset(bus, 1)
    assert await host.control([0, 5, 19, 0, 0, 0, 0, 0]) == b""
    host.address = 19
    assert await host.control([0, 9, 1, 0, 0, 0, 0, 0]) == b""
    for setup, want in REQUESTS:
        got = await host.control(setup)
        assert got == want, f"{bytes(setup).hex(' ')}: {got}, asked was {want}"
    assert await host.control([0, 9, 1, 0, 0, 0, 0, 0]) == b""
    await processor.put(usb.report(None))
    assert await host.into(1) == ("STALL", None)
    assert await host.control([2, 1, 0, 0, 0x81, 0, 0, 0]) == b""
    await processor.put(usb.report(b"abcdefgh"))
    assert await host.into(1) == ("DATA0", b"abcdefgh")
    assert dut.clash.value == 0
    processor.over = True


@cocotb.test()
async def usb_device_window(dut):
    """How late the acknowledge or the data after a token may come: never refused up to 16 bits, never taken after 18."""
    rng = draw("window")
    chip, bus, host, processor = await attach(dut, rng, 1.0, 0)
    await reset(bus, 1)
    processor.mouse.request = lambda setup: (bytes(range(40)), None) if setup[0] & 0x80 else (b"", None)

    async def late(bits):
        await Timer(round(bits * BIT) - (ps() - bus.edge), "ps")

    async def acknowledge(bits):
        assert await host.out(s.SETUP, "DATA0", [0xC0, 1, 40, 0, 0, 0, 40, 0]) == "ACK"
        assert (await host.many(lambda: host.into(acknowledge=False)))[0] == "DATA1"
        await bus.say(s.usb_token(s.IN, 0, 0))
        host.before = bus.edge
        assert (await host.hear())[0] == "DATA1"
        await late(bits)
        await bus.say(s.bits_of([s.ACK]))
        await host.rest(20)
        return (await host.into())[0] == "DATA0"

    async def setup(bits):
        await bus.say(s.usb_token(s.SETUP, 0, 0))
        await late(bits)
        await bus.say(s.usb_data(s.DATA0, bytes([0xC0, 1, 3, 0, 0, 0, 3, 0])))
        host.before = bus.edge
        got = (await host.hear())[0]
        await host.rest(20)
        return got == "ACK"

    async def out(bits):
        assert await host.out(s.SETUP, "DATA0", [0x40, 1, 0, 0, 0, 0, 8, 0]) == "ACK"
        await host.rest(400)
        await bus.say(s.usb_token(s.OUT, 0, 0))
        await late(bits)
        await bus.say(s.usb_data(s.DATA1, bytes(8)))
        host.before = bus.edge
        got = (await host.hear())[0]
        await host.rest(20)
        return got is not None

    for act in (acknowledge, setup, out):
        taken, lost = [], []
        for k in range(48):
            bits = 15.6 + (k * 7 % 48) / 16 + rng.random() / 16
            (taken if await act(bits) else lost).append(bits)
        dut._log.info(f"MEASURED {act.__name__}: the last taken {max(taken):.2f}, the first lost {min(lost):.2f} bits")
        assert max(taken) < 18 and min(lost) > 16, act.__name__
    assert dut.clash.value == 0
    processor.over = True


FAR = [(1.0, 80), (1.0, 120), (1.0, 150), (1.0, 180), (1.0, 220), (0.985, 80), (1.015, 80),
       (0.95, 0), (1.05, 0), (0.93, 0), (1.07, 0), (0.9, 0), (1.1, 0), (0.87, 0), (1.13, 0)]                    # fmt: skip


@cocotb.test()
@cocotb.parametrize(half=[0, 1])
async def usb_device_far(dut, half):
    """How far from the right rate and how unsteady the host may be, as (rate, ns that every edge is off at most). Up to 120 ns, and at
    5 % without it, every transfer has to be right. What happens after that is only measured."""
    rng = draw(f"far {half}")
    chip, bus, host, processor = await attach(dut, rng, 1.0, 0)
    await reset(bus, 1)
    for bus.rate, bus.shake in FAR[half::2]:
        good = 0
        for _ in range(6):
            try:
                good += await host.control(get(0x80, 0x200, 0, 34)) == usb.Mouse.CONFIGURATION
            except AssertionError:
                await host.rest(300)
                bus.packets, bus.trace = [], []
        dut._log.info(f"MEASURED device, {bus.rate} and {bus.shake} ns: {good} of 6 transfers")
        assert good == 6 or bus.shake > 120 or abs(bus.rate - 1) > 0.051
    processor.over = True


def some_requests(rng):
    mouse = usb.Mouse
    return [(get(0x80, 0x100, 0, 64), mouse.DEVICE), (get(0x80, 0x200, 0, 255), mouse.CONFIGURATION), (get(0x80, 0x300, 0, 4), None),
            (get(0x80, 0x100, 0, 8), mouse.DEVICE[:8])]                                             # fmt: skip


@cocotb.test()
async def usb_device_tape(dut):
    """An enumeration and reports for the decoders of sigrok."""
    rng = draw("device tape")
    chip, bus, host, processor = await attach(dut, rng, 1.0, 0)
    await reset(bus, 1)
    reel, bus.lines = await keep.start(dut), []
    await Timer(20, "us")
    asked = [([0, 5, 77, 0, 0, 0, 0, 0], b"")]
    assert await host.control(asked[0][0]) == b""
    host.address = 77
    for setup, want in [*some_requests(rng), ([0, 9, 1, 0, 0, 0, 0, 0], b""), (get(0x81, 0x2200, 0, 200), usb.Mouse.REPORT)]:
        assert await host.control(setup) == want
        asked.append((setup, want))
    for _ in range(3):
        report = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 9)))
        processor.reports.append(report)
        assert (await host.many(lambda: host.into(1)))[1] == report
        asked.append((None, report))
    await Timer(20, "us")
    await keep.stop(dut, reel, "usb_device", readings(bus, asked))
    thin(reel, 4)
    processor.over = True


# ---- The chip is the host --------------------------------------------------------------------------------------


class SoftDevice:
    """A mouse at the far end. `trouble` gives what goes wrong with a packet of it: "", "nak", "silent", "damaged", "late"."""

    def __init__(self, bus, trouble=lambda kind: ""):
        self.bus, self.trouble, self.mouse, self.gaps, self.log = bus, trouble, usb.Mouse(), [], []
        self.reports, self.over, self.setup, self.taken, self.next, self.wrong = [], False, None, b"", None, []
        self.address, self.stall = 0, False                 # stall: endpoint 1 says STALL after the next report
        cocotb.start_soon(self.run())

    async def run(self):
        bus = self.bus
        while not self.over:
            if not bus.packets:
                bus.new.clear()
                await bus.new.wait()
            start, (pid, what), end = bus.packets.pop(0)
            if pid == "damaged":
                self.wrong.append(what)
                continue
            if pid in (s.SETUP, s.OUT):
                data = await self.after(end, 16)
                if data is None or data[0] not in (s.DATA0, s.DATA1):
                    self.wrong.append(f"no data after a token: {data}")
                elif what[0] == self.address:
                    await self.took(pid, *data)
            elif pid == s.IN and what[0] == self.address:
                await self.give(what[1])
            elif pid != s.IN:
                self.wrong.append(f"{NAMES[pid]} at the wrong place")

    async def after(self, end, bits):
        got = await self.bus.next(bits)
        if got is None:
            return None
        self.gaps.append((got[0] - end) / BIT)
        return got[1]

    async def say(self, bits, kind):
        what = self.trouble(kind)
        await Timer(round(self.bus.rng.uniform(2.1, 6.4) * BIT) if what != "late" else round(15.9 * BIT) - (ps() - self.bus.edge), "ps")
        self.log.append((kind, what))
        if what == "silent":
            return False
        if what == "damaged":
            k = self.bus.rng.randrange(len(bits))
            bits = [b ^ (i == k) for i, b in enumerate(bits)]
        await self.bus.say(bits)
        return what in ("", "late")

    async def shake(self, name):
        return await self.say(s.bits_of([usb.PIDS[name]]), name)

    async def took(self, pid, name, data):
        if pid == s.SETUP:
            if name != s.DATA0 or len(data) != 8:
                self.wrong.append("a wrong SETUP")
            self.setup, self.taken, self.sent, self.into, self.outof = bytes(data), b"", 0, 1, 1
            self.reply, self.tokens = self.mouse.request(data) if data[0] != 0x21 or data[1] != 9 else (b"", None)
            await self.shake("ACK")
            return
        if self.trouble("busy"):
            await self.shake("NAK")
            return
        if self.reply is None:
            await self.shake("STALL")
            return
        if name == (s.DATA1 if self.outof else s.DATA0):
            self.taken, self.outof = self.taken + data, 1 - self.outof
        await self.shake("ACK")

    async def give(self, endpoint):
        if endpoint == 1:
            if not self.mouse.configuration:
                return
            if self.mouse.halted or not self.reports:
                await self.shake("STALL" if self.mouse.halted else "NAK")
                return
            toggle, data = self.toggle, self.reports[0]
        else:
            if self.trouble("busy"):
                await self.shake("NAK")
                return
            if self.reply is None:
                await self.shake("STALL")
                return
            toggle, data = self.into, self.reply[self.sent : self.sent + 8]
        await self.say(s.usb_data(s.DATA1 if toggle else s.DATA0, data), "data")
        got = await self.after(self.bus.edge, 18)
        if got is None:
            return
        if got[0] != s.ACK:
            self.wrong.append(f"{got} and not ACK")
        elif self.trouble("deaf"):
            pass                                # the acknowledge does not reach the device
        elif endpoint == 1:
            self.reports.pop(0)
            self.toggle, self.mouse.halted = 1 - self.toggle, self.stall
        else:
            self.sent, self.into = self.sent + len(data), 1 - self.into
            if self.tokens:
                self.address, self.tokens, self.toggle = self.mouse.address, None, 0


async def order(chip, words, what=usb.CONTROL):
    if words:
        await chip.write(DATA, BLOCK, words)
    await chip.send(0, what)
    return usb.answer(await answer(chip, 0, 700, 50))


async def request(chip, address, setup, data=b"", patience=500):
    if data:
        await chip.write(DATA, BLOCK + usb.DATA, list(data))
    code, count = await order(chip, usb.control(address, setup, patience))
    if code or not setup[0] & 0x80:
        return code, count
    return code, bytes(await chip.read(DATA, BLOCK + usb.DATA, count)) if count else b""


async def begin(dut, rng, trouble=lambda kind: "", rate=1.0, shake=0):
    chip = await fresh(dut, usb.host(broken=WRONG))
    bus = Bus(dut, rng, rate, shake)
    device = SoftDevice(bus, trouble)
    start = ps()
    assert await order(chip, None, usb.RESET | 10) == (usb.OK, 0)
    assert bus.fell - start < 100 * MS
    return chip, bus, device


def frames(dut, bus):
    """Every frame begins with a keep-alive, 1 ms +- 500 ns."""
    pairs = [(a, b) for a, b in zip(bus.alive, bus.alive[1:]) if max(a[1], b[1]) < MS]          # the others are resets
    gaps, widths = [(b[0] - a[0]) / US for a, b in pairs], [w / NS for _, w in bus.alive if w < MS]
    dut._log.info(f"FRAMES {len(gaps)}, {min(gaps):.3f} to {max(gaps):.3f} us, both low for {min(widths):.0f} to {max(widths):.0f} ns")
    assert 999.5 <= min(gaps) <= max(gaps) <= 1000.5 and 1250 <= min(widths) <= max(widths) <= 1500


async def expect(asked, want):
    got = await asked
    assert got == want, f"{got}, asked was {want}"


async def enumerate_(chip, rng):
    mouse = usb.Mouse
    await expect(request(chip, 0, get(0x80, 0x100, 0, 8)), (0, mouse.DEVICE[:8]))
    address = rng.randrange(1, 128)
    await expect(request(chip, 0, [0, 5, address, 0, 0, 0, 0, 0]), (0, 0))
    await Timer(2, "ms")
    await expect(request(chip, address, get(0x80, 0x100, 0, 18)), (0, mouse.DEVICE))
    await expect(request(chip, address, get(0x80, 0x200, 0, 255)), (0, mouse.CONFIGURATION))
    await expect(request(chip, address, get(0x80, 0x300, 0, 255)), (usb.STALL, 0))
    await expect(request(chip, address, [0, 9, 1, 0, 0, 0, 0, 0]), (0, 0))
    await chip.write(DATA, BLOCK + usb.TOKEN1, [usb.token(address, 1), usb.PIDS["DATA0"]])
    await expect(request(chip, address, get(0x81, 0x2200, 0, len(mouse.REPORT))), (0, mouse.REPORT))
    return address


async def poll(chip):
    code, count = await order(chip, None, usb.POLL)
    return code, bytes(await chip.read(DATA, BLOCK + usb.DATA, count)) if count else b""


@cocotb.test()
@cocotb.parametrize(rate=[1.0, 0.985, 1.015])
async def usb_host_enumerates(dut, rate):
    rng = draw(f"host {rate}")
    chip, bus, device = await begin(dut, rng, rate=rate, shake=rng.choice((0, 40)))
    address = await enumerate_(chip, rng)
    await expect(poll(chip), (usb.NAK, b""))
    want = [bytes(rng.randrange(256) for _ in range(rng.randrange(1, 9))) for _ in range(4)]
    device.reports += want
    assert [await poll(chip) for _ in want] == [(0, w) for w in want]
    await expect(poll(chip), (usb.NAK, b""))
    for size in (1, 8, 19):                     # data to the device
        data = bytes(rng.randrange(256) for _ in range(size))
        await expect(request(chip, address, [0x21, 9, 0, 2, 0, 0, size, 0], data), (0, size))
        assert device.taken == data
    device.mouse.halted = 1
    await expect(poll(chip), (usb.STALL, b""))
    assert not device.wrong, device.wrong
    assert 2 <= min(device.gaps) and max(device.gaps) <= 7.5
    dut._log.info(f"GAPS of the host {min(device.gaps):.2f} to {max(device.gaps):.2f} bits")
    frames(dut, bus)
    assert dut.clash.value == 0
    device.over = True


@cocotb.test()
@cocotb.parametrize(kind=["busy", "silent", "damaged", "deaf", "late"])
async def usb_host_trouble(dut, kind):
    """One packet in five goes wrong, and never three in a row. All data are right, and no report comes twice or is lost. late: an
    answer after 15.9 bits still counts."""
    rng, row = draw(f"trouble {kind}"), [0]

    def trouble(what):
        if kind in ("busy", "deaf"):
            if what != kind:
                return ""
        elif what in ("busy", "deaf", "NAK"):
            return ""
        row[0] = row[0] + 1 if rng.random() < 0.3 and row[0] < 2 else 0
        return kind if row[0] else ""

    chip, bus, device = await begin(dut, rng, trouble)
    await enumerate_(chip, rng)
    want = [bytes(rng.randrange(256) for _ in range(3)) for _ in range(12)]
    device.reports += want
    got = []
    while len(got) < len(want):
        code, data = await poll(chip)
        assert code in (0, usb.NAK), code
        got += [data] * (code == 0)
    assert got == want
    assert not device.wrong, device.wrong
    frames(dut, bus)
    dut._log.info(f"LOG {Counter(device.log)}")
    device.over = True


@cocotb.test()
async def usb_host_requests(dut):
    """The standard and class requests from the side of the host, and a second reset."""
    rng = draw("requests")
    chip, bus, device = await begin(dut, rng, shake=40)
    for _ in range(2):
        address = await enumerate_(chip, rng)
        for setup, want in REQUESTS:
            length = 0 if want is None else len(want)
            await expect(request(chip, address, setup), (usb.STALL if want is None else 0, want if length else 0))
        await expect(order(chip, None, usb.RESET | 1), (usb.OK, 0))
        device.mouse.reset()
        device.address, device.tokens = 0, None
    assert not device.wrong, device.wrong
    frames(dut, bus)
    assert dut.clash.value == 0
    device.over = True


@cocotb.test()
@cocotb.parametrize(half=[0, 1])
async def usb_host_far(dut, half):
    """The same for a device at the far end. A transfer counts only without a repeated packet."""
    rng = draw(f"host far {half}")
    chip, bus, device = await begin(dut, rng)
    for bus.rate, bus.shake in FAR[half::2]:
        good = 0
        for _ in range(3):
            before = len(device.log)
            got = await request(chip, 0, get(0x80, 0x200, 0, 34))
            good += got == (0, usb.Mouse.CONFIGURATION) and len(device.log) - before == 7
        dut._log.info(f"MEASURED host, {bus.rate} and {bus.shake} ns: {good} of 3 transfers")
        assert good == 3 or bus.shake > 120 or abs(bus.rate - 1) > 0.051
    device.over = True


@cocotb.test()
async def usb_host_tape(dut):
    """An enumeration, data to the device and reports for the decoders of sigrok."""
    rng = draw("host tape")
    chip, bus, device = await begin(dut, rng)
    reel, bus.lines, address = await keep.start(dut), [], rng.randrange(1, 128)
    asked = []
    for whom, setup, want in [(0, [0, 5, address, 0, 0, 0, 0, 0], b""), *((address, *some) for some in some_requests(rng)),
                              (address, [0, 9, 1, 0, 0, 0, 0, 0], b"")]:                            # fmt: skip
        await expect(request(chip, whom, setup), (usb.STALL if want is None else 0, want or 0))
        asked.append((setup, want))
    data = bytes(rng.randrange(256) for _ in range(19))
    await expect(request(chip, address, [0x21, 9, 0, 2, 0, 0, 19, 0], data), (0, 19))
    asked.append(([0x21, 9, 0, 2, 0, 0, 19, 0], data))
    await chip.write(DATA, BLOCK + usb.TOKEN1, [usb.token(address, 1), usb.PIDS["DATA0"]])
    for _ in range(3):
        report = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 9)))
        device.reports.append(report)
        await expect(poll(chip), (0, report))
        asked.append((None, report))
    await Timer(20, "us")
    await keep.stop(dut, reel, "usb_host", readings(bus, asked))
    thin(reel, 4)
    assert not device.wrong, device.wrong
    device.over = True


@cocotb.test()
async def usb_host_repeats(dut):
    """The device repeats a report because so many acknowledges were lost. Each is acknowledged and costs one of the three tries."""
    rng, deaf = draw("repeats"), [0]

    def trouble(what):
        if what != "deaf" or not deaf[0]:
            return ""
        deaf[0] -= 1
        return what

    chip, bus, device = await begin(dut, rng, trouble)
    await enumerate_(chip, rng)
    for lost, then, want in ((1, "report", 0), (2, "report", 0), (1, "nothing", usb.NAK), (2, "stall", usb.STALL), (3, "report", usb.ERROR)):
        old, new = (bytes(rng.randrange(256) for _ in range(3)) for _ in range(2))
        device.reports += [old, new][: 1 + (then == "report")]
        deaf[0] = lost
        assert await poll(chip) == (0, old)
        seen = len(device.log)
        if then == "stall":                     # as soon as the old report is over
            device.stall = True
        got = await poll(chip)
        assert got == (want, new if not want else b""), (lost, then, got)
        assert len(device.log) - seen == (lost + 1 if lost < 3 else 3), device.log[seen:]
        if lost == 3:
            assert await poll(chip) == (0, new)
        dut._log.info(f"REPEATS {lost} lost, {old.hex()} once, then the order ends with {got[0]} {got[1].hex()}")
        device.mouse.halted = device.stall = False
    assert not device.wrong, device.wrong
    device.over = True


@cocotb.test()
async def usb_host_nobody(dut):
    """No answer three times, NAK for longer than allowed, more data than asked, and after each the next order is right."""
    rng, now = draw("nobody"), [""]
    chip, bus, device = await begin(dut, rng, lambda what: now[0] if what not in ("busy", "deaf") or what == now[0] else "")
    now[0] = "silent"
    seen = len(device.log)
    await expect(request(chip, 0, get(0x80, 0x100, 0, 8)), (usb.ERROR, 0))
    assert len(device.log) - seen == 3
    now[0] = "busy"
    await expect(request(chip, 0, get(0x80, 0x100, 0, 8), patience=5), (usb.NAK, 0))
    now[0] = ""
    await expect(request(chip, 0, get(0x80, 0x100, 0, 18)), (0, usb.Mouse.DEVICE))
    for size, asked in ((8, 64), (16, 16), (0, 5), (40, 255)):
        data = bytes(rng.randrange(256) for _ in range(size))
        device.mouse.request = lambda setup: (data, None)       # noqa: B023
        await expect(request(chip, 0, get(0x80, 0x100, 0, asked)), (0, data))
    device.mouse.request = lambda setup: (bytes(20), None)
    assert (await request(chip, 0, get(0x80, 0x100, 0, 4)))[0] == usb.LONG
    device.over = True
    dut.pull.value = 0xFC                       # taken away: nobody holds D- high
    await expect(order(chip, None, usb.RESET | 1), (usb.ERROR, 0))
