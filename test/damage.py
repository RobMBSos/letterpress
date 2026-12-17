# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Signals that arrive damaged. Two promises, for every link with a check sum:

1. What the chip reports as good is exactly what was sent, whatever happened on the wire.
2. The next clean frame comes in.

The damage is random: spikes, bursts of noise, a line that goes quiet, a frame that is cut."""

import random

import cocotb
from cocotb.triggers import Timer, with_timeout
from cocotb.utils import get_sim_time

import programs as p
import standards as s
from chip import DATA, rounds
from learned import RX, Bus, can_chip, some_data
from links import Tape, low_bytes, low_words, play, usb_hear, usb_put, usb_token_of_host, usb_view
from test import power_up
import taught as t

KINDS = ["spike", "burst", "quiet", "cut", "wrong half"]


def damage(wave, rng, kind, levels, quiet, unit):
    """The wave with one piece of it replaced. `unit` is the length of a bit in nanoseconds."""
    end = wave[-1][0]
    begin = rng.uniform(0, end * 0.97)
    hits = []                                                            # (from, to, level or None: the opposite one)
    if kind == "spike":
        for _ in range(rng.randrange(1, 4)):
            at = rng.uniform(0, end)
            hits.append((at, at + rng.uniform(0.1, 0.6) * unit, None))
    elif kind == "burst":
        stop = begin + rng.uniform(2, 30) * unit
        while begin < stop:
            step = rng.uniform(0.1, 1.5) * unit
            hits.append((begin, begin + step, rng.choice(levels)))
            begin += step
    elif kind == "quiet":
        hits.append((begin, begin + rng.uniform(0.3, 40) * unit, quiet))
    elif kind == "cut":
        hits.append((begin, end, quiet))
    else:
        hits.append((begin, begin + rng.uniform(0.3, 1.2) * unit, None))

    def level(at):
        now = quiet
        for when, value in wave:
            if when > at:
                break
            now = value
        for start, stop, value in hits:
            if start <= at < stop:
                now = value if value is not None else levels[1 - levels.index(now)] if now in levels[:2] else now
        return now

    times = sorted({when for when, _ in wave} | {x for start, stop, _ in hits for x in (start, stop) if 0 <= x <= end})
    result, last = [], None
    for at in times:
        now = level(at)
        if now != last:
            result.append((at, now))
            last = now
    if result[-1][1] != wave[-1][1]:
        result.append((end + 1, wave[-1][1]))
    return result


def worst_bit(clean, hurt, unit):
    """The largest share of one bit in which the two waves differ. The pattern that starts a packet
    does not count, nor does anything after the first bit of its end: a receiver may take an end
    that was cut short."""
    def level(wave, at):
        return next((value for when, value in reversed(wave) if when <= at), None)
    bits = int(clean[-1][0] / unit)
    differ = lambda k: sum(level(clean, at) != level(hurt, at) for at in ((k + (i + 0.5) / 10) * unit for i in range(10))) / 10
    return max(differ(k) for k in range(8, bits - 2))


@cocotb.test()
async def damaged_ethernet(dut):
    """Damaged frames of 10BASE-T, each followed by a clean one."""
    wires = dut.__getattr__("in")
    for seed in range(rounds(2)):
        rng = random.Random(1000 + seed)
        put = lambda level: setattr(wires, "value", 0x1C | {1: 0b01, -1: 0b10, 0: 0b11}[level])
        put(0)
        chip, _ = await power_up(dut)
        await chip.write(DATA, 0, p.ethernet(rx=(8, 9)))
        await chip.load(0, p.ETH_RX, {"BASE": 0})
        refused = harmless = silent = 0
        for k in range(10):
            frame = bytes(rng.choice([0, 255, 0x55, rng.randrange(256)]) for _ in range(rng.choice([60, 61, 64])))
            kind = None if k % 2 else rng.choice(KINDS)
            wave = s.ethernet_wave(frame, 7, rng.choice([-100, 100]), lambda: rng.uniform(-5, 5))
            if kind:
                wave = damage(wave, rng, kind, [1, -1, 0], 0, 100)
            await chip.run(1)
            await Timer(30, "us")                                         # loads its alphabet
            await play(wave, put)
            put(0)
            await Timer(2, "us")
            length = await chip.receive(0) if (await chip.status())["out"] & 1 else None
            if length:
                got = low_bytes(await chip.read(DATA, 64, (length + 1) // 2), length)
                assert (length, got[:-4]) == (len(frame) + 4, frame), f"seed {seed}, {kind}: a wrong frame passed as good"
            assert kind or length, f"seed {seed}: a clean frame was lost after damage"
            refused += length == 0
            silent += length is None
            harmless += bool(kind and length)
            await chip.run(0)
        dut._log.info(f"seed {seed}: 5 damaged frames, {refused} refused, {silent} never seen, {harmless} harmless, and 5 clean ones received")
    wires.value = 0x1F


@cocotb.test()
async def damaged_usb_host(dut):
    """The chip is the host and the answer of the device arrives damaged. It must not be acknowledged."""
    for seed in range(rounds(8)):
        rng = random.Random(2000 + seed)
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        dut.pull.value = 0xFE
        payload = bytes(rng.randrange(256) for _ in range(8))
        token = int.from_bytes(s.bytes_of(s.usb_token(s.IN, 5, 1)[8:]), "little")
        await chip.write(DATA, 0, p.usb_low_speed(0, 1))
        await chip.load(0, p.USB_HOST, {"BASE": 0, "TOKEN": token})
        for kind in (rng.choice(KINDS) if seed else "no answer", None):
            hear = cocotb.start_soon(usb_token_of_host(dut))
            await chip.run(1)
            _, _, end = await with_timeout(hear, 300, "us")
            await Timer(round((end + 3 * s.BIT - get_sim_time("ns")) * 1000), "ps")
            wave = s.usb_wave(s.usb_data(s.DATA1, payload))
            if kind == "no answer":
                wave = [(0, "Z")]
            elif kind:
                wave = damage(wave[:-1], rng, kind, ["K", "J", "0"], "J", s.BIT) + [(wave[-1][0] + 2, "Z")]
            tape = Tape(dut.bus, usb_view)
            await play(wave, lambda level: usb_put(dut, level))
            stop = get_sim_time("ns")
            await Timer(60, "us")
            trace = [x for x in tape.stop() if x[0] > stop + s.BIT]       # what the chip says after the device
            answer = await chip.receive(0)
            if answer == 0xEE:
                assert kind, "a clean packet was refused"
                assert not trace, f"seed {seed}, {kind}: a damaged packet was acknowledged"
            else:
                assert answer == 64 + 5 and low_bytes(await chip.read(DATA, 64, 4)) == payload, f"seed {seed}, {kind}: wrong data passed as good"
                assert trace, "a good packet was not acknowledged"
            dut._log.info(f"seed {seed}: {kind or 'clean'}, {'refused' if answer == 0xEE else 'received'}")
            await chip.run(0)


@cocotb.test()
async def damaged_usb_device(dut):
    """The chip is a device. It stays silent after a damaged token and after one for another address."""
    for seed in range(rounds(6)):
        rng = random.Random(3000 + seed)
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        dut.pull.value = 0xFE
        payload = bytes(rng.randrange(256) for _ in range(8))
        address, endpoint = rng.randrange(128), rng.randrange(16)
        bits = s.usb_token(s.IN, address, endpoint)
        token = int.from_bytes(s.bytes_of(bits[8:]), "little")
        await chip.write(DATA, 0, p.usb_low_speed(0, 1))
        await chip.write(DATA, 64, low_words(payload))
        await chip.load(0, p.USB_DEVICE, {"BASE": 0, "TOKEN": token})
        await chip.run(1)
        await Timer(30, "us")
        usb_put(dut, "J")
        await Timer(2, "us")
        for kind in ("another address", "one bit wrong", "damage", "damage"):
            wave = s.usb_wave(bits)
            if kind == "another address":
                wave = s.usb_wave(s.usb_token(s.IN, address ^ 1 << rng.randrange(7), endpoint))
            elif kind == "one bit wrong":
                at = rng.randrange(8, 24)
                wave = s.usb_wave(bits[:at] + [1 - bits[at]] + bits[at + 1 :])
            else:
                while True:                                               # damage that a receiver may repair does not count
                    hurt = damage(wave[:-1], rng, rng.choice(KINDS[1:]), ["K", "J", "0"], "J", s.BIT)
                    if worst_bit(wave, hurt, s.BIT) > 0.8:
                        break
                wave = hurt + [(wave[-1][0] + 2, "Z")]
            tape = Tape(dut.bus, usb_view)
            await play(wave, lambda level: usb_put(dut, level))
            stop = get_sim_time("ns")
            await Timer(20, "us")
            assert not [x for x in tape.stop() if x[0] > stop + s.BIT], f"seed {seed}: the device answered after {kind}"
        wave = s.usb_wave(bits)
        end = get_sim_time("ns") + wave[-2][0]
        answer = cocotb.start_soon(play(wave, lambda level: usb_put(dut, level)))
        await answer
        pid, data, _ = await with_timeout(cocotb.start_soon(usb_hear(dut, end, "the data")), 300, "us")
        assert (pid, data) == (s.DATA1, payload)


@cocotb.test()
async def damaged_can(dut):
    """Noise on a CAN bus. Damaged frames are told to everybody and sent again, until each one has arrived."""
    for seed in range(rounds(2)):
        rng = random.Random(4000 + seed)
        rate = (500e3, 1e6)[seed % 2]
        chip = await can_chip(dut, rate)
        node = s.CanNode()
        bus = Bus(dut, rate, [(node, rng.choice([-2000, 2000]))], (120, 60)[seed % 2])
        await Timer(60, "us")
        for k in range(4):
            identifier, data = rng.randrange(2048), some_data(rng, rng.randrange(1, 9))
            node.waiting.append(s.can_body(identifier, data))
            await bus.until(lambda: bus.level == 0)
            for _ in range(rng.randrange(1, 4) if k < 3 else 0):
                await Timer(round(rng.uniform(1, 40) * 1e9 / rate), "ns")
                bus.noise = 1
                bus.update()
                await Timer(round(rng.uniform(0.2, 3) * 1e9 / rate), "ns")
                bus.noise = 0
                bus.update()
            assert await chip.receive(0) == 2
            got = t.can_heard(await chip.read(DATA, RX, 11))
            assert got == (identifier, False, False, len(data), data), f"seed {seed}: {got}"
            await bus.until(lambda: not node.waiting)
        dut._log.info(f"seed {seed}: {len(node.errors)} frames sent again, none lost, none wrong")
        bus.stop()
