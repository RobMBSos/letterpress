# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Programs against the fixed list B judges. Run tools/more_b.sh [name]."""

import base64
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import First, ReadOnly, ReadWrite, Timer
from cocotb.utils import get_sim_time

from chip import DATA, GATES
from test import power_up
import tape as keep

sys.path.insert(0, str(Path(__file__).resolve().parent / "more"))
import dmx_judge as dj
from more import dmx
import usbpd_judge as pd
from more import usbpd as power
import dali_judge as lamp
from more import dali as light
import mil1553_judge as mil
from more import mil1553 as avionics
import modbus_judge as mj
from more import modbus as mb
import arinc429_judge as aj
from more import arinc429 as arinc

US = 1_000_000
BROKEN = os.getenv("BREAK") == "yes"
SHORT = os.getenv("SHORT", "yes" if GATES else "no") == "yes"


def seeds():
    seed = base64.b64decode(os.getenv("SEED64", "")).decode()
    for i in range(int(os.getenv("SEEDS", 1))):
        yield random.Random(f"{seed}/{i}")


def now():
    return get_sim_time("ps")


async def load(dut, source, alphabet, idle=1, **names):
    dut.spi.value = 0b100  # a failed test can stop in the middle of a transfer
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    dut.ext_oe.value = 0
    getattr(dut, "in").value = idle
    await chip.write(DATA, 0, alphabet)
    await chip.load(0, source, dict(BASE=0, **names))
    return chip


class Wire:
    def __init__(self, dut, width=1):
        self.signal = dut.uo_out
        self.width = width
        self.traces = [[] for _ in range(width)]
        self.task = cocotb.start_soon(self.run())

    def sample(self):
        for i, trace in enumerate(self.traces):
            level = int(self.signal.value[2 + i])
            if not trace or trace[-1][1] != level:
                trace.append((now(), level))

    async def run(self):
        while True:
            await ReadOnly()
            self.sample()
            await self.signal.value_change

    def stop(self):
        self.task.cancel()
        return self.traces[0] if self.width == 1 else self.traces


async def drive(dut, *traces):
    start, value = now(), 0
    for at, i, bit in sorted((t, i, b) for i, trace in enumerate(traces) for t, b in trace):
        if start + at > now():
            await Timer(start + at - now(), "ps")
        value = value & ~(1 << i) | (bit or 0) << i
        getattr(dut, "in").value = value


def tape_start_number():
    if keep.ON and not keep.COUNT[0]:
        # Keep other test runs separate and leave their tapes in place.
        folder = Path("tapes/more_b")
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("*.json"):
            old.unlink()
            old.with_suffix(".bin").unlink(missing_ok=True)
        keep.COUNT[0] = max([0] + [int(p.stem) for p in Path("tapes").glob("*.bin")])


async def finish(dut, reel, name, judge):
    await keep.stop(dut, reel, name, [judge])
    if reel is not None:
        for ext in ("json", "bin"):
            path = Path(f"tapes/{reel}.{ext}")
            path.rename(path.parent / "more_b" / path.name)


@cocotb.test()
async def dmx512(dut):
    tape_start_number()
    for rng in seeds():
        size = 513 if os.getenv("FULL") == "yes" else rng.randint(8, 24)
        packets = [bytes([0]) + rng.randbytes(size - 1) for _ in range(2)]
        alphabet = dmx.alphabet(True)
        if BROKEN:
            alphabet[48] *= 2
        chip = await load(dut, dmx.TX, alphabet, COUNT=size)
        await chip.run(1)
        await Timer(40, "us")
        wire = Wire(dut)
        for packet in packets:
            await chip.write(DATA, 64, packet)
            # sigrok treats a leading mark over 88 us as a break, and
            # assumes 513 slots before looking for another break.
            reel = await keep.start(dut)
            await chip.send(0, 0)
            await Timer(max(1300, size * 45 + 145), "us")
            assert await chip.receive(0) == size
            await finish(dut, reel, "dmx", {"stack": [["dmx512", {"dmx": keep.sent(8)}]],
                     "show": "dmx512=data:error", "expect": [f"{b} / {hex(b)}" for b in packet]})
        assert [p.slots for p in dj.read(wire.stop(), now())] == packets
        tx, sent_size = chip.top, size
        size = 513 if os.getenv("FULL") == "yes" else rng.randint(8, 24)
        chip = await load(dut, dmx.RX, dmx.alphabet(False), COUNT=size)
        await chip.run(1)
        for damage, off in zip((None, "stop", None, "stop2", "cut", None), (0, 0, 0.0204, 0, 0, -0.0196)):
            packet = rng.randbytes(size)
            edges = dj.wave(packet[:3] if damage == "cut" else packet, brk=88, mab=8, off=off, shake=dj.most_shake(off) * 0.95,
                            rng=rng, spoil=(0, 2, damage) if damage and damage != "cut" else None)
            await drive(dut, edges)
            await Timer(1300, "us")
            assert await chip.receive(0, 10) == (0 if damage else size)
            if not damage:
                assert bytes(await chip.read(DATA, 64, size)) == packet
        dut._log.info(f"DMX TX {tx} RX {chip.top} words, 2 packets of {sent_size} sent, 3 of {size} received, 2 bad stops, 1 cut")


