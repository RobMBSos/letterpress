# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""10BASE-T pin checks. CORE_SEED selects data. Time in ps.

JITTER is peak edge displacement in ns. REF_PPM=0 tests a remote clock
relative to ideal 10 Mb/s. REF_PPM=80 uses the simulated 16,668 ps clock.
Set IDLE=0 or 3 for repeatable phases in jitter_sweep. SKEW is the
equal-wire interval in ns centered on each differential transition.
SILENCE_LETTERS=1 tries the two extra letters rejected for poor skew tolerance.

Correction 4. Separate RTL sweep of a 175-byte TX with 1010... on RD.
Widths in ns were 1000, 1200, 1600, 2400, 3200, 4800 and 6400.
Start relative to first TX edge          Silent hits on 7a3bd00 / fixed
    200..6300 ns every 50 ns              276 / 0 of 861
   6400..9900 ns every 100 ns              44 / 0 of 252
Start after foreign TP_IDL               Gaps under 9.6 us
      0..6400 ns every 64 ns              598 / 0 of 707
On a quiet wire, starts 3400..2300 and 1500..1000 ns before TX every
25 ns, widths 1000..1800 ns every 100 ns ending by the first TX edge,
gave 327 / 0 short gaps in 471 trials. The tests below sample these windows.
"""

import os
import random
import zlib

import cocotb
from cocotb.triggers import Timer, ReadOnly
from cocotb.utils import get_sim_time

from chip import DATA
from alphabet import letter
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


async def start(dut, sense=True, broken=False, calm=None, tx_start=1024, silence=False):
    dut.spi.value = 4
    dut.pull.value = 255
    dut.ext_oe.value = dut.ext_o.value = 0
    getattr(dut, "in").value = 0
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    sizes = []
    for i, source in enumerate((eth.transmit(sense), eth.receive(), eth.monitor(), eth.link())):
        sizes.append(await chip.load(i, source))
    page = eth.config(OWN, GROUP, broken=broken, tx_start=tx_start)
    if silence:
        # Experimental letters outside PLAIN, for the crossing comparison only.
        page[80:88] = letter("xxx00x", "xxx00x", 6) + letter("xxx11x", "xxx11x", 6)
        page[122] |= 0x30
    if calm is not None:
        page[64+58] = int(calm) << 8 | (page[64+58] & 255)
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


async def signal(dut, frame, ppm=0, jitter=0, skip=0, tail=300, gap=9600, damage=None,
                 skew=0, idle=0):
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
    if skew:
        edges = [(t + offset, sign) for t, level in wave[1:-1]
                 for offset, sign in ((-skew/2, 0), (skew/2, level))]
        wave = [wave[0], *edges, wave[-1]]
    for t, level in wave[:-1]:
        value = 1 if level > 0 else 2 if level < 0 else idle
        if t < trim:
            getattr(dut, "in").value = value
            continue
        target = start + round((t - trim) * 1000)
        if target > now():
            await delay(target - now())
        getattr(dut, "in").value = value
    await delay(start + (end + tail - trim) * 1000 - now())
    getattr(dut, "in").value = idle
    if gap > tail:
        await delay((gap - tail) * 1000)


def make(rng, length, dest=OWN):
    return dest + rng.randbytes(length - 6)


def body(frame):
    return frame + zlib.crc32(frame).to_bytes(4, "little")


async def link_by_frame(dut, chip):
    await signal(dut, make(random.Random(2), 60))
    state = await chip.read(DATA, 192, 11)
    assert state[0] == 1 and state[10] == 0, state


async def fetch(chip, head, seq, frame, end=1024):
    n = len(frame) + 4
    length = (await chip.read(DATA, 208 + seq % 16))[0]
    assert length == n, (seq, length, n)
    count = (n + 1) // 2
    first = min(count, end - head)
    got = await chip.read(DATA, head, first)
    if first < count:
        got += await chip.read(DATA, 224, count - first)
    raw = b''.join(x.to_bytes(2, "little") for x in got)[:n]
    assert raw == body(frame), (seq, raw[:20], frame[:20])
    head = 224 + (head + count - 224) % (end - 224)
    await chip.write(DATA, 189, eth.credits(head, seq+1, end))
    return head


@cocotb.test()
async def basics(dut):
    chip = await start(dut, tx_start=512)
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
    chip = await start(dut, tx_start=224)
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
        end = (await chip.read(DATA, 201))[0]
        await chip.write(DATA, 189, eth.credits(end, count))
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
        chip = await start(dut, sense, tx_start=700)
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
        await fetch(chip, 224, 0, rx, 700)
        gap = wave[0][0] - end / 1000
        assert gap >= 9600 if sense else gap < 0
        assert len(carrier) == 3, carrier
        rising, falling = (carrier[1][0] - start_t)/1000, (carrier[2][0] - end)/1000
        print("Carrier on/off ns", rising, falling, "defer", sense, "TX minus RX end ns", gap)
        assert 0 <= rising <= 1000 and 0 <= falling <= 1000


@cocotb.test()
async def collision(dut):
    chip = await start(dut, tx_start=700)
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
    chip = await start(dut, tx_start=700)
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
        chip = await start(dut, broken=broken, tx_start=700)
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
        await fetch(chip, 224, 0, rx, 700)
    print("9.6 us TX to RX, corrupt polynomial refused")


@cocotb.test()
async def jitter_sweep(dut):
    """Count losses at one clock offset. Verify each delivered byte and FCS."""
    origin = now()
    chip = await start(dut, calm=os.getenv("CALM"), silence=os.getenv("SILENCE_LETTERS") == "1")
    await link_by_frame(dut, chip)
    idle = int(os.getenv("IDLE", "0"))
    skew = float(os.getenv("SKEW", "0"))
    assert idle in (0, 3)
    getattr(dut, "in").value = idle
    ppm = int(os.getenv("PPM", "100"))
    jitter = float(os.getenv("JITTER", "13.5"))
    count = int(os.getenv("COUNT", "1000"))
    rng = random.Random(SEED)
    head, seq = 224, 0
    for i in range(count):
        size = 1514 if i % 100 == 99 else 60 + i % 15
        frame = make(rng, size, (OWN, BROADCAST, GROUP)[i % 3])
        if "IDLE" in os.environ:
            # A loss changes SPI traffic. Keep the next frame at the
            # same sampling phase on both receivers anyway.
            phase = (i*4021 + 11) % 16668
            await delay((origin - now()) % 66672 + 66672 - phase)
        await signal(dut, frame, ppm, jitter, i % 6, (250, 300, 450)[i % 3],
                     skew=skew, idle=idle)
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
async def ending(dut):
    """Sweep the phase of a short TP_IDL that once produced a phantom last bit."""
    chip = await start(dut)
    await link_by_frame(dut, chip)
    # Packet 261 of jitter_sweep with core-1, including its original edge jitter.
    rng = random.Random(SEED)
    for i in range(262):
        size = 1514 if i % 100 == 99 else 60 + i % 15
        frame = make(rng, size, (OWN, BROADCAST, GROUP)[i % 3])
    head = 224
    for seq, phase in enumerate(range(0, 16668, 250)):
        await delay((phase - now()) % 16668 + 16668)
        await signal(dut, frame, 100, 11, 3, 250)
        assert await chip.read(DATA, 202) == [seq + 1], phase
        head = await fetch(chip, head, seq, frame)
    print("TP_IDL phases", seq + 1, "verified")


async def fragment(dut, ns):
    """A 1010... fragment without SFD or idle pulse."""
    pins = getattr(dut, "in")
    for half in range(ns // 50):
        pins.value = (2, 1, 1, 2)[half % 4]
        await delay(50000)
    pins.value = 0


@cocotb.test()
async def fragment_hits(dut):
    """Short carrier inside a queued command, including both ends of TX."""
    rng = random.Random(SEED)
    tx = make(rng, 175)
    period = 6 * 16668
    end = (len(tx) + 12) * 8 * period
    for width in (1000, 1200, 1600, 2400, 3200, 4800, 6400):
        chip = await start(dut, tx_start=935)
        await link_by_frame(dut, chip)
        await chip.write(DATA, 935, eth.packet(tx))
        # Sweep from the first bit through SFD into the payload. The
        # 2690 ns case used to disappear before either carrier check.
        offsets = [2690, *range(200, 6400, 100), 6400, 6650, 7500, 8200, 9100]
        cases = [(t * 1000, "jam") for t in offsets]
        if width in (1000, 3200):
            cases += [(end + ns * 1000, action) for ns, action in (
                (-900, "jam"), (-850, "late"), (-1, "late"),
                (1, "late"), (390, "late"), (410, "sent"))]
        for offset, action in cases:
            await chip.write(DATA, 62, [2])  # zero backoff slots
            trace = []
            capture = cocotb.start_soon(observe(dut, trace))
            await chip.send(0, 935)
            while not trace[-1][1]:
                await dut.uo_out.value_change
                await ReadOnly()
            first = trace[1][0]
            await delay(first + offset - now())
            await fragment(dut, width)
            await delay(max(0, end - offset) + 45 * US)
            reply = await chip.receive(0)
            capture.cancel()
            seen = list(frames(trace))
            hits = (await chip.read(DATA, 60))[0]
            case = (width, offset, action, reply, hits, len(seen))
            assert hits == (action != "sent"), case
            assert reply == (65534 if action == "late" else 1024), case
            assert len(seen) == 1 + (action == "jam"), case
            assert ethernet_frame(seen[-1]) == tx
            if action == "jam":
                stop = seen[0][-1][0] - 18 * 16.668
                assert 3200 <= stop - (first + offset)/1000 <= 9601, case
                assert seen[1][0][0] - stop >= 9600, case
                for i in range(64):
                    sample = stop - (63.5-i)*50
                    level = next(s for t, s in reversed(seen[0]) if t <= sample)
                    assert level == (-1, 1, 1, -1)[i % 4], case
        print("Fragment ns", width, "passed", len(cases), flush=True)


@cocotb.test()
async def fragment_gap(dut):
    """An old carrier must restart deferral, never cause a spurious jam."""
    chip = await start(dut, tx_start=935)
    await link_by_frame(dut, chip)
    tx = make(random.Random(SEED), 175)
    await chip.write(DATA, 935, eth.packet(tx))
    # Measure idle send latency on the pins. An earlier received frame
    # leaves a pending carrier on the first order, so calibrate on the second.
    lead = 0
    deferred = collided = 0
    for offset in [None, None, *range(-11500, -2000, 250), *range(-2000, 1, 50)]:
        await chip.write(DATA, 62, [2])
        trace = []
        capture = cocotb.start_soon(observe(dut, trace))
        await chip.send(0, 935)
        sent = now()
        if offset is not None:
            await delay(lead + offset * 1000)
            hit = now()
            await fragment(dut, 1000)
        await delay(210 * US)
        assert await chip.receive(0) == 1024
        capture.cancel()
        hits = (await chip.read(DATA, 60))[0]
        seen = list(frames(trace))
        assert ethernet_frame(seen[-1]) == tx
        if offset is None:
            assert hits == 0 and len(seen) == 1
            lead = trace[1][0] - sent
        elif trace[1][0] >= hit + US:
            assert trace[1][0] - hit - US >= 9600000, offset
            assert hits == 0 and len(seen) == 1, offset
            deferred += 1
        else:
            assert hits == 1 and len(seen) == 2, offset
            collided += 1
    assert deferred and collided
    print("Gap fragments deferred", deferred, "jammed and retried", collided)


@cocotb.test()
async def fragment_after_frame(dut):
    """Carrier in the first two thirds of the gap restarts the quiet time."""
    chip = await start(dut, tx_start=935)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    tx = make(rng, 175)
    await chip.write(DATA, 935, eth.packet(tx))
    for width in (1000, 1800, 3200, 6400):
        for gap in (0, 64, 128, 256, 512, 800, 1000, 1600, 2400, 3200, 4800, 6400):
            trace = []
            capture = cocotb.start_soon(observe(dut, trace))
            await chip.send(0, 935)
            await signal(dut, make(rng, 60, b'ABCDEF'), gap=0)
            if gap:
                await delay(gap * 1000)
            await fragment(dut, width)
            quiet = now()
            await delay(190 * US)
            assert await chip.receive(0) == 1024
            capture.cancel()
            wave, = frames(trace)
            assert trace[1][0] - quiet >= 9600000, (gap, width)
            assert await chip.read(DATA, 60) == [0]
            assert ethernet_frame(wave) == tx


@cocotb.test()
async def collision_tail(dut):
    """Sweep a new carrier up to the last ns of FCS. Never report false success."""
    chip = await start(dut, tx_start=700)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    for size in (17, 61, 200):
        tx = make(rng, size)
        await chip.write(DATA, 700, eth.packet(tx))
        for remain in (7500, 6500, 6250, 6000, 5750, 5500, 5250, 5000, 4750, 4500, 3000, 1500, 1000, 900, 800, 700, 500, 300, 100, 50, 20, 1):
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
                stop = first[-1][0] - 300 - end/1000 + remain
                print("Jam delay ns", size, remain, round(stop, 2))
                assert 3200 <= stop <= 8001
                for i in range(64):
                    sample = first[-1][0] - 300 - (63.5-i)*50
                    level = next(s for t, s in reversed(first) if t <= sample)
                    assert level == (-1, 1, 1, -1)[i % 4]


@cocotb.test()
async def foreign_wait(dut):
    """A queued order must survive a maximum foreign frame on the shared wire."""
    chip = await start(dut, tx_start=700)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    tx = make(rng, 200)
    await chip.write(DATA, 700, eth.packet(tx))
    trace = []
    capture = cocotb.start_soon(observe(dut, trace))
    incoming = cocotb.start_soon(signal(dut, make(rng, 1514, b'ABCDEF')))
    await delay(4 * US)
    await chip.send(0, 700)
    await incoming
    got = await chip.read(DATA, 700, len(eth.packet(tx)))
    assert got == eth.packet(tx), (got[:3], eth.packet(tx)[:3])
    assert await chip.receive(0) == 801
    capture.cancel()
    wave, = frames(trace)
    assert ethernet_frame(wave) == tx


@cocotb.test()
async def foreign_lengths(dut):
    """Foreign traffic overlaps TX, one slot of backoff and a second waiting order."""
    chip = await start(dut, tx_start=264)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    tx = make(rng, 60)
    # Forty ring words. The waiting packet immediately follows the ring.
    untouched = [0x5ab3]*40 + eth.packet(tx)
    await chip.write(DATA, 224, untouched)
    first, last = int(os.getenv("FIRST", "60")), int(os.getenv("LAST", "1514"))
    for n in range(first, last+1):
        trace = []
        capture = cocotb.start_soon(observe(dut, trace))
        await chip.write(DATA, 62, [1])
        await chip.send(0, 264)
        await chip.send(0, 264)
        await delay(15*US)
        assert trace[-1][1]
        hit = now()
        await signal(dut, make(rng, n, b'ABCDEF'))
        assert await chip.receive(0) == 295
        assert await chip.receive(0) == 295
        capture.cancel()
        jam, retry, queued = frames(trace)
        assert 3200 <= jam[-1][0] - 300 - hit/1000 < 10000
        assert retry[0][0] - jam[-1][0] + 300 >= 51200 + 9600
        assert retry[0][0] - hit/1000 >= (n+12)*800 + 9600
        assert ethernet_frame(retry) == ethernet_frame(queued) == tx
        if n == first or n == last or n % 50 == 0:
            assert await chip.read(DATA, 224, len(untouched)) == untouched
            assert await chip.read(DATA, 202) == [0]
            assert await chip.read(DATA, 191) == [0]
            print("Foreign lengths", first, "through", n, "OK", flush=True)


@cocotb.test()
async def capacity(dut):
    """Guard word, wrap, partial frame, descriptor limit and a TX-only partition."""
    rng = random.Random(SEED)
    chip = await start(dut, tx_start=290)
    await link_by_frame(dut, chip)
    tx = eth.packet(make(rng, 1200))
    await chip.write(DATA, 290, tx)
    head = 224
    for i in range(5):
        a, b = make(rng, 60), make(rng, 61, GROUP)
        for frame in (a, b, make(rng, 1514), make(rng, 61, b'ABCDEF')):
            await signal(dut, frame)
        assert await chip.read(DATA, 191) == [i+1]
        assert await chip.read(DATA, 202) == [2*i+2]
        head = await fetch(chip, head, 2*i, a, 290)
        head = await fetch(chip, head, 2*i+1, b, 290)
    # The next frame is just one byte too long, including its partial word.
    await signal(dut, make(rng, 127))
    assert await chip.read(DATA, 191) == [6]
    assert await chip.read(DATA, 202) == [10]
    await signal(dut, make(rng, 1514), damage="crc")
    assert await chip.read(DATA, 191) == [6]
    assert await chip.read(DATA, 290, len(tx)) == tx
    assert (await chip.read(DATA, 201))[0] == head

    chip = await start(dut)
    await link_by_frame(dut, chip)
    packets = [make(rng, 60) for _ in range(17)]
    for frame in packets:
        await signal(dut, frame)
    assert await chip.read(DATA, 202) == [16]
    assert await chip.read(DATA, 191) == [1]
    head = 224
    for i, frame in enumerate(packets[:-1]):
        head = await fetch(chip, head, i, frame)
    await signal(dut, packets[-1])
    await fetch(chip, head, 16, packets[-1])

    chip = await start(dut, tx_start=224)
    await link_by_frame(dut, chip)
    tx = eth.packet(make(rng, 1514))
    await chip.write(DATA, 224, tx)
    await signal(dut, make(rng, 1514))
    assert await chip.read(DATA, 224, len(tx)) == tx
    assert await chip.read(DATA, 191) == [1]
    assert await chip.read(DATA, 202) == [0]

    # Exactly one short frame fits. Cross both 16-bit counters and
    # reject a near match on the last address octet without a store.
    chip = await start(dut, tx_start=257)
    await link_by_frame(dut, chip)
    await chip.write(DATA, 202, [65535])
    await chip.write(DATA, 189, [*eth.credits(224, 65535, 257), 65535])
    sentinel = [0x9aca] * 34
    await chip.write(DATA, 224, sentinel)
    await signal(dut, make(rng, 60, OWN[:5] + bytes([OWN[5] ^ 1])))
    assert await chip.read(DATA, 224, len(sentinel)) == sentinel
    a, b = make(rng, 60), make(rng, 60)
    await signal(dut, a)
    await signal(dut, b)
    assert await chip.read(DATA, 191) == [0]
    assert await chip.read(DATA, 202) == [0]
    assert await chip.read(DATA, 256, 2) == sentinel[-2:]
    head = await fetch(chip, 224, 65535, a, 257)
    await signal(dut, b)
    assert await chip.read(DATA, 202) == [1]
    await fetch(chip, head, 0, b, 257)

    # Fill every available word in both directions, including DATA[1023].
    chip = await start(dut, sense=False, tx_start=984)
    await link_by_frame(dut, chip)
    tx, rx = make(rng, 78), make(rng, 1514)
    await chip.write(DATA, 984, eth.packet(tx))
    trace = []
    capture = cocotb.start_soon(observe(dut, trace))
    await chip.send(0, 984)
    await signal(dut, rx)
    assert await chip.receive(0) == 1024
    capture.cancel()
    wave, = frames(trace)
    assert ethernet_frame(wave) == tx
    await signal(dut, make(rng, 1514))
    assert await chip.read(DATA, 191) == [1]
    assert await chip.read(DATA, 202) == [1]
    assert await chip.read(DATA, 984, 40) == eth.packet(tx)
    await fetch(chip, 224, 0, rx, 984)


@cocotb.test()
async def invalid_tx(dut):
    """Malformed headers and addresses cannot put a frame on the cable."""
    chip = await start(dut, tx_start=264)
    await link_by_frame(dut, chip)
    trace = []
    capture = cocotb.start_soon(observe(dut, trace))
    for n in (0, 1, 13, 1515, 1516, 32767, 32768, 65535):
        await chip.write(DATA, 264, [n])
        await chip.send(0, 264)
        assert await chip.receive(0, 20) == 65533, n
    for ptr in (0, 223, 263, 1023, 1024, 1288, 65535):
        if ptr == 1023:
            await chip.write(DATA, 1023, [14])
        await chip.send(0, ptr)
        assert await chip.receive(0, 20) == 65533, ptr
    capture.cancel()
    assert len(trace) == 1 and not trace[0][1]
    # Corrupt the count in backoff to verify that retry validates it too.
    await chip.write(DATA, 264, eth.packet(make(random.Random(6), 100)))
    await chip.write(DATA, 62, [1])
    await chip.send(0, 264)
    await delay(30*US)
    await pulse(dut, 8000)
    await chip.write(DATA, 264, [65535])
    assert await chip.receive(0, 40) == 65533


async def freeze(chip):
    await chip.write(DATA, 187, [0])
    for _ in range(400):
        if await chip.read(DATA, 188) == [0]:
            return
    raise AssertionError("RX never released the old partition")


async def partition(chip, seq, end):
    await chip.write(DATA, 201, [224])
    await chip.write(DATA, 189, eth.credits(224, seq, end))
    await chip.write(DATA, 187, [end])


@cocotb.test()
async def reservation(dut):
    """Move a TX reservation across every part of an incoming packet."""
    chip = await start(dut)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    seq = drops = 0
    tx = eth.packet(make(rng, 94))
    for phase in range(-4, 91):
        incoming = make(rng, 94)
        async def send():
            await delay(8*US)
            await signal(dut, incoming)
        task = cocotb.start_soon(send())
        await delay((8+phase)*US - 3200000)
        await freeze(chip)
        # A previous RX epoch may have just published, drain it first.
        if (await chip.read(DATA, 202))[0] != seq:
            await fetch(chip, 224, seq, incoming)
            seq += 1
        await partition(chip, seq, 256)
        await chip.write(DATA, 256, tx)
        await task
        assert await chip.read(DATA, 256, len(tx)) == tx, phase
        assert await chip.read(DATA, 202) == [seq], phase
        drops = (await chip.read(DATA, 191))[0]
        assert seq+drops == phase+5, (phase, seq, drops)
        await freeze(chip)
        await partition(chip, seq, 1024)
    assert 0 < seq < 95
    print("Reservation phases", seq, "published", drops, "counted drops")


@cocotb.test()
async def foreign_arrival(dut):
    """Start a foreign frame independently in defer, backoff or full-duplex TX."""
    rng = random.Random(SEED)
    for mode in ("defer", "backoff", "full"):
        chip = await start(dut, sense=mode != "full", tx_start=264)
        await link_by_frame(dut, chip)
        tx = make(rng, 1514 if mode == "full" else 201)
        sentinel = [0x9aca]*40 + eth.packet(tx)
        await chip.write(DATA, 224, sentinel)
        for n in (60, 61, 77, 78, 79, 80, 127, 255, 512, 1023, 1513, 1514):
            await chip.write(DATA, 62, [1])
            trace = []
            capture = cocotb.start_soon(observe(dut, trace))
            if mode != "defer":
                await chip.send(0, 264)
                await delay(30*US)
                assert trace[-1][1]
                if mode == "backoff":
                    await pulse(dut, 8000)
                    await delay(10*US)
                    assert not trace[-1][1]
                    assert await chip.read(DATA, 63) == [1]
            start_at = now()
            incoming = cocotb.start_soon(signal(dut, make(rng, n, b'ABCDEF')))
            if mode == "defer":
                await delay(3*US)
                await chip.send(0, 264)
            await incoming
            assert await chip.receive(0) == 264 + len(eth.packet(tx))
            capture.cancel()
            seen = list(frames(trace))
            assert len(seen) == 1 + (mode == "backoff")
            assert ethernet_frame(seen[-1]) == tx
            if mode != "full":
                assert seen[-1][0][0] >= start_at/1000 + (n+12)*800 + 9600
        assert await chip.read(DATA, 224, len(sentinel)) == sentinel
        assert await chip.read(DATA, 191) == [0]
        assert await chip.read(DATA, 202) == [0]
        print("Foreign arrivals passed", mode, flush=True)


async def disturbance(dut, frame, rng, kind, k):
    """Drive the two wires directly. Leave exactly one normal gap for recovery."""
    pins = getattr(dut, "in")
    clock = 16668
    if kind in (0, 1, 2):
        # Cut at every half bit from preamble through FCS. Also suppress
        # individual bits, especially just after a completed 32-bit read.
        stop = ((2*k + kind) % 1151 + 1) * 50000 if kind != 2 else 30*US
        boundary = (80, 81, 112, 113, 144, 145)
        bit = boundary[k//64] if k < 64*len(boundary) else k % 160
        omit = (64 + bit) * 100000 if kind == 2 else -US
        begin = now()
        for ns, level in ethernet_wave(frame):
            t = round(ns * 1000)
            if t >= stop:
                break
            if omit <= t < omit + 100000:
                continue
            if t:
                await delay(begin + t - now())
            pins.value = 1 if level > 0 else 2
        await delay(begin + stop - now())
    elif kind in (3, 4):
        # Every combination of common mode and differential levels.
        # In the second group one leg is stuck high or low throughout.
        stuck = 1 << (k & 1) if kind == 4 else 0
        for j in range(20):
            level = rng.randrange(4) & ~stuck
            pins.value = level | (stuck if k & 2 else 0)
            ticks = (1, 2, 3, 6, 240)[j] if j < 5 else rng.randint(1, 240)
            await delay(ticks * clock)
    elif kind == 5:
        # Sustained carrier or endless preamble (no SFD). Run for
        # several sync timeouts before removing the signal.
        if k & 1:
            pins.value = 1 if k & 2 else 2
            await delay(rng.randint(20, 70) * US)
        else:
            for j in range(rng.randint(220, 520)):
                pins.value = 1 + (j & 1)
                await delay(100000)
    else:
        await signal(dut, frame, -100 if kind == 6 else 100, 13.5, k % 6,
                     (250, 300, 450)[k % 3])
        return
    pins.value = 0
    await delay(9600000)


@cocotb.test()
async def noise_recovery(dut):
    """Every disturbance is followed immediately by a clean, distinct frame."""
    chip = await start(dut)
    await link_by_frame(dut, chip)
    first = int(os.getenv("NOISE_FIRST", "0"))
    count = int(os.getenv("NOISE_COUNT", "6144"))
    seq, head = 0, 224
    heard = [0, 0]
    premature = []
    for i in range(first, first + count):
        k, kind = divmod(i, 8)
        rng = random.Random(f"{SEED}/noise/{i}")
        packet = make(rng, 60)
        good = make(rng, 60 + (k & 1), (OWN, GROUP, BROADCAST)[k % 3])
        # Sixteen offsets within a clock and all four thread slots.
        phase = (k % 64) * 66672 // 64
        await delay((phase - now()) % 66672 + 66672)
        await disturbance(dut, packet, rng, kind, k)
        await signal(dut, good)
        state = await chip.read(DATA, 188, 15)
        assert state[0] == state[3] == 0 and state[4] == 1, (i, state)
        assert not int(dut.uo_out.value) & 16, i
        if state[14] == seq + 2:
            head = await fetch(chip, head, seq, packet)
            seq += 1
            if kind >= 6:
                heard[kind-6] += 1
            else:
                premature.append(i)
        assert state[14] == seq + 1, (i, seq, state)
        head = await fetch(chip, head, seq, good)
        seq += 1
        if (i+1) % 128 == 0 or i+1 == first+count:
            print("Noise", first, "through", i, "recovered, jitter frames", heard, flush=True)
    # Finish checking the bytes and the following frames before reporting any cut.
    assert not premature, ("incomplete frames delivered", premature)


@cocotb.test()
async def cut_last_bit(dut):
    """Silence instead of the second half of the last FCS bit, either polarity."""
    chip = await start(dut, silence=os.getenv("SILENCE_LETTERS") == "1")
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    head, seq = 224, 0
    accepted = []
    for i in range(256):
        while True:
            packet = make(rng, 60 + (i >> 4 & 1))
            if zlib.crc32(packet) >> 31 == (i & 1):
                break
        pins = getattr(dut, "in")
        phase = (i//4) * 66672 // 64
        await delay((phase - now()) % 66672 + 66672)
        start_at = now()
        stop = (len(packet)+12)*800 - 50
        for ns, level in ethernet_wave(packet):
            if ns >= stop:
                break
            if ns:
                await delay(start_at + round(ns*1000) - now())
            pins.value = 1 if level > 0 else 2
        await delay(start_at + stop*1000 - now())
        pins.value = 3 if i & 2 else 0
        await delay(9600000)
        good = make(rng, 60)
        await signal(dut, good)
        published, = await chip.read(DATA, 202)
        if published == seq + 2:
            head = await fetch(chip, head, seq, packet)
            seq += 1
            accepted.append(i)
        assert published == seq + 1, i
        head = await fetch(chip, head, seq, good)
        seq += 1
    print("Final half bit cuts delivered", len(accepted), "of 256, all bytes checked")
    assert not accepted, ("incomplete frames delivered", accepted)


@cocotb.test()
async def sustained(dut):
    """A permanent carrier must not trap a TX order or keep a dead link up."""
    chip = await start(dut, tx_start=700)
    await link_by_frame(dut, chip)
    rng = random.Random(SEED)
    packet = make(rng, 60)
    second = make(rng, 61)
    await chip.write(DATA, 700, eth.packet(packet))
    await chip.write(DATA, 800, eth.packet(second))
    trace = []
    capture = cocotb.start_soon(observe(dut, trace))
    pins = getattr(dut, "in")
    pins.value = 2
    await delay(5 * US)
    await chip.send(0, 700)
    await chip.send(0, 800)
    await delay(34 * MS)
    assert await chip.receive(0, 1) == 65532
    assert await chip.read(DATA, 192) == [1]
    assert all(len(wave) == 2 for wave in frames(trace))
    pins.value = 0
    assert await chip.receive(0) == 832
    capture.cancel()
    sent, = [wave for wave in frames(trace) if len(wave) > 2]
    assert ethernet_frame(sent) == second
    pins.value = 2
    await delay(35 * MS)
    assert await chip.read(DATA, 192) == [0]
    assert int(dut.uo_out.value) & 16
    pins.value = 0
    await delay(9600000)
    await link_by_frame(dut, chip)
    await signal(dut, packet)
    await fetch(chip, 224, 0, packet, 700)
    await chip.send(0, 700)
    assert await chip.receive(0) == 731
    print("Sustained carrier refused TX by 34 ms, down at 69 ms, RX and TX recovered")
