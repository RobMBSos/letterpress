# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Protocols that the chip learned after its layout was finished (tools/taught.py), each against
a device written from its standard (standards.py)."""

import random

import cocotb
from cocotb.triggers import Timer, with_timeout
from cocotb.utils import get_sim_time

import standards as s
import tape as keep
from chip import CLOCK_PS, DATA, rounds
from links import SCL, SDA, Pulls, Talker, Tape, i2c_tape
from test import power_up
import taught as t
import picture


def high_bytes(data):
    data = data + b"\0" * (len(data) % 2)
    return [int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data), 2)]


def output(dut, pin):
    """The level of one output: P8 is bit 2 of uo_out."""
    return lambda value: int(value) >> pin - 6 & 1


# ---- LED strip ----------------------------------------------------------------------------------

@cocotb.test()
async def led_strip(dut):
    """Eight lamps get the colours that were in the memory."""
    for seed in range(rounds(2)):
        rng = random.Random(seed)
        colours = bytes(rng.choice([0, 255, rng.randrange(256)]) for _ in range(24))
        chip, _ = await power_up(dut)
        await chip.write(DATA, 0, t.led_strip(8))
        await chip.write(DATA, 64, high_bytes(colours))
        await chip.load(0, t.LED_STRIP, {"BASE": 0, "WORDS": 12, "RESET": 1200})
        await chip.run(1)
        await Timer(20, "us")
        assert output(dut, 8)(dut.uo_out.value) == 0, "the pause before the picture has not begun"
        reel = await keep.start(dut)                                     # inside the pause, see docs/VERIFICATION.md
        tape = Tape(dut.uo_out, output(dut, 8))
        await chip.receive(0)
        await Timer(2, "us")
        assert s.led_bytes(tape.stop()) == colours
        await Timer(60, "us")                                            # the pause that ends the picture
        await keep.stop(dut, reel, "led_strip", [keep.leds(keep.sent(8), colours)])


# ---- Recorder -------------------------------------------------------------------------------------

async def recorded(dut, edges, pairs=440):
    """Lets the chip record P8 while `edges` moves it. Gives the samples and when each edge was driven."""
    chip, _ = await power_up(dut)
    wires, driven = dut.__getattr__("in"), []

    async def move():
        async for wait, level in edges:
            await Timer(wait, "ps")
            wires.value = 0x1E | level
            driven.append((get_sim_time("ps"), level))

    await chip.write(DATA, 0, t.recorder(8))
    await chip.load(0, t.RECORDER, {"BASE": 0, "WORDS": pairs})
    wire = cocotb.start_soon(move())
    await chip.run(1)
    assert await chip.receive(0) == 64 + 2 * pairs, "the record is not full"
    wire.cancel()
    return picture.samples(await chip.read(DATA, 64, 2 * pairs)), driven


@cocotb.test()
async def recorder(dut):
    """The chip keeps every sample of a wire that is not in step with its clock, 30 million a second."""
    period = 2 * round(CLOCK_PS / 2)
    sample = 2 * period                                                  # one sample in two clocks, see tools/taught.py
    for seed in range(rounds(2)):
        rng = random.Random(seed)

        async def edges():
            level = 1
            while True:
                level ^= 1
                yield rng.randint(4 * period, 80 * period), level        # any length, so any phase

        record, driven = await recorded(dut, edges())
        seen, last = [], record[0]
        for k, level in enumerate(record):
            if level != last:
                seen.append((k, level))
                last = level
        assert len(seen) > 400, f"{len(seen)} edges in the record"
        # The first edges were driven before the record began: find the one that the record starts with.
        gaps = [b[0] - a[0] for a, b in zip(seen, seen[1:8])]
        for first in range(len(driven) - len(seen) + 1):
            wire = [(b[0] - a[0]) / sample for a, b in zip(driven[first:], driven[first + 1 : first + 8])]
            if driven[first][1] == seen[0][1] and all(abs(g - w) <= 1 for g, w in zip(gaps, wire)):
                break
        else:
            raise AssertionError("the record does not begin like any part of the wire")
        # Every edge of the record sits where the wire moved, within the one sample that sampling costs.
        # Counted from the first edge, so a lost or an added sample anywhere would show.
        for (k, level), (at, drove) in zip(seen, driven[first:]):
            late = (k - seen[0][0]) * sample - (at - driven[first][0])
            assert level == drove and abs(late) <= sample, f"edge at sample {k} is {late} ps from the wire"
        dut._log.info(f"recorder: {len(record)} samples, {len(seen)} edges, each within one sample of the wire")


@cocotb.test()
async def wire_picture(dut):
    """From three records the host reads the bit time of a wire and how much its edges shake."""
    for seed in range(rounds(1)):
        rng = random.Random(seed)
        bit, shake = round(2e6 * (1 + rng.uniform(-3e-4, 3e-4))), rng.choice([10000, 20000, 40000])
        stays = []
        for _ in range(3):
            async def edges():
                level, at, was = 1, 0, 0
                while True:
                    level ^= 1
                    at += bit
                    now = at + round(rng.gauss(0, shake))
                    yield now - was, level
                    was = now

            record, _ = await recorded(dut, edges())
            stays += picture.runs(record)
        # One reading over the three records: the stays are what counts, not their order.
        joined = [1]
        for level, n in stays:
            joined += [level] * n
        seen = picture.read(joined + [1 - joined[-1]] * 2, 2 * picture.CLOCK_NS)
        low, high = seen["jitter"]
        dut._log.info(
            f"wire picture: bit {bit / 1000:.1f} ns read as {seen['bit']:.1f}, edges shaken by {shake / 1000:.0f} ns RMS "
            f"read as {low:.1f} to {high:.1f}, {seen['single']} stays"
        )
        assert abs(seen["bit"] * 1000 / bit - 1) < 2e-3, "the bit time is more than 0.2 % off"
        assert 0.75 * shake / 1000 < low < 1.2 * shake / 1000 and low <= high, "the shaking is read wrong"


# ---- Eight memories on two wires ------------------------------------------------------------------

class Memory:
    """A 24C01 as its data sheet has it: 128 bytes, pages of 8, one pointer."""

    def __init__(self, contents):
        self.bytes, self.at = bytearray(contents), 0

    def write(self, pointer, data):
        self.at = pointer % t.MEMORY
        for byte in data:
            self.bytes[self.at] = byte
            self.at = self.at - self.at % t.PAGE + (self.at + 1) % t.PAGE

    def read(self, count):
        data = []
        for _ in range(count):
            data.append(self.bytes[self.at])
            self.at = (self.at + 1) % t.MEMORY
        return data


@cocotb.test()
async def memories(dut):
    """Eight memories answer on the same two wires. Each keeps its own bytes and its own pointer."""
    base = 64                                                            # where the alphabet is in the data memory
    place = base + 128                                                   # where the bytes of the memories are
    for seed in range(rounds(1)):
        rng = random.Random(seed)
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        dut.ext_oe.value = 0
        contents = bytes(rng.randrange(256) for _ in range(8 * t.MEMORY))
        model = [Memory(contents[t.MEMORY * d : t.MEMORY * (d + 1)]) for d in range(8)]
        before = [rng.randrange(65536) for _ in range(1024)]
        before[base : base + 59] = t.memories(SCL, SDA)
        before[place : place + 4 * t.MEMORY] = t.memory_words(contents)
        await chip.write(DATA, 0, before)
        size = await chip.load(0, t.MEMORIES, {"BASE": base, "SCL": SCL, "SDA": SDA})
        await chip.run(1)
        await Timer(30, "us")
        reel = await keep.start(dut)
        bus, tape = Pulls(dut), i2c_tape(dut)
        talk = Talker(bus, rng)
        await Timer(1, "us")
        transfers, open_end, operations = [], [], []

        async def write(d, pointer, data, stop=True, again=False):
            """Sets the pointer of memory d and writes bytes there. Without bytes it is only the pointer."""
            await talk.start(again)
            answers = [await talk.send(byte) for byte in (0xA0 | d << 1, pointer, *data)]
            assert all(answers), f"memory {d} did not take a write: {answers}"
            transfers.append([(0xA0 | d << 1, True), (pointer, True), *((byte, True) for byte in data)])
            model[d].write(pointer, data)
            if stop:
                await talk.stop()
                operations.append((d, "write", pointer, data) if data else (d, "point"))
            else:
                open_end.append(len(transfers) - 1)

        async def read(d, count, pointer=None, again=False):
            """Reads from the pointer of memory d, after setting it if one is given."""
            if pointer is not None:
                await write(d, pointer, [], stop=False, again=again)
            await talk.start(again or pointer is not None)
            assert await talk.send(0xA1 | d << 1), f"memory {d} did not answer to a read"
            got, want = [await talk.take(int(k == count - 1)) for k in range(count)], model[d].read(count)
            assert got == want, f"memory {d} gave {got}, in it is {want}"
            await talk.stop()
            transfers.append([(0xA1 | d << 1, True), *((byte, k < count - 1) for k, byte in enumerate(want))])
            operations.append((d, "now", want[0]) if pointer is None else (d, "read", pointer, want))

        async def call(address, write_bit=0):
            """An address and a stop. Gives whether somebody answered."""
            await talk.start()
            answered = await talk.send(address << 1 | 1 - write_bit)
            await talk.stop()
            transfers.append([(address << 1 | 1 - write_bit, answered)])
            return answered

        # The same pointer in all eight, with different bytes: nobody may write into a neighbour.
        shared, wrote = rng.randrange(t.MEMORY), {}
        for d in rng.sample(range(8), 8):
            pointer = shared if d & 1 else rng.randrange(256)
            wrote[d] = pointer, [rng.randrange(256) for _ in range(rng.choice([1, 2, 3, 5, 8]))]
            await write(d, *wrote[d])
        for d in rng.sample(range(8), 8):
            pointer, data = wrote[d]
            start = (pointer - pointer % t.PAGE) % t.MEMORY          # the page that was written, from its first byte
            await read(d, rng.randrange(2, 7), start + rng.randrange(t.PAGE - 3))
        # Past the end of a page a write goes round, past the end of the memory a read goes round.
        d, e, f = rng.sample(range(8), 3)
        await write(d, 8 * rng.randrange(16) + 5, [rng.randrange(256) for _ in range(6)])
        await write(e, 8 * rng.randrange(16) + 2, [rng.randrange(256) for _ in range(10)])
        await read(d, 5, model[d].at - model[d].at % t.PAGE)
        await read(e, 4, 126)
        await read(e, 1)                                              # goes on where the last read ended
        await read(e, 1)
        await write(f, 77, [])                                        # a pointer and no bytes
        await read(f, 1)
        # An address that is nobody's, and one of ours that is only called.
        for address in (0x58, 0x4F, 0x28 | d):
            assert not await call(address), f"somebody answered to {address:02x}"
            operations.append((address & 7, "nobody"))
        assert await call(0x50 + f, write_bit=1)
        operations.append((f, "probe"))
        await read(f, 1)                                              # the call moved nothing

        events = s.i2c_events(tape.stop(), target=True)
        assert s.i2c_transfers(events) == transfers
        assert dut.clash.value == 0
        await keep.stop(dut, reel, "memories", [keep.i2c(SCL, SDA, transfers, open_end=open_end), keep.eeprom(SCL, SDA, operations)])

        # What a decoder of memories could not follow: other devices on the wires, and talk that is cut.
        tape, pulled = i2c_tape(dut), []

        async def watch():
            while True:
                pulled.append(int(dut.uio_oe.value) >> SCL & 3)
                await dut.uio_oe.value_change

        nobody = [a for a in range(8, 120) if a >> 3 != 10]
        await Timer(1, "us")
        for step in range(2):
            d, e = rng.sample(range(8), 2)
            pointer = rng.randrange(t.MEMORY)
            # Another device is called and answers. Its bytes look like calls for a memory. The chip stays silent.
            watcher = cocotb.start_soon(watch())
            await talk.start()
            await talk.send(rng.choice(nobody) << 1, answer=0)
            for _ in range(3):
                await talk.send(rng.choice([0xA0 | rng.randrange(16), rng.randrange(256)]), answer=0)
            watcher.cancel()
            await read(d, 2, again=True)                              # and then, without a stop, a memory
            # Nobody answers and the controller sends on all the same. Counted from the missing answer,
            # its bytes look like a call for a memory.
            watcher = cocotb.start_soon(watch())
            await talk.start()
            assert not await talk.send(rng.choice(nobody) << 1 | 1)
            for _ in range(2):
                assert not await talk.send(0x40 | rng.randrange(32))
            await talk.stop()
            watcher.cancel()
            assert not any(pulled), "the chip pulled a wire while others talked"
            # A new start in the middle of an address. The talk that follows is the one that counts.
            await talk.start()
            for k in range(rng.randrange(1, 8)):
                await talk.bit((0xA1 | d << 1) >> 7 - k & 1)
            await read(e, 2, pointer, again=True)
            # A stop in the middle of a byte: the byte is not written.
            data = [rng.randrange(256) for _ in range(2)]
            await write(d, pointer, data, stop=False)
            for k in range(rng.randrange(1, 8)):
                await talk.bit(rng.randrange(2))
            await talk.stop()
            # A new start in the middle of a byte that is read. The wire must be high for that, so the byte is 255.
            await write(d, pointer, [255])
            await write(d, pointer, [], stop=False)
            await talk.start(again=True)
            assert await talk.send(0xA1 | d << 1)
            for k in range(rng.randrange(1, 8)):
                assert await talk.bit(1), "a zero in a byte that is 255"
            model[d].read(1)                                          # the pointer moved when the byte began
            await read(e, 1, again=True)
            # A stop where the answer to a byte is due.
            await talk.start()
            assert await talk.send(0xA1 | e << 1)
            got, want = await talk.take(None), model[e].read(1)
            assert got == want[0], f"memory {e} gave {got}, in it is {want}"
            await talk.stop()
            await read(d, 3)
        s.i2c_events(tape.stop(), target=True)                           # the limits of the standard, also here
        assert dut.clash.value == 0

        # The host sees the same bytes, every pointer is where its memory left it, and nothing else moved.
        after = await chip.read(DATA, 0, 1024)
        assert t.memory_bytes(after[place : place + 4 * t.MEMORY]) == b"".join(bytes(m.bytes) for m in model), "the data memory does not hold what was written"
        assert [p - 2 * place - t.MEMORY * d for d, p in enumerate(after[base + 64 : base + 72])] == [m.at for m in model]
        rest = [k for k in range(1024) if not (base + 64 <= k < base + 72 or place <= k < place + 4 * t.MEMORY)]
        assert all(after[k] == before[k] for k in rest), "a word that is not of the memories was changed"
        dut._log.info(f"seed {seed}: {len(transfers)} transfers with eight memories, a program of {size} words")


# ---- 1-Wire ---------------------------------------------------------------------------------------
DQ = 4


async def thermometer(dut, rng, scratchpad, log):
    """A DS18B20 with the slowest and fastest times that its data sheet allows."""
    bus = Pulls(dut)
    us = lambda: get_sim_time("ns") / 1000

    async def low():
        await bus.wait(DQ, 1)
        await bus.wait(DQ, 0)
        return us()

    while True:
        start = await low()
        await bus.wait(DQ, 1)
        if us() - start >= 480:
            break
    await Timer(rng.randrange(15_000, 60_000), "ns")
    bus.set(DQ, 0)
    await Timer(rng.randrange(60_000, 240_000), "ns")
    bus.set(DQ, 1)
    released, command = start, []
    while len(command) < 16:
        start = await low()
        assert start - released >= 480 if not command else start - released >= 61, "a slot needs 60 us and 1 us of rest"
        released = start
        await Timer(rng.randrange(15_000, 60_000), "ns")             # when the device looks
        command.append(bus.level(DQ))
        if not command[-1]:
            await bus.wait(DQ, 1)
            assert 60 <= us() - start <= 120, f"a written zero lasts {us() - start:.1f} us"
    log.append(s.bytes_of(command))
    for bit in s.bits_of(scratchpad):
        start = await low()
        assert start - released >= 61
        released = start
        if bit == 0:
            bus.set(DQ, 0)
            await Timer(rng.randrange(15_000, 60_000), "ns")
            bus.set(DQ, 1)
        else:
            await bus.wait(DQ, 1)
            assert 1 <= us() - start < 15, "a read slot starts with 1 to 15 us"


@cocotb.test()
async def one_wire(dut):
    """Reads the nine bytes of a thermometer, finds a wrong check sum and finds nobody."""
    for seed in range(rounds(3)):
        rng = random.Random(seed)
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        dut.ext_oe.value = 0
        data = bytes(rng.randrange(256) for _ in range(8))
        data += bytes([s.one_wire_sum(data) ^ (seed % 3 == 1) << rng.randrange(8)])
        await chip.write(DATA, 0, t.one_wire(DQ))
        await chip.load(0, t.ONE_WIRE, {"BASE": 0, "DQ": DQ})
        log = []
        device = cocotb.start_soon(thermometer(dut, rng, data, log)) if seed % 3 != 2 else None
        reel = await keep.start(dut)
        await chip.run(1)
        if device is None:
            assert await chip.receive(0) == 0xFFFF
            await keep.stop(dut, reel, "one_wire", [keep.one_wire(DQ)])
            continue
        got = bytes([await chip.receive(0) for _ in range(9)])
        assert log == [b"\xCC\xBE"] and got == data
        assert (await chip.receive(0) == 0) == (seed % 3 == 0)
        await keep.stop(dut, reel, "one_wire", [keep.one_wire(DQ, b"\xCC\xBE", data)])


# ---- PS/2 --------------------------------------------------------------------------------------------
CLK, DAT = 2, 3


@cocotb.test()
async def ps2_host(dut):
    """A keyboard takes a command, then sends keys. One of them arrives with a wrong parity."""
    for seed in range(rounds(2)):
        rng = random.Random(seed)
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        bus = Pulls(dut)
        bus.set(CLK, 1)
        half = lambda: Timer(rng.randrange(30_000, 50_000), "ns")       # 10 to 16.7 kHz
        order = rng.choice([0xF4, 0xFF, 0xED])
        await chip.write(DATA, 0, t.ps2(CLK, DAT))
        await chip.load(0, t.PS2_HOST, {"BASE": 0, "CLK": CLK, "DAT": DAT, "HOLD": 400, "FIRST": order})
        await chip.run(1)
        await bus.wait(CLK, 0)
        start = get_sim_time("us")
        await bus.wait(CLK, 1)
        assert get_sim_time("us") - start >= 100 and bus.level(DAT) == 0, "no request to send"
        heard = []
        await Timer(rng.randrange(50, 300), "us")
        for k in range(11):                                              # the keyboard reads at the rising edge
            if k == 10:
                assert bus.level(DAT) == 1, "the stop bit must leave the wire free"
                bus.set(DAT, 0)                                          # acknowledge
                await Timer(10, "us")
            bus.set(CLK, 0)
            await half()
            bus.set(CLK, 1)
            heard.append(bus.level(DAT))
            await half()
            if k == 10:
                bus.set(DAT, 1)
        assert heard[:10] == s.ps2_bits(order)[1:], f"{heard}"
        assert await chip.receive(0) == 0
        reel = await keep.start(dut)
        keys = [0xFA, 0x1C, 0xF0, 0x1C, 0x5A, 0x00, 0xFF]
        for k, key in enumerate(keys):
            bits = s.ps2_bits(key)
            wrong = k == 4
            bits[9] ^= wrong
            await bus.wait(CLK, 1)
            await Timer(60, "us")
            assert bus.level(CLK) == 1
            for bit in bits:
                bus.set(DAT, bit)
                await half()
                bus.set(CLK, 0)
                await half()
                bus.set(CLK, 1)
            await Timer(5, "us")
            assert bus.level(CLK) == 0, "the chip holds the clock until the host took the key"
            assert await chip.receive(0) == key | wrong << 8
        await keep.stop(dut, reel, "ps2_host", [keep.ps2(CLK, DAT, keys, wrong=[4])])


# ---- JTAG ----------------------------------------------------------------------------------------------

@cocotb.test()
async def jtag(dut):
    """Two devices in a chain: their identities, an instruction for both, and their registers."""
    wires = dut.__getattr__("in")
    for seed in range(rounds(2)):
        rng = random.Random(seed)
        chip, _ = await power_up(dut)
        near, far = (s.JtagDevice(rng.getrandbits(32) | 1, rng.getrandbits(8)) for _ in range(2))
        for device in (near, far):
            device.state = rng.choice(list(s.TAP))                       # nobody knows where they wake up
        secrets = near.register, far.register
        new = rng.getrandbits(16)

        async def board():
            before = 1
            changed = {}
            last = int(dut.uo_out.value)
            while True:
                await dut.uo_out.value_change
                value, now = int(dut.uo_out.value), get_sim_time("ns")
                tck, tdi, tms = (value >> k & 1 for k in (2, 3, 4))
                for k in (3, 4):
                    if (value ^ last) >> k & 1:
                        assert not (tck and last >> 2 & 1) or not started, "TMS or TDI moves while TCK is high"
                        changed[k] = now
                if tck and not last >> 2 & 1 and started:
                    assert all(now - then >= 20 for then in changed.values()), "less than 20 ns of set-up"
                    middle = far.tdo if far.tdo is not None else 1
                    near.rise(tms, middle)
                    far.rise(tms, tdi)
                elif not tck and last >> 2 & 1 and started:
                    near.fall()
                    far.fall()
                    level = near.tdo if near.tdo is not None else 1
                    cocotb.start_soon(later(wires, 0x1E | level))
                last = value

        async def later(signal, value):
            await Timer(15, "ns")
            signal.value = value

        started = False
        await chip.write(DATA, 0, t.jtag(8, 9, 8, 5e6))
        await chip.load(0, t.JTAG, {"BASE": 0, "TMS": 10, "IR": 0x8888, "DR": new})
        watch = cocotb.start_soon(board())
        started = True
        reel = await keep.start(dut)
        await chip.run(1)
        words = [await chip.receive(0) for _ in range(6)]
        assert words[0] | words[1] << 16 == near.identity
        assert words[2] | words[3] << 16 == far.identity
        assert words[4] == 0x8811 and words[5] == secrets[0] | secrets[1] << 8
        await Timer(5, "us")
        assert (near.register, far.register) == (new & 255, new >> 8)
        assert near.state == far.state == "idle"
        watch.cancel()
        shifts = [("DR", 64, 0, far.identity << 32 | near.identity), ("IR", 16, 0x8888, 0x8811), ("DR", 16, new, secrets[0] | secrets[1] << 8)]
        await keep.stop(dut, reel, "jtag", [keep.jtag(keep.sent(8), keep.sent(9), keep.sent(10), keep.heard(8), shifts)])
        wires.value = 0x1F


# ---- SWD ------------------------------------------------------------------------------------------------
DIO = 5


@cocotb.test()
async def swd(dut):
    """Connects to a debug port, reads its identity, writes, reads back, meets WAIT and a wrong parity."""
    for seed in range(rounds(2)):
        rng = random.Random(seed)
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        dut.ext_oe.value = 0
        identity = 0x2BA01477
        port = s.SwdTarget({(0, 0): identity, (0, 4): rng.getrandbits(32), (1, 12): rng.getrandbits(32)})

        async def board():
            last = 1
            while True:
                await dut.uo_out.value_change
                clock = int(dut.uo_out.value) >> 2 & 1
                if clock and not last:
                    drive = port.rise(int(dut.bus.value) >> DIO & 1)
                    await Timer(rng.randrange(1, 30), "ns")
                    dut.ext_o.value = (drive or 0) << DIO
                    dut.ext_oe.value = (drive is not None) << DIO
                last = clock

        async def read(address, which=0):
            await chip.send(0, t.swd_request(address, 1, which))
            answer = await chip.receive(0)
            if answer & 7 != 1:
                return answer, None
            low, high = await chip.receive(0), await chip.receive(0)
            return answer, high << 16 | low

        async def write(address, word, which=0):
            for part in (t.swd_request(address, 0, which), word & 0xFFFF, word >> 16):
                await chip.send(0, part)
            return await chip.receive(0)

        await chip.write(DATA, 0, t.swd(8, DIO, 4e6))
        await chip.load(0, t.SWD, {"BASE": 0})
        watch = cocotb.start_soon(board())
        reel = await keep.start(dut)
        await chip.run(1)
        assert await read(0) == (1, identity)
        words = [rng.getrandbits(32) & ~1, 0x50000000]                   # bit 0 off: see "overrun" in docs/VERIFICATION.md
        assert await write(4, words[0]) == 1 and await write(8, words[1]) == 1
        assert await read(4) == (1, port.registers[0, 4])
        port.busy = 2
        assert await read(12, 1) == (2, None) and await write(4, 1, 1) == 2
        assert await read(12, 1) == (1, port.registers[1, 12])
        port.spoil = True
        assert (await read(12, 1))[0] == 9
        assert port.writes == [((0, 4), words[0]), ((0, 8), words[1])]
        assert port.mode == "idle" and dut.clash.value == 0
        watch.cancel()
        there = port.registers[1, 12]
        steps = [("IDCODE", "OK", identity), ("W CTRL/STAT", "OK", words[0]), ("W SELECT", "OK", words[1]),
                 ("R CTRL/STAT", "OK", port.registers[0, 4]), ("R APc", "WAIT"), ("W AP4", "WAIT"), ("R APc", "OK", there),
                 ("R APc", "OK", there, "wrong parity")]
        await keep.stop(dut, reel, "swd", [keep.swd(keep.sent(8), DIO, steps)])


# ---- CAN --------------------------------------------------------------------------------------------------
CELLS, TX, RX = 128, 136, 152
BUS = keep.heard(8)                                                     # the bus as the transceiver gives it to the chip


class Bus:
    """The chip behind a transceiver and nodes of the standard, all on one pair of wires."""

    def __init__(self, dut, rate, nodes, delay=120):
        self.dut, self.nodes, self.delay = dut, nodes, delay           # ns from TXD to the bus and to RXD
        self.chip, self.level, self.noise = 1, 1, 0
        self.out = [1] * len(nodes)
        self.wires = dut.__getattr__("in")
        self.wires.value = 0x1F
        self.tape = Tape(dut.uo_out, output(dut, 8))
        self.tasks = [cocotb.start_soon(self.listen())]
        for k, (node, ppm) in enumerate(nodes):
            self.tasks.append(cocotb.start_soon(self.clock(k, node, 1e9 / rate / node.TICKS * (1 + ppm / 1e6))))

    def update(self):
        level = min([self.chip, *self.out]) ^ self.noise
        if level != self.level:
            self.level = level
            cocotb.start_soon(self.arrive(level))

    async def arrive(self, level):
        await Timer(self.delay, "ns")
        self.wires.value = 0x1E | level

    async def listen(self):
        while True:
            await self.dut.uo_out.value_change
            cocotb.start_soon(self.depart(int(self.dut.uo_out.value) >> 2 & 1))

    async def depart(self, level):
        await Timer(self.delay, "ns")
        self.chip = level
        self.update()

    async def clock(self, k, node, tick):
        await Timer(random.randrange(1, 2000), "ns")
        start, n = get_sim_time("ps"), 0
        while True:
            n += 1
            await Timer(max(1, round(start + n * tick * 1000 - get_sim_time("ps"))), "ps")
            self.out[k] = node.tick(self.level)
            self.update()

    async def until(self, found, us=3000):
        async def wait():
            while not found():
                await Timer(1, "us")
        await with_timeout(wait(), us, "us")

    def stop(self):
        for task in self.tasks:
            task.cancel()
        self.wires.value = 0x1F
        return self.tape.stop()


async def can_chip(dut, rate):
    chip, _ = await power_up(dut)
    names = t.can_names(rate, CELLS, 8, 0, 1)
    await chip.write(DATA, 0, t.can(rate, rx=8))
    await chip.write(DATA, 64, t.can(rate, tx=8))
    await chip.write(DATA, CELLS, [0] * 8)
    await chip.load(0, t.CAN_EAR, {"BASE": 0, **names})
    await chip.load(1, t.CAN_MOUTH, {"BASE": 64, **names})
    await chip.run(3)
    return chip


def some_data(rng, size):
    return bytes(rng.choice([0, 255, 0x0F, 0xF0, rng.randrange(256)]) for _ in range(size))


@cocotb.test()
async def can_sender(dut):
    """Frames of the chip, at 500 kb/s and 1 Mb/s, heard by nodes whose clock is off by 0.3 %."""
    for seed in range(rounds(2)):
        rng = random.Random(seed)
        rate = (500e3, 1e6)[seed % 2]
        chip = await can_chip(dut, rate)
        nodes = [(s.CanNode(), 3000), (s.CanNode(), -3000)]
        bus = Bus(dut, rate, nodes, (120, 60)[seed % 2])
        sizes, wanted = [0, 8, rng.randrange(1, 8), rng.randrange(9)], []
        for k, size in enumerate(sizes):
            identifier, data = rng.choice([0, 0x7FF, rng.randrange(2048)]), some_data(rng, size)
            remote = 4 if k == 3 else 0
            data = b"" if remote else data
            wanted.append(s.can_body(identifier, data, remote=remote))
            reel = await keep.start(dut)
            await chip.write(DATA, TX, t.can_frame(identifier, data, remote))
            await chip.send(0, 1)
            assert await chip.receive(0) == 1, "not sent"
            for node, _ in nodes:
                assert node.heard[-1:] == [(identifier, False, bool(remote), remote or len(data), data)], node.errors
                assert len(node.heard) == k + 1 and not node.errors
            await keep.stop(dut, reel, "can_sender", [keep.can(BUS, rate, [(identifier, False, remote, data, s.can_sum(wanted[-1]))])])
        # the same frames once more, from the edges of the chip alone
        trace = bus.stop()
        starts = [k for k in range(1, len(trace)) if trace[k][0] - trace[k - 1][0] > 7e9 / rate]
        frames = [trace[a:b] for a, b in zip(starts, starts[1:] + [len(trace)])]
        for frame, body in zip(frames, wanted, strict=True):
            assert s.can_transmission(frame, rate, len(body) + 15) == body + s.can_sum(body)
        dut._log.info(f"{rate / 1e3:.0f} kb/s: {len(sizes)} frames")


@cocotb.test()
async def can_receiver(dut):
    """Frames with short and long identifiers. The chip acknowledges, alone, and reports a damaged one."""
    for seed in range(rounds(2)):
        rng = random.Random(seed)
        rate = (500e3, 1e6)[seed % 2]
        chip = await can_chip(dut, rate)
        node = s.CanNode()
        bus = Bus(dut, rate, [(node, rng.choice([-3000, 3000]))], (120, 60)[seed % 2])
        await Timer(60, "us")                                             # loads its alphabets, then 11 free bits
        for k in range(5):
            long = k % 2 == 1
            identifier = rng.randrange(1 << (29 if long else 11))
            remote = 3 if k == 2 else 0
            data = b"" if remote else some_data(rng, (8, 0, 0, 5, rng.randrange(9))[k])
            damaged = k == 4
            body = s.can_body(identifier, data, long, remote)
            reel = None if damaged else await keep.start(dut)
            node.waiting.append(body)
            if damaged:
                await bus.until(lambda: bus.level == 0)
                await Timer(round(rng.uniform(3, 30) * 1e9 / rate), "ns")
                bus.noise = 1
                bus.update()
                await Timer(round(1e9 / rate), "ns")
                bus.noise = 0
                bus.update()
            assert await chip.receive(0) == 2
            got = t.can_heard(await chip.read(DATA, RX, 11))
            assert got == (identifier, long, bool(remote), remote or len(data), data), f"{got}"
            await bus.until(lambda: not node.waiting)
            assert bool(node.errors) == damaged, node.errors
            await keep.stop(dut, reel, "can_receiver", [keep.can(BUS, rate, [(identifier, long, remote, data, s.can_sum(body))])])
        bus.stop()


@cocotb.test()
async def can_arbitration(dut):
    """Both start together. The chip gives way to a smaller identifier without a trace, hears that
    frame, and then sends its own. It wins against a larger one."""
    for seed in range(rounds(4)):
        rng = random.Random(seed)
        rate = (500e3, 1e6)[seed % 2]
        chip = await can_chip(dut, rate)
        node, third = s.CanNode(), s.CanNode()
        bus = Bus(dut, rate, [(node, 2000), (third, -2000)], (120, 60)[seed % 2])
        mine = rng.randrange(1, 2048)
        flip = 1 << rng.randrange(11)
        other = mine ^ flip
        data, theirs = some_data(rng, 3), some_data(rng, 4)
        await Timer(60, "us")                                             # loads its alphabets, then 11 free bits
        reel = await keep.start(dut)
        node.waiting.append(s.can_body(other, theirs))
        await chip.write(DATA, TX, t.can_frame(mine, data))
        await bus.until(lambda: len(third.heard) == 0 and bus.level == 0)
        await chip.send(0, 1)                                             # waits for the end of this frame
        node.waiting.append(s.can_body(other, theirs))
        assert await chip.receive(0) == 2
        first = await chip.receive(0)
        assert first == (2 if other < mine else 1)
        assert await chip.receive(0) == 3 - first
        await bus.until(lambda: len(third.heard) == 3)
        a, b = (mine, False, False, 3, data), (other, False, False, 4, theirs)
        assert third.heard == [b, *sorted([a, b])]
        assert not node.errors and not third.errors, f"{node.errors} {third.errors}"
        frames = [(number, False, 0, what, s.can_sum(s.can_body(number, what))) for number, _, _, _, what in [b, *sorted([a, b])]]
        await keep.stop(dut, reel, "can_arbitration", [keep.can(BUS, rate, frames)])
        bus.stop()