@cocotb.test()
async def arinc429(dut):
    for rng in seeds():
        for speed in (100_000, 12_500):
            def word():
                return aj.word(rng.randrange(256), rng.getrandbits(19), rng.randrange(4), rng.randrange(4))

            # At 12.5 kb/s the short gate run skips the gap between TX
            # words and the short and both-high errors. Keep recovery.
            brief = SHORT and speed == 12_500
            words = [word() for _ in range(1 if brief else 3)]
            alphabet = arinc.alphabet(speed, True)
            if BROKEN:
                alphabet[52] = 0
            chip = await load(dut, arinc.TX, alphabet, idle=0)
            await chip.run(1)
            await Timer(40, "us")
            wire = Wire(dut, 2)
            for value in words:
                await chip.send(0, value & 65535)
                await chip.send(0, value >> 16 & 32767)
                await Timer(38 * 1_000_000 // speed, "us")
            assert [w.value for w in aj.read(*wire.stop(), speed)] == words
            tx = chip.top
            chip = await load(dut, arinc.RX, arinc.alphabet(speed, False), idle=0)
            await chip.run(1)
            cases = [(0, "parity"), (0, None)] if brief else [
                (0, None), (0, "parity"), (-0.01, None), (0, "short"), (0, "both"), (0.01, None)]
            for off, damage in cases:
                value = word()
                traces = aj.wave([value], speed, off=off, shake=aj.most_shake(speed, off) * 0.9,
                                 rng=rng, spoil=(0, damage) if damage else None)
                await drive(dut, *traces)
                await Timer(5 * 1_000_000 // speed, "us")
                assert await chip.receive(0, 10) == int(not damage), (speed, off, damage)
                if not damage:
                    low, high = await chip.receive(0), await chip.receive(0)
                    assert low | high << 16 == value
            refused = [d for _, d in cases if d]
            dut._log.info(f"ARINC {speed} TX {tx} RX {chip.top} words, {len(words)} sent, "
                          f"{len(cases) - len(refused)} received, {'/'.join(refused)} refused")


async def peer(dut, device, width=1):
    """Call a judge at each output edge and every deadline, relative to connection."""
    start = now()
    while True:
        # Gate outputs can change one at a time at the same ps. Wait for
        # HDL evaluation, still early enough to drive a reply at that ps.
        await ReadWrite()
        t = now() - start
        pins = dut.uo_out.value
        if width == 2:
            reply = device.step(t, (int(pins[2]), int(pins[3])))
            p, n = reply or (0, 0)
            value = p | n << 1
        else:
            reply = device.step(t, int(pins[2]))
            value = 1 if reply is None else reply
        getattr(dut, "in").value = value
        assert not device.errors, device.errors
        if device.due is None:
            await dut.uo_out.value_change
        else:
            await First(dut.uo_out.value_change, Timer(max(1, device.due - t), "ps"))


@cocotb.test()
async def modbus19200(dut):
    await holding_registers(dut, 19200, "even")


@cocotb.test()
async def modbus115200(dut):
    await holding_registers(dut, 115200, "none")


async def holding_registers(dut, baud, parity):
    tape_start_number()
    for i, rng in enumerate(seeds()):
        unit = rng.randint(1, 246)
        regs = {a: rng.getrandbits(16) for a in range(128)}
        request = mj.question(unit, rng.randint(0, 120), rng.randint(1, 8))
        off = (0, 0.02, -0.02, 0.01999, -0.01999)[i % 5]
        requests = [(request, "crc"), request]
        if i in (0, 4):
            # Flip parity (first stop for 8N2) on a data byte or the last
            # CRC byte. Keep all data and the checksum intact.
            requests.insert(1, (request, (3 if i == 0 else 7, "parity")))
        if i == 0:
            requests += [(request, (3, "pause")), (request, (3, "stop")), request[:3],
                         mj.question(unit + 1, 1, 2), mj.question(unit, 127, 2),
                         mj.question(unit, 0, 0), mj.question(unit, 7, 1, 4), request]
        if SHORT and baud == 19200:
            # One parity error and a read. The fast mode still exercises
            # exceptions, addressing, CRC, pauses and damaged framing.
            requests = [(request, (3, "parity")), request]
        expected = [None if isinstance(q, tuple) or len(q) != 6 else mj.answer(q, regs, unit) for q in requests]
        short, long = mj.silences(baud)
        client = mj.Client(requests, baud, parity, off=off, shake=mj.most_shake(baud, off) * 0.9,
                           patience=round(long) + 100 * US, rng=rng)
        alphabet, source = mb.alphabet(baud), mb.source(baud)
        if BROKEN:
            if parity == "even":
                source = source.replace("say 0 1", "say 1 1")  # stuck high parity
            else:
                alphabet[52] ^= 0x100
        chip = await load(dut, source, alphabet, UNIT=unit)
        await chip.write(DATA, 128, list(regs.values()))
        await chip.run(1)
        await Timer(40, "us")
        board = cocotb.start_soon(peer(dut, client))
        reel = None
        wire = Wire(dut)
        for _ in range(125 * len(requests)):
            assert client.results == expected[:len(client.results)], (client.results, expected, off)
            if keep.ON and reel is None and len(client.results) == len(requests) - 1:
                reel = await keep.start(dut)
            await Timer(200, "us")
            if client.done:
                break
        board.cancel()
        assert client.results == expected and not client.errors, (client.results, expected, client.errors)
        replies = [r for r in expected if r]
        assert [f.data for f in mj.read(wire.stop(), baud, parity)] == replies
        if reel:
            data = replies[-1]
            values = [int.from_bytes(data[k:k + 2], "big") for k in range(3, len(data), 2)]
            stack = [["uart", {"rx": keep.sent(8), "baudrate": baud, "parity": parity,
                               "stop_bits": "1.0" if parity == "even" else "2.0"}],
                     ["modbus", {"scchannel": "RX", "cschannel": "TX"}]]
            want = [f"Slave ID: {unit}", "Function 3: Read Holding Registers", f"Byte count: {data[2]}",
                    *(f"0x{v:04X} / {v}" for v in values), "CRC correct"]
            await finish(dut, reel, "modbus", {"stack": stack, "show": "uart=rx-parity-err,modbus=sc", "expect": want})
        dut._log.info(f"Modbus {baud} {parity}, {chip.top} words, {len(requests)} requests, "
                      f"{len(replies)} responses, {off:+.5f} clock, t1.5/t3.5 {short / US:.3f}/{long / US:.3f} us, "
                      f"shortest turnaround {min(client.pauses) / US:.3f} us")


@cocotb.test()
async def mil1553(dut):
    for i, rng in enumerate(seeds()):
        address, sub, count = rng.randint(1, 30), rng.randint(1, 30), rng.randint(1, 8)
        if i == 4:
            count = 32
        data = [rng.getrandbits(16) for _ in range(count)]
        off = (0, 0.001, -0.001)[i % 3]
        shake = 12_500
        command = mil.command(address, 0, sub, count)
        query = mil.command(address, 1, sub, count)
        sent = [command, *map(mil.data, data)]
        alphabet = avionics.alphabet()
        if BROKEN:
            alphabet[48] *= 2
        chip = await load(dut, avionics.BC, alphabet, idle=0)
        await chip.write(DATA, 65, data)
        await chip.run(1)
        await Timer(40, "us")
        rt = mil.RemoteTerminal(address, wait=(4, 8, 12)[i % 3] * US, off=off, shake=shake, rng=rng)
        board = cocotb.start_soon(peer(dut, rt, 2))
        wire = Wire(dut, 2)
        for word, silent, spoil in [(command, 0, 0), (query, 1, 0), (query, 0, 1), (query, 0, 0)]:
            rt.silent, rt.spoil = silent, spoil
            await chip.send(0, word.value)
            await Timer((count + 3) * 20, "us")
            assert await chip.receive(0, 200) == int(not silent and not spoil), (word, silent, spoil, rt.errors)
            if not (silent or spoil):
                got = await chip.read(DATA, 128, 1 + word.transmit * count)
                assert got == [mil.status(address).value] + (data if word.transmit else [])
        board.cancel()
        heard = mil.read(*wire.stop())
        assert not rt.errors and len(rt.heard) == 4 and rt.memory[sub][:count] == data
        assert [[w[:2] for w in m] for m in heard] == [[w[:2] for w in m] for m in [sent, [query], [query], [query]]]
        bc = chip.top
        chip = await load(dut, avionics.RT, avionics.alphabet(), idle=0, RT=address, SUB=sub)
        reply = [rng.getrandbits(16) for _ in range(count)]
        await chip.write(DATA, 65, reply)
        messages = [(sent, (1, "parity")), (sent, (0, "code")), (sent, (count, "short")),
                    [mil.command(0, 1, sub, count)], sent, [query]]
        controller = mil.BusController(messages, off=off, shake=shake, rng=rng)
        await chip.run(1)
        board = cocotb.start_soon(peer(dut, controller, 2))
        for word in (command, query):
            assert await chip.receive(0, 1200) == word.value, controller.results
        await Timer(25, "us")
        board.cancel()
        assert not controller.errors and controller.done, (controller.results, controller.errors)
        assert controller.results[:4] == [None] * 4
        for (status, words), expect in zip(controller.results[4:], [[], reply], strict=True):
            assert status.same(mil.status(address)) and words == expect
        assert await chip.read(DATA, 129, count) == data
        wire = Wire(dut, 2)
        await drive(dut, *mil.wave([query], off=off, shake=shake, rng=rng))
        await Timer(35 + count * 20, "us")
        assert await chip.receive(0, 10) == query.value
        answer, = mil.read(*wire.stop())
        assert mil.check_answer([query], answer)[1] == reply
        dut._log.info(f"1553 BC {bc} RT {chip.top} words, 4 BC and 7 RT exchanges ({count} data words), response ps {controller.waits}")


@cocotb.test()
async def dali(dut):
    tape_start_number()
    for i, rng in enumerate(seeds()):
        address, level = rng.randrange(64), rng.randrange(1, 255)
        # One query per seed plus both error paths at nominal rate.
        half = (366_668_000, 466_665_000, lamp.HALF)[i % 3]
        off = lamp.HALF / half - 1
        gear = lamp.ControlGear(address, level=level, off=off, shake=500, rng=rng)
        alphabet = light.alphabet()
        if BROKEN:
            alphabet[48] *= 2
        chip = await load(dut, light.SOURCE, alphabet)
        await chip.run(1)
        await Timer(40, "us")
        board = cocotb.start_soon(peer(dut, gear))
        cases = [(1, 0, 256), (0, 1, 257), (0, 0, level)] if i == 2 else [(0, 0, level)]
        if SHORT:
            # The short gate run checks a collision and recovery, skips silence.
            cases = [(0, 1, 257), (0, 0, level)]
        for n, (silent, spoil, expected) in enumerate(cases):
            gear.silent, gear.spoil = silent, spoil
            command = lamp.forward(address, lamp.LEVEL)
            # Record the first forward frame. Later ones can have a long
            # settling pause before them that trips the sigrok decoder.
            reel = await keep.start(dut) if n == 0 else None
            await chip.send(0, command)
            await Timer(34000, "us")
            got = await chip.receive(0, 5500)
            assert got == expected, (got, expected, off)
            assert gear.heard[-1].value == command and not gear.errors
            await finish(dut, reel, "dali", {"stack": [["dali", {"dali": keep.sent(8)}]], "show": "dali=raw",
                         "expect": ["Startbit: 1", f"Raw data: {command >> 8:02X}", "Raw data: A0"]})
        board.cancel()
        assert len(gear.heard) == len(cases)
        dut._log.info(f"DALI {chip.top} words, queries {len(cases)}, {off:+.5f} clock, reply {level}")


async def cc(dut, port, outputs):
    start = now()
    while True:
        await ReadWrite()  # sample data and enable together, as in peer()
        t = now() - start
        level = int(dut.uio_out.value[0]) if int(dut.uio_oe.value[0]) else None
        if not outputs or outputs[-1][1] != level:
            outputs.append((t, level))
        other = port.step(t, level)
        assert not port.errors, port.errors
        dut.ext_oe.value = int(other is not None)
        dut.ext_o.value = other or 0
        events = [dut.uio_out.value_change, dut.uio_oe.value_change]
        if port.due is not None:
            events.append(Timer(max(1, port.due - t), "ps"))
        await First(*events)


def pd_lines(header, objects):
    crc = int.from_bytes(pd.crc(pd.payload(header, objects)), "little")
    return [f"H:{header:04x}", *(f"[{i}]{o:08x}" for i, o in enumerate(objects)), f"CRC:{crc:08x}", "EOP"]


async def pd_tape(dut, reel, first, second):
    if reel is not None:
        # The decoder waits a millisecond for another edge before it
        # reports the last packet.
        await Timer(1100, "us")
        await finish(dut, reel, "usbpd", {"stack": [["usb_power_delivery", {"cc1": 0}]],
                     "show": "usb_power_delivery=header:data:crc:eop:warnings", "expect": first + second})


async def pd_damage(dut, chip, header, objects, damage):
    start = now()
    trace = pd.wave(header, objects, spoil=damage)
    wire = []

    async def watch():
        while True:
            await ReadOnly()
            if int(dut.uio_oe.value[0]):
                wire.append(now())
            await dut.uio_oe.value_change

    watcher = cocotb.start_soon(watch())
    for t, b in trace:
        if start + t > now():
            await Timer(start + t - now(), "ps")
        dut.ext_oe.value = int(b is not None)
        dut.ext_o.value = b or 0
    await Timer(200, "us")
    assert await chip.receive(0, 400) == 0, damage
    watcher.cancel()
    assert not wire, f"GoodCRC after {damage}"


@cocotb.test()
async def usbpd(dut):
    tape_start_number()
    for i, rng in enumerate(seeds()):
        off = (0, 0.1, -0.1)[i % 3]
        image = power.image()
        if BROKEN:
            image[112:128] = [1] * 16
        chip = await load(dut, power.TX, image)
        await chip.run(1)
        await Timer(40, "us")
        cases = ("silent", "crc", "good") if i == 0 else ("good",)
        for case in cases:
            port = pd.Port(off=off, shake=0.015, rng=rng, silent=int(case == "silent"), spoil=int(case == "crc"))
            outputs = []
            board = cocotb.start_soon(cc(dut, port, outputs))
            objects = (rng.getrandbits(32),)
            header = pd.header(pd.REQUEST, 1, rng.randrange(8))
            fields = power.nibbles(header, objects)
            await chip.write(DATA, 128, fields)
            reel = await keep.start(dut) if case == "good" else None
            await chip.send(0, len(fields))
            await Timer(1250, "us")
            got = await chip.receive(0, 200)
            board.cancel()
            message = pd.read(outputs)
            assert (message.header, message.objects) == (header, objects)
            assert got == int(case == "good"), (got, case, port.errors)
            assert len(port.heard) == 1 and not port.errors
            ack = pd.header(pd.GOOD_CRC, 0, message.id, 1, 1, 0)
            await pd_tape(dut, reel, pd_lines(header, objects), pd_lines(ack, ()))
        tx = chip.top
        chip = await load(dut, power.RX, power.image())
        await chip.run(1)
        await Timer(40, "us")
        if i == 0:
            for damage in ("crc", "symbol", "eop"):
                await pd_damage(dut, chip, header, objects, damage)
        port = pd.Port(off=off, shake=0.015, rng=rng)
        objects = tuple(rng.getrandbits(32) for _ in range((2, 1, 7, 3, 5)[i % 5]))
        identifier = rng.randrange(8)
        port.next_id = identifier
        port.send(pd.SOURCE_CAPABILITIES, objects)
        outputs = []
        reel = await keep.start(dut)
        board = cocotb.start_soon(cc(dut, port, outputs))
        await Timer(100, "us")
        sent, _ = port.expect
        await Timer(900, "us")
        received = await chip.receive(0, 500)
        await Timer(30, "us")
        board.cancel()
        fields = power.nibbles(pd.header(pd.SOURCE_CAPABILITIES, len(objects), identifier, 1, 1), objects)
        assert received == len(fields), (received, off, port.errors)
        assert await chip.read(DATA, 192, received) == fields
        assert port.sent == [(pd.SOURCE_CAPABILITIES, objects)] and not port.errors
        answer = pd.read(outputs)
        gap = pd.check_answer(sent, answer)
        ack = pd.header(pd.GOOD_CRC, 0, identifier, 0, 0, 0)
        assert answer.header == ack
        await pd_tape(dut, reel, pd_lines(sent.header, objects), pd_lines(ack, ()))
        dut._log.info(f"USB PD TX {tx} RX {chip.top} words, clock {off:+.2f}, requests {len(cases)}, "
                      f"1 capabilities message with {len(objects)} objects, GoodCRC after {gap / US:.3f} us")
