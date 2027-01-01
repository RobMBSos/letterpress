# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""10BASE-T pin checks. CORE_SEED selects data. Time in ps.

JITTER is peak edge displacement in ns. REF_PPM=0 tests a remote clock
relative to ideal 10 Mb/s. REF_PPM=80 uses the simulated 16,668 ps clock.
"""

import os
import random
import zlib

import cocotb
from cocotb.triggers import Timer, ReadOnly
from cocotb.utils import get_sim_time

from chip import DATA
from test import power_up
from core import tenbase as eth
from standards import Wrong, ethernet_frame, ethernet_wave

OWN = bytes.fromhex("02 68 13 c2 74 35")
GROUP = bytes.fromhex("01 80 c2 12 34 56")
BROADCAST = b'\xff' * 6
SEED = os.getenv("CORE_SEED", "core-1")
US = 1000000
MS = 1000 * US


def now():
    return get_sim_time("ps")


async def delay(ps):
    await Timer(round(ps), "ps")


async def start(dut, sense=True, broken=False, calm=None):
    dut.spi.value = 4
    dut.pull.value = 255
    dut.ext_oe.value = dut.ext_o.value = 0
    getattr(dut, "in").value = 0
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    sizes = []
    for i, source in enumerate((eth.transmit(sense), eth.receive(), eth.monitor(), eth.link())):
        sizes.append(await chip.load(i, source))
    page = eth.config(OWN, GROUP, broken=broken)
    if calm is not None:
        page[64+58] = int(calm) << 8 | 3
    await chip.write(DATA, 0, page)
    await chip.run(15)
    await delay(30 * US)
    print("Station words", sizes, "including loader", chip.top)
    return chip


async def observe(dut, trace):
    while True:
        await ReadOnly()
        pins = int(dut.uo_out.value) >> 2 & 3
        sign = (pins & 1) - (pins >> 1)
        if not trace or sign != trace[-1][1]:
            trace.append((now(), sign))
        await dut.uo_out.value_change


def frames(trace):
    packet = []
    for t, sign in trace:
        if sign or packet:
            packet.append((t / 1000, sign))
        if not sign and packet:
            yield packet
            packet = []


async def signal(dut, frame, ppm=0, jitter=0, skip=0, tail=300, gap=9600, damage=None):
    rng = random.Random(SEED + frame.hex())
    wave = ethernet_wave(frame, ppm=ppm, jitter=lambda: rng.uniform(-jitter, jitter))
    assert 0 <= skip <= 5
    start = now()
    unit = 100 * (1 + ppm / 1e6)
    trim = unit * skip
    end = (len(frame) + 12) * 8 * unit
    if damage == "crc":
        # Change payload alone. Leave the transmitted FCS intact.
        different = frame[:12] + bytes([frame[12] ^ 16]) + frame[13:]
        changed = ethernet_wave(different)
        join = end - 3150
        wave = [p for p in changed if p[0] < join] + [p for p in wave if p[0] >= join]
    if damage == "bit":
        wave = [p for p in wave if p[0] < end] + [(end, -1), (end + 50, 1), (end + 400, 0)]
        end += 100
    if damage == "cut":
        wave = wave[:len(wave)//2]
        end = wave[-1][0] + 30
    for t, level in wave[:-1]:
        if t < trim:
            getattr(dut, "in").value = 1 if level > 0 else 2
            continue
        target = start + round((t - trim) * 1000)
        if target > now():
            await delay(target - now())
        getattr(dut, "in").value = 1 if level > 0 else 2 if level < 0 else 0
    await delay(start + (end + tail - trim) * 1000 - now())
    getattr(dut, "in").value = 0
    await delay((gap - tail) * 1000)


def make(rng, length, dest=OWN):
    return dest + rng.randbytes(length - 6)


def body(frame):
    return frame + zlib.crc32(frame).to_bytes(4, "little")


async def link_by_frame(dut, chip):
    await signal(dut, make(random.Random(2), 60))
    state = await chip.read(DATA, 192, 11)
    assert state[0] == 1 and state[10] == 0, state


async def fetch(chip, head, seq, frame):
    n = len(frame) + 4
    length = (await chip.read(DATA, 208 + seq % 16))[0]
    assert length == n, (seq, length, n)
    count = (n + 1) // 2
    first = min(count, 1024 - head)
    got = await chip.read(DATA, head, first)
    if first < count:
        got += await chip.read(DATA, 224, count - first)
    raw = b''.join(x.to_bytes(2, "little") for x in got)[:n]
    assert raw == body(frame), (seq, raw[:20], frame[:20])
    return 224 + (head + count - 224) % 800


@cocotb.test()
async def basics(dut):
    chip = await start(dut)
    await chip.send(0, 800)
    assert await chip.receive(0) == 0
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    for frame in (make(rng, 60), make(rng, 61), make(rng, 62)):
        await signal(dut, frame)
    state = await chip.read(DATA, 192, 20)
    print("first RX state", state)
    assert state[10] == 3
    frame = make(rng, 17)
    await chip.write(DATA, 512, eth.packet(frame))
    trace = []
    t = cocotb.start_soon(observe(dut, trace))
    await chip.send(0, 512)
    await chip.send(0, 512)
    assert await chip.receive(0) == 522
    assert await chip.receive(0) == 522
    await delay(2 * US)
    t.cancel()
    packets = list(frames(trace))
    assert len(packets) == 2, (len(packets), trace[:12], trace[-12:])
    for wave in packets:
        assert ethernet_frame(wave) == frame.ljust(60, b'\x00')
    gap = packets[1][0][0] - packets[0][-1][0] + 300
    assert gap >= 9600
    print("TX padded 17 to 60 bytes. Queued frame gap ns", gap)


@cocotb.test()
async def inbound(dut):
    chip = await start(dut)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    ref = int(os.getenv("REF_PPM", "0"))
    sequences = [60, 61, 62, 63, 1513, 1514, 97, 129, 80, 500] * 2
    head = 224
    for seq, size in enumerate(sequences):
        frame = make(rng, size, (OWN, BROADCAST, GROUP)[seq % 3])
        ppm = ref + (-100 if seq & 1 else 100)
        await signal(dut, frame, ppm, float(os.getenv("JITTER", "13.5")), seq % 6,
                     (250, 300, 450)[seq % 3])
        state = await chip.read(DATA, 192, 11)
        if state[10] != seq + 1:
            raw = await chip.read(DATA, 224, 800)
            start_at = head - 224
            sample = raw[start_at:] + raw[:start_at]
            expected = eth.words(body(frame))
            match = next((i for i, word in enumerate(expected) if sample[i] != word), len(expected))
            raise AssertionError((seq, size, ppm, state, "matched words", match))
        head = await fetch(chip, head, seq, frame)
        assert head == state[9]
    print("Verified", len(sequences), "RX frames and FCS, lengths 64..1518,", ref, "±100 ppm",
          os.getenv("JITTER", "13.5"), "ns jitter")


@cocotb.test()
async def outbound(dut):
    chip = await start(dut)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    trace = []
    capture = cocotb.start_soon(observe(dut, trace))
    sizes = [14, 15, 58, 59, 60, 61, 62, 63, 1513, 1514] * 2
    for i, size in enumerate(sizes):
        frame = make(rng, size)
        await chip.write(DATA, 224, eth.packet(frame))
        await chip.send(0, 224)
        assert await chip.receive(0) == 225 + (size + 1) // 2
        packet = list(frames(trace))[-1]
        assert ethernet_frame(packet) == frame.ljust(60, b'\x00')
        for ns, level in packet:
            ticks = (ns - packet[0][0]) / (3 * 16.668)
            assert abs(ticks - round(ticks)) < 1e-6
        trace.clear()
    capture.cancel()
    print("Verified", len(sizes), "TX frames, sizes 14..1514 before padding, 3 clocks per half bit")


async def pulse(dut, ns, polarity=1):
    getattr(dut, "in").value = polarity
    await delay(ns*1000)
    getattr(dut, "in").value = 0


@cocotb.test()
async def pulses(dut):
    chip = await start(dut)
    trace = []
    capture = cocotb.start_soon(observe(dut, trace))
    for _ in range(3):
        await pulse(dut, 100, 2)
        await delay(50 * US)
    assert (await chip.read(DATA, 193))[0] == 3
    await pulse(dut, 60)
    start_t = now()
    await delay(3 * US)
    assert (await chip.read(DATA, 192, 2)) == [0, 0]
    await delay(7 * MS - (now() - start_t))
    await pulse(dut, 200)
    await delay(3 * US)
    state = await chip.read(DATA, 192, 16)
    assert state[0] == 1, state
    await delay(start_t + 15.7 * MS - now())
    rx_start = now()
    await signal(dut, make(random.Random(SEED), 1514))
    rx_stop = now()
    assert await chip.read(DATA, 202) == [1]
    await delay(start_t + 32 * MS - now())
    await pulse(dut, 100)
    await delay(2 * MS)
    capture.cancel()
    bursts = list(frames(trace))
    assert len(bursts) == 2, bursts
    assert rx_start < bursts[0][0][0]*1000 < rx_stop
    for wave in bursts:
        assert len(wave) == 2 and wave[0][1] == 1
        assert 60 <= wave[1][0] - wave[0][0] <= 200
    period = bursts[1][0][0] - bursts[0][0][0]
    assert 8e6 < period < 24e6
    print("NLP period and width ns", period, bursts[0][1][0] - bursts[0][0][0],
          "reverse count 3, 60 and 200 ns at 7 ms acquired link")


@cocotb.test()
async def timeout_link(dut):
    chip = await start(dut)
    await link_by_frame(dut, chip)
    await delay(50 * MS)
    assert await chip.read(DATA, 192) == [1]
    for ms in range(51, 76):
        await delay(MS)
        if await chip.read(DATA, 192) == [0]:
            print("Lost link by ms", ms, "after last frame")
            break
    else:
        raise AssertionError("link stuck up")


@cocotb.test()
async def rejected(dut):
    chip = await start(dut)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    for i, (n, defect) in enumerate(((59, None), (1515, None), (89, "crc"),
                                     (63, "cut"), (60, "bit"), (60, "foreign"))):
        bad = make(rng, n, b'ABCDEF' if defect == "foreign" else OWN)
        await signal(dut, bad, damage=defect)
        await signal(dut, make(rng, 60 + i))
        state = await chip.read(DATA, 192, 16)
        assert state[10] == i+1, (i, state)
        assert await chip.read(DATA, 208+i) == [64+i]
    await chip.write(DATA, 194, [0])
    await signal(dut, bad)
    assert await chip.read(DATA, 202) == [7]
    print("Runt, giant, wrong FCS, loss, extra bit, foreign address dropped, next good accepted")


@cocotb.test()
async def spacing(dut):
    chip = await start(dut)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    for gap in (9600, 4700, 3000, 2000, 1000, 500, 300):
        start_count = (await chip.read(DATA, 202))[0]
        for i in range(6):
            await signal(dut, make(rng, 61 + i, GROUP), gap=gap)
        await delay(6 * US)
        count = (await chip.read(DATA, 202))[0]
        print("Gap ns", gap, "received", count - start_count, "of 6")
        if count - start_count != 6:
            assert gap < 9600
            break


async def carrier_edges(dut, trace):
    while True:
        await ReadOnly()
        level = int(dut.uo_out.value) >> 4 & 1
        if not trace or trace[-1][1] != level:
            trace.append((now(), level))
        await dut.uo_out.value_change


@cocotb.test()
async def together(dut):
    rng = random.Random(SEED)
    for sense in (True, False):
        chip = await start(dut, sense)
        await link_by_frame(dut, chip)
        tx, rx = make(rng, 65), make(rng, 160)
        await chip.write(DATA, 700, eth.packet(tx))
        trace, carrier = [], []
        capture = cocotb.start_soon(observe(dut, trace))
        busy = cocotb.start_soon(carrier_edges(dut, carrier))
        start_t = now()
        end = start_t + (len(rx) + 12) * 800000
        incoming = cocotb.start_soon(signal(dut, rx))
        await delay(4 * US)
        await chip.send(0, 700)
        await incoming
        assert await chip.receive(0) == 734
        capture.cancel()
        busy.cancel()
        wave, = frames(trace)
        assert ethernet_frame(wave) == tx
        assert await chip.read(DATA, 202) == [1]
        await fetch(chip, 224, 0, rx)
        gap = wave[0][0] - end / 1000
        assert gap >= 9600 if sense else gap < 0
        assert len(carrier) == 3, carrier
        rising, falling = (carrier[1][0] - start_t)/1000, (carrier[2][0] - end)/1000
        print("Carrier on/off ns", rising, falling, "defer", sense, "TX minus RX end ns", gap)
        assert 0 <= rising <= 1000 and 0 <= falling <= 1000


@cocotb.test()
async def collision(dut):
    chip = await start(dut)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    tx = make(rng, 200)
    await chip.write(DATA, 700, eth.packet(tx))
    for seed, slots in ((1, 1), (2, 0)):
        await chip.write(DATA, 62, [seed])
        trace = []
        capture = cocotb.start_soon(observe(dut, trace))
        await chip.send(0, 700)
        await delay(30 * US)
        hit = now()
        await signal(dut, make(rng, 60), damage="cut")
        assert await chip.receive(0) == 801
        capture.cancel()
        state = await chip.read(DATA, 59, 5)
        assert state[:3] == [700, 1, 1] and state[4] == slots, state
        first, retry = frames(trace)
        assert ethernet_frame(retry) == tx
        jam_end = first[-1][0] - 300
        gap = retry[0][0] - jam_end
        print("Collision to jam end ns", jam_end - hit/1000, "backoff slots", slots, "gap ns", gap)
        assert 3200 <= jam_end - hit/1000 < 10000
        assert gap >= slots * 51200 + 9600
        # The last 32 bits are four octets of 0x55.
        for i in range(64):
            sample = jam_end - (63.5-i)*50
            level = next(s for t, s in reversed(first) if t <= sample)
            assert level == (-1, 1, 1, -1)[i % 4]


@cocotb.test(timeout_time=55, timeout_unit="ms")
async def exhausted(dut):
    chip = await start(dut)
    await link_by_frame(dut, chip)
    await chip.write(DATA, 700, eth.packet(make(random.Random(SEED), 140)))
    # Short sequence for simulation. Still exercises every window, including k=10.
    await chip.write(DATA, 62, [6217])
    slots = [1, 3, 1, 9, 7, 11, 112, 143, 84, 48, 64, 0, 64, 48, 84]
    await chip.send(0, 700)
    for i in range(16):
        while int(dut.uo_out.value) >> 2 & 3 != 2:
            await dut.uo_out.value_change
        if i:
            gap = (now() - last_stop) / 1000
            assert 9600 <= gap - slots[i-1] * 51200 < 16000, (i, gap)
        await delay(20 * US)
        other = cocotb.start_soon(pulse(dut, 8000))
        await delay(3 * US)
        while (int(dut.uo_out.value) >> 2 & 3) in (1, 2):
            await dut.uo_out.value_change
        last_stop = now()
        await other
        assert await chip.read(DATA, 60) == [i + 1]
    assert await chip.receive(0) == 65535
    assert await chip.read(DATA, 60, 2) == [16, 1023]
    print("16 collisions, slots", slots, "gave up")


@cocotb.test()
async def bursts(dut):
    chip = await start(dut)
    start_t = now()
    for n, spacing in ((33, 62500), (17, 125000)):
        for _ in range(n):
            await pulse(dut, 100)
            await delay((spacing - 100)*1000)
        assert await chip.read(DATA, 192) == [int(n == 17)]
        if n == 33:
            for offset in (3990, 5980, 7970):
                await delay(start_t + offset * US - now())
                await pulse(dut, 100)
                assert await chip.read(DATA, 192) == [0]
            await delay(start_t + 16 * MS - now())
    print("33 and 17 link pulses in two bursts 16 ms apart bring link up")


@cocotb.test()
async def turnaround(dut):
    rng = random.Random(SEED)
    for broken in (False, True):
        chip = await start(dut, broken=broken)
        await link_by_frame(dut, chip)
        tx, rx = make(rng, 60), make(rng, 100)
        await chip.write(DATA, 700, eth.packet(tx))
        trace = []
        capture = cocotb.start_soon(observe(dut, trace))
        await chip.send(0, 700)
        while not trace[-1][1]:
            await dut.uo_out.value_change
            await ReadOnly()
        await delay(trace[1][0] + (len(tx)+12) * 8 * 6 * 16668 + 9600*1000 - now())
        await signal(dut, rx)
        assert await chip.receive(0) == 731
        capture.cancel()
        wave, = frames(trace)
        if broken:
            try:
                ethernet_frame(wave)
            except Wrong as err:
                assert "check sequence" in str(err)
            else:
                raise AssertionError("broken variant sent the right FCS")
        else:
            assert ethernet_frame(wave) == tx
        assert await chip.read(DATA, 202) == [1]
        await fetch(chip, 224, 0, rx)
    print("9.6 us TX to RX, corrupt polynomial refused")


@cocotb.test()
async def jitter_sweep(dut):
    """Count losses at one clock offset. Verify each delivered byte and FCS."""
    chip = await start(dut, calm=os.getenv("CALM"))
    await link_by_frame(dut, chip)
    ppm = int(os.getenv("PPM", "100"))
    jitter = float(os.getenv("JITTER", "13.5"))
    count = int(os.getenv("COUNT", "1000"))
    rng = random.Random(SEED)
    head, seq = 224, 0
    for i in range(count):
        size = 1514 if i % 100 == 99 else 60 + i % 15
        frame = make(rng, size, (OWN, BROADCAST, GROUP)[i % 3])
        await signal(dut, frame, ppm, jitter, i % 6, (250, 300, 450)[i % 3])
        published = (await chip.read(DATA, 202))[0]
        if published == seq + 1:
            head = await fetch(chip, head, seq, frame)
            seq = published
        else:
            assert published == seq
            # This is scratch after rejection. A second lock inside
            # the damaged frame can already have overwritten it.
            expected = eth.words(body(frame))
            n = min(len(expected), 1024-head)
            got = await chip.read(DATA, head, n)
            if n < len(expected):
                got += await chip.read(DATA, 224, len(expected)-n)
            matched = next((k for k, v in enumerate(expected) if got[k] != v), len(expected))
            print("Dropped", i, size, "matched words", matched, "of", len(expected), flush=True)
        if i % 100 == 99 or i+1 == count:
            print("Jitter", jitter, "ppm", ppm, "verified", seq, "of", i+1, flush=True)
    assert seq == count


@cocotb.test()
async def collision_tail(dut):
    """Sweep a new carrier up to the last ns of FCS. Never report false success."""
    chip = await start(dut)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    for size in (17, 61, 200):
        tx = make(rng, size)
        await chip.write(DATA, 700, eth.packet(tx))
        for remain in (7500, 6000, 5000, 3000, 1500, 1000, 900, 800, 700, 500, 300, 100, 50, 20, 1):
            trace = []
            capture = cocotb.start_soon(observe(dut, trace))
            await chip.write(DATA, 62, [2])
            await chip.send(0, 700)
            while not trace[-1][1]:
                await dut.uo_out.value_change
                await ReadOnly()
            end = trace[1][0] + (max(size, 60)+12) * 8 * 6 * 16668
            await delay(end - remain*1000 - now())
            await signal(dut, make(rng, 60), damage="cut")
            reply = await chip.receive(0)
            capture.cancel()
            seen = list(frames(trace))
            collisions = (await chip.read(DATA, 60))[0]
            print("Late", size, remain, "ns before end", reply, collisions, len(seen), flush=True)
            assert collisions == 1
            if reply == 65534:
                assert remain < 1000
                first, = seen
                assert ethernet_frame(first) == tx.ljust(60, b'\x00')
            else:
                assert reply == 701 + (size+1)//2
                first, retry = seen
                assert ethernet_frame(retry) == tx.ljust(60, b'\x00')
                assert retry[0][0] - first[-1][0] + 300 >= 9600
                for i in range(64):
                    sample = first[-1][0] - 300 - (63.5-i)*50
                    level = next(s for t, s in reversed(first) if t <= sample)
                    assert level == (-1, 1, 1, -1)[i % 4]
