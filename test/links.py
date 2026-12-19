# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The chip against devices written from the standards (standards.py), not from our own tools.

Only the program under test comes from tools/. The far end of every wire and every judgement
about timing, check sums and bit order comes from standards.py."""

import random

import cocotb
from cocotb.triggers import Timer, with_timeout
from cocotb.utils import get_sim_time

import standards as s
import tape as keep
from chip import DATA, rounds
from test import power_up
import programs as p



class Tape:
    """Records what a group of wires does."""

    def __init__(self, signal, view):
        self.signal, self.view, self.trace = signal, view, []
        self.trace.append((get_sim_time("ns"), view(int(signal.value))))
        self.task = cocotb.start_soon(self.record())

    async def record(self):
        while True:
            await self.signal.value_change
            now, level = get_sim_time("ns"), self.view(int(self.signal.value))
            if level != self.trace[-1][1]:
                if now == self.trace[-1][0]:
                    self.trace.pop()
                if not self.trace or level != self.trace[-1][1]:
                    self.trace.append((now, level))

    async def until(self, found, us=2000):
        async def wait():
            while not found(self.trace):
                await self.signal.value_change
                await Timer(1, "ps")
        await with_timeout(wait(), us, "us")

    def stop(self):
        self.task.cancel()
        return self.trace


async def play(wave, put):
    start = get_sim_time("ns")
    for t, level in wave:
        wait = start + t - get_sim_time("ns")
        if wait > 0:
            await Timer(round(wait * 1000), "ps")
        put(level)


def low_words(data):
    return [int.from_bytes(data[i : i + 2], "little") for i in range(0, len(data), 2)]


def low_bytes(words, n=None):
    return b"".join(w.to_bytes(2, "little") for w in words)[:n]


# ---- 10BASE-T ---------------------------------------------------------------------------------

@cocotb.test()
async def ethernet_sender(dut):
    """Every edge of the frames that the chip sends, and the frame itself."""
    rng = random.Random(11)
    pair = lambda v: {0b01: 1, 0b10: -1}.get(v >> 2 & 3, 0)            # P8 is the positive wire
    for size in [60, 64, 128, 376][: rounds(4)]:
        frame = bytes(rng.choice([0, 255, rng.randrange(256)]) for _ in range(size))
        chip, _ = await power_up(dut)
        await chip.write(DATA, 0, p.ethernet(tx=(8, 9)))
        await chip.write(DATA, 64, low_words(frame))
        await chip.load(0, p.ETH_TX, {"BASE": 0, "WORDS32": size // 4})
        tape = Tape(dut.uo_out, pair)
        await chip.run(1)
        await chip.receive(0)
        await Timer(1, "us")
        trace = tape.stop()
        while trace[0][1] == 0:
            trace.pop(0)
        assert s.ethernet_frame(trace) == frame
        dut._log.info(f"{size} bytes sent, {len(trace)} edges")


@cocotb.test()
async def ethernet_receiver(dut):
    """Frames of a standard transmitter: clock error of 100 ppm, edges that shake, short preambles,
    both idle levels, and damaged frames that must be reported."""
    wires = dut.__getattr__("in")
    for seed in range(rounds(6)):
        rng = random.Random(seed)
        shake = (0, 8, 10)[seed % 3]
        damaged = seed % 6 == 5
        idle = rng.choice([0b00, 0b11])
        put = lambda level: setattr(wires, "value", 0x1C | {1: 0b01, -1: 0b10, 0: idle}[level])
        put(0)
        chip, _ = await power_up(dut)
        frame = bytes(rng.choice([0, 255, rng.randrange(256)]) for _ in range(rng.choice([60, 61, 62, 63, 64, 128])))
        await chip.write(DATA, 0, p.ethernet(rx=(8, 9)))
        await chip.load(0, p.ETH_RX, {"BASE": 0})
        await chip.run(1)
        await Timer(30, "us")
        ppm, preamble = rng.choice([-100, 100]), rng.choice([5, 6, 7])
        wave = s.ethernet_wave(frame, preamble, ppm, lambda: rng.uniform(-shake, shake))
        if damaged:                                                     # one bit arrives inverted
            at = len(wave) // 2
            middle = [k for k in range(at, len(wave) - 4) if wave[k + 1][0] - wave[k][0] > 80 and wave[k + 2][0] - wave[k + 1][0] > 80][0]
            t0, t1 = wave[middle][0], wave[middle + 1][0]
            wave[middle : middle + 2] = [(t0, wave[middle][1]), (t0 + 50, wave[middle + 1][1]), (t1, wave[middle][1]), (t1 + 50, wave[middle + 1][1])]
        await play(wave, put)
        first = await chip.receive(0)
        dut._log.info(f"seed {seed}: {len(frame)} bytes, {ppm} ppm, shake {shake} ns, preamble {preamble}, idle {idle:02b}, {'damaged' if damaged else 'good'}")
        if damaged:
            assert first == 0, f"a damaged frame passed as good: {first:04x}"
            continue
        assert first == len(frame) + 4, f"{first:04x}"
        got = low_bytes(await chip.read(DATA, 64, (len(frame) + 5) // 2), first)
        assert got[:-4] == frame
    wires.value = 0x1F


# ---- USB low speed --------------------------------------------------------------------------------

def usb_view(v):
    return {0b01: "K", 0b10: "J", 0b00: "0"}.get(v & 3, "both high")


def usb_put(dut, level):
    dut.ext_o.value = {"K": 0b01, "J": 0b10}.get(level, 0)
    dut.ext_oe.value = 0 if level == "Z" else 0b11


def ones_at_the_end(rng, size):
    """Data whose check sum ends in six ones: the stuffed zero after them is easy to forget."""
    while True:
        payload = bytes(rng.randrange(256) for _ in range(size))
        if s.usb_data(s.DATA1, payload)[-6:] == [1] * 6 and s.usb_data(s.DATA1, payload)[-7] == 0:
            return payload


async def usb_hear(dut, after, what):
    """One packet of the chip. It must start 2 to 7.5 bit times after the packet before."""
    tape = Tape(dut.bus, usb_view)
    await tape.until(lambda t: len(t) > 2 and t[-1][1] == "J" and t[-2][1] == "0")
    await Timer(3, "us")
    trace = tape.stop()
    if trace[0][1] == "J":
        trace.pop(0)
    bits, end = s.usb_packet(trace)
    if after is not None:
        gap = (trace[0][0] - after) / s.BIT
        assert 2 <= gap <= 7.5, f"{what} starts after {gap:.1f} bit times"
        dut._log.info(f"{what} after {gap:.1f} bit times")
    return *s.usb_read(bits), end


@cocotb.test()
async def usb_device(dut):
    """The chip is a low speed device. The host follows chapters 7 and 8 of the standard."""
    for seed in range(rounds(4)):
        rng = random.Random(seed)
        shake = (0, 40, 80, 120)[seed % 4]        # on every edge, so twice that between two edges
        rate = 1 + rng.uniform(-0.015, 0.015)
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        dut.pull.value = 0xFE                                           # D- up: a low speed device
        payload = bytes(rng.choice([255, 0, 126, rng.randrange(256)]) for _ in range(8))
        payload = ones_at_the_end(rng, 8) if seed % 2 == 0 else payload
        await chip.write(DATA, 0, p.usb_low_speed(0, 1))
        await chip.write(DATA, 64, low_words(payload))
        address, endpoint = (73, 11) if seed == 0 else (rng.randrange(128), rng.randrange(16))     # 73, 11: CRC5 ends in ones
        token = int.from_bytes(s.bytes_of(s.usb_token(s.IN, address, endpoint)[8:]), "little")
        await chip.load(0, p.USB_DEVICE, {"BASE": 0, "TOKEN": token})
        await chip.run(1)
        await Timer(30, "us")
        reel = await keep.start(dut)
        dut._log.info(f"seed {seed}: host rate {100 * rate - 100:+.2f} %, shake {shake} ns")
        jitter = lambda: rng.uniform(-shake, shake)
        wave = s.usb_wave(s.usb_token(s.IN, address, endpoint), rate, jitter)
        usb_put(dut, "J")
        await Timer(2, "us")
        answer = cocotb.start_soon(play(wave, lambda level: usb_put(dut, level)))
        end = get_sim_time("ns") + wave[-2][0]
        await answer
        pid, data, stop = await with_timeout(cocotb.start_soon(usb_hear(dut, end, "the data")), 300, "us")
        assert (pid, data) == (s.DATA1, payload), f"{pid:02x} {data}"
        await play(s.usb_wave(s.bits_of([s.ACK]), rate, jitter), lambda level: usb_put(dut, level))
        assert await chip.receive(0) >> 8 == s.ACK
        pid, rest = await chip.read(DATA, 80, 2)
        assert pid >> 8 == s.IN and rest & 0x7FF == address | endpoint << 7
        assert dut.clash.value == 0
        await keep.stop(dut, reel, "usb_device", [keep.usb(0, 1, [f"IN ADDR {address} EP {endpoint}", keep.data_packet("DATA1", payload), "ACK"])])


@cocotb.test()
async def usb_host(dut):
    """The chip is the host. The device answers as the standard allows, 2 to 6.5 bit times later."""
    for seed in range(rounds(4)):
        rng = random.Random(100 + seed)
        shake = (0, 40, 80, 120)[seed % 4]        # on every edge, so twice that between two edges
        rate = 1 + rng.uniform(-0.015, 0.015)
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        dut.pull.value = 0xFE
        payload = bytes(rng.choice([255, 0, 126, rng.randrange(256)]) for _ in range(rng.choice([2, 4, 6, 8])))
        payload = ones_at_the_end(rng, len(payload)) if seed % 2 == 0 else payload
        address, endpoint = (73, 11) if seed == 0 else (rng.randrange(128), rng.randrange(16))
        token = int.from_bytes(s.bytes_of(s.usb_token(s.IN, address, endpoint)[8:]), "little")
        await chip.write(DATA, 0, p.usb_low_speed(0, 1))
        await chip.load(0, p.USB_HOST, {"BASE": 0, "TOKEN": token})
        reel = await keep.start(dut)
        hear = cocotb.start_soon(usb_token_of_host(dut))
        await chip.run(1)
        pid, where, end = await with_timeout(hear, 300, "us")
        assert (pid, where) == (s.IN, (address, endpoint)), f"{pid:02x} {where}"
        wait = rng.uniform(2, 6.5)
        dut._log.info(f"seed {seed}: device rate {100 * rate - 100:+.2f} %, shake {shake} ns, answers after {wait:.1f} bit times")
        await Timer(round((end + wait * s.BIT - get_sim_time("ns")) * 1000), "ps")
        wave = s.usb_wave(s.usb_data(s.DATA1, payload), rate, lambda: rng.uniform(-shake, shake))
        stop = get_sim_time("ns") + wave[-2][0]
        await play(wave, lambda level: usb_put(dut, level))
        pid, _, _ = await with_timeout(cocotb.start_soon(usb_hear(dut, stop, "the acknowledge")), 100, "us")
        assert pid == s.ACK
        assert await chip.receive(0) == 64 + len(payload) // 2 + 1
        assert low_bytes(await chip.read(DATA, 64, 4), len(payload)) == payload
        assert dut.clash.value == 0
        await keep.stop(dut, reel, "usb_host", [keep.usb(0, 1, [f"IN ADDR {address} EP {endpoint}", keep.data_packet("DATA1", payload), "ACK"])])


async def usb_token_of_host(dut):
    tape = Tape(dut.bus, usb_view)
    await tape.until(lambda t: len(t) > 2 and t[-1][1] == "J" and t[-2][1] == "0")
    trace = tape.stop()
    while trace[0][1] == "J":
        trace.pop(0)
    bits, end = s.usb_packet(trace)
    return *s.usb_read(bits), end


# ---- I2C fast mode ----------------------------------------------------------------------------------
SCL, SDA = 2, 3


class Pulls:
    """An open drain device: it only pulls wires low."""

    def __init__(self, dut):
        self.dut, self.low = dut, 0
        dut.ext_o.value = 0

    def set(self, wire, level):
        self.low = self.low & ~(1 << wire) if level else self.low | 1 << wire
        self.dut.ext_oe.value = self.low

    def level(self, wire):
        return int(self.dut.bus.value) >> wire & 1

    async def wait(self, wire, level):
        while self.level(wire) != level:
            await self.dut.bus.value_change
            await Timer(1, "ps")


def i2c_tape(dut):
    return Tape(dut.bus, lambda v: (v >> SCL & 1, v >> SDA & 1))


async def i2c_memory(dut, rng, address, data, stretch):
    """A target that is read: it answers to its address and sends bytes until one is not acknowledged."""
    bus = Pulls(dut)
    while True:
        await bus.wait(SDA, 1)
        await bus.wait(SDA, 0)
        if bus.level(SCL):
            break
    got = 0
    for _ in range(8):
        await bus.wait(SCL, 0)
        await bus.wait(SCL, 1)
        got = got << 1 | bus.level(SDA)
    await bus.wait(SCL, 0)
    if got != address << 1 | 1:
        return
    await Timer(rng.randrange(50, 800), "ns")
    bus.set(SDA, 0)
    await bus.wait(SCL, 1)
    for byte in data:
        await bus.wait(SCL, 0)
        for k in range(7, -1, -1):
            if stretch and k == 7:
                bus.set(SCL, 0)
                await Timer(rng.randrange(1000, 9000), "ns")
            await Timer(rng.randrange(50, 800), "ns")
            bus.set(SDA, byte >> k & 1)
            if stretch and k == 7:
                await Timer(150, "ns")
                bus.set(SCL, 1)
            await bus.wait(SCL, 1)
            await bus.wait(SCL, 0)
        await Timer(rng.randrange(50, 800), "ns")
        bus.set(SDA, 1)
        await bus.wait(SCL, 1)
        if bus.level(SDA):
            return


@cocotb.test()
async def i2c_controller(dut):
    """The chip reads two bytes from a target, with clock stretching, and from nobody."""
    for seed in range(rounds(4)):
        rng = random.Random(seed)
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        dut.ext_oe.value = 0
        present, stretch = seed % 4 != 3, bool(seed & 1)
        data = [rng.randrange(256), rng.randrange(256)]
        await chip.write(DATA, 0, p.i2c_controller(SCL, SDA))
        await chip.load(0, p.I2C_CONTROLLER, {"BASE": 0})
        reel = await keep.start(dut)
        tape = i2c_tape(dut)
        target = cocotb.start_soon(i2c_memory(dut, rng, 0x50 if present else 0x51, data, stretch))
        await chip.run(1)
        if present:
            assert [await chip.receive(0) & 255 for _ in data] == data
        assert await chip.receive(0) >> SCL & 3 == 3                    # the bus is free at the end
        target.cancel()
        want = [(0xA1, True), (data[0], True), (data[1], False)] if present else [(0xA1, False)]
        assert s.i2c_transfers(s.i2c_events(tape.stop())) == [want]
        dut._log.info(f"seed {seed}: {'target present' if present else 'nobody there'}{', stretching' if stretch else ''}")
        assert dut.clash.value == 0
        await keep.stop(dut, reel, "i2c_controller", [keep.i2c(SCL, SDA, [want])])


class Talker:
    """An I2C controller in single steps, at the fastest timing of the standard: 1.3 us low, 0.6 us high."""

    def __init__(self, bus, rng):
        self.bus, self.rng, self.fall = bus, rng, 0

    async def bit(self, value):
        await Timer(self.rng.randrange(1, 800), "ns")
        self.bus.set(SDA, value)
        left = self.fall + s.LOW - get_sim_time("ns")
        await Timer(max(1, round(left)), "ns")
        return await self.high()

    async def high(self):
        """Lets the clock go, waits until it is high, and gives SDA at the end of the high time."""
        self.bus.set(SCL, 1)
        await Timer(1, "ps")
        await self.bus.wait(SCL, 1)
        await Timer(s.HIGH - 1, "ns")
        level = self.bus.level(SDA)
        await Timer(2, "ns")
        self.bus.set(SCL, 0)
        self.fall = get_sim_time("ns")
        return level

    async def start(self, again=False):
        if again:                                                       # repeated start
            await Timer(400, "ns")
            self.bus.set(SDA, 1)
            await Timer(1000, "ns")
            self.bus.set(SCL, 1)
            await Timer(1, "ps")
            await self.bus.wait(SCL, 1)
            await Timer(s.SETUP_START + 1, "ns")
        self.bus.set(SDA, 0)
        await Timer(s.HOLD_START + 1, "ns")
        self.bus.set(SCL, 0)
        self.fall = get_sim_time("ns")

    async def stop(self):
        await Timer(300, "ns")
        self.bus.set(SDA, 0)
        await Timer(1100, "ns")
        self.bus.set(SCL, 1)
        await Timer(1, "ps")
        await self.bus.wait(SCL, 1)
        await Timer(s.SETUP_STOP + 1, "ns")
        self.bus.set(SDA, 1)
        await Timer(s.FREE + 1, "ns")

    async def send(self, byte, answer=1):
        """One byte. True if it was acknowledged. With answer 0 the controller plays a device that acknowledges."""
        for k in range(7, -1, -1):
            await self.bit(byte >> k & 1)
        return not await self.bit(answer)

    async def take(self, last):
        """One byte from a target. `last` is the answer to it: 0 for more, 1 for no more, None for no answer at all."""
        byte = 0
        for _ in range(8):
            byte = byte << 1 | await self.bit(1)
        if last is not None:
            await self.bit(last)
        return byte


async def i2c_read(bus, rng, address, count, again=False, stop=True):
    """Reads `count` bytes from a target. Gives whether it answered, and the bytes."""
    talk = Talker(bus, rng)
    await talk.start(again)
    present = await talk.send(address << 1 | 1)
    heard = [await talk.take(int(n == count - 1)) for n in range(count)] if present else []
    if stop:
        await talk.stop()
    return present, heard


@cocotb.test()
async def i2c_target(dut):
    """The chip answers to its own address only, after a stop and after a repeated start."""
    for seed in range(rounds(3)):
        rng = random.Random(seed)
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        dut.ext_oe.value = 0
        data = [rng.randrange(256), rng.randrange(256)]
        await chip.write(DATA, 0, p.i2c_target(SCL, SDA))
        await chip.load(0, p.I2C_TARGET, {"BASE": 0, "SCL": SCL, "SDA": SDA, "FIRST": data[0], "SECOND": data[1]})
        await chip.run(1)
        await Timer(30, "us")
        reel = await keep.start(dut)
        bus, tape = Pulls(dut), i2c_tape(dut)
        await Timer(1, "us")
        assert await i2c_read(bus, rng, 0x23, 2) == (False, [])
        assert await i2c_read(bus, rng, 0x50, 2) == (True, data)
        assert await i2c_read(bus, rng, 0x51, 2, stop=False) == (False, [])
        assert await i2c_read(bus, rng, 0x50, 2, again=True) == (True, data)
        read = [(0xA1, True), (data[0], True), (data[1], False)]
        events = s.i2c_events(tape.stop(), target=True)
        assert s.i2c_transfers(events) == [[(0x47, False)], read, [(0xA3, False)], read]
        assert dut.clash.value == 0
        await keep.stop(dut, reel, "i2c_target", [keep.i2c(SCL, SDA, [[(0x47, False)], read, [(0xA3, False)], read], open_end=[2])])
        dut._log.info(f"seed {seed}: four transfers")
