# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Crossed pin tests. Run tools/drawn_astra.sh with TAPES=yes for sigrok.

The simulator saves timed edges and every expected annotation. The same
file runs separately inside the sigrok image to check those annotations.
"""
import json
import os
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def replay_read(root):
    """The first draw-1 controller read, saved in ps with its drive bit.
    In letterpress-sigrok run python3 test/drawn_round/bench_astra.py
    --sda-read build/replay to compare the two sample rates.
    """
    from check_models_astra import Checks, sda
    edges = [
        (0, 6), (8857024, 12), (12073948, 13), (15274204, 12), (24874972, 13),
        (28075228, 12), (34475740, 6), (37675996, 7), (40876252, 6), (47276764, 12),
        (50477020, 13), (53677276, 12), (60077788, 6), (63278044, 7), (66478300, 6),
        (76079068, 7), (79295992, 6), (85696504, 12), (88896760, 13), (92097016, 12),
        (101697784, 13), (104898040, 12), (111298552, 6), (124332928, 2), (134217052, 3),
        (137417308, 2), (147018076, 3), (150218332, 2), (152718332, 0), (159819100, 1),
        (163019356, 0), (172620124, 1), (175820380, 0), (178320380, 2), (185421148, 3),
        (188621404, 2), (198222172, 3), (201439096, 2), (203939096, 0), (211039864, 1),
        (214240120, 0), (223840888, 1), (227041144, 0), (240142192, 6), (318200000, 6),
    ]
    root.mkdir(exist_ok=True, parents=True)
    memory = bytearray(128)
    memory[0x34] = 0x19
    assert sda.read(edges, memory) == [("read", 0x34, 0x19)]
    checks = Checks(root, False)
    fields = ["addr: 34", "CB: 00", "read: 34", "read"]
    for rate in (800_000, 60_000_000):
        checks.decode(edges, rate, "sda2506:clk=0:d=1:ce=2", "cmd:data", fields + ["19"],
                      fields + ["33"] if rate == 60_000_000 else None)
    print(f"EEPROM read 19, sigrok {checks.decoded} matches, {checks.faults} known faults")


def decode(root):
    from check_models_astra import Checks
    checks = Checks(root, False)
    errors = 0
    path = root / "pins.jsonl"
    if not path.is_file():
        print("NO recorded decoder input")
        return 1
    for line in path.read_text().splitlines():
        name, *args = json.loads(line)
        before = checks.faults
        try:
            checks.decode(*args)
        except AssertionError as error:
            print(f"NO sigrok {name}: {str(error)[:350]}")
            errors += 1
        else:
            if checks.faults != before:
                print(f"NO sigrok {name}, known decoder fault")
            else:
                print(f"YES sigrok {name}, {len(args[4])} annotations")
    print(f"sigrok {checks.decoded} matches, {checks.faults} known faults, {errors} errors")
    return int(errors > 0 or checks.decoded == 0)


if __name__ == "__main__":
    if sys.argv[1] == "--sda-read":
        sys.exit(replay_read(Path(sys.argv[2])))
    sys.exit(decode(Path(sys.argv[1])))

import cocotb
from cocotb.triggers import First, ReadOnly, ReadWrite, RisingEdge, Timer
from cocotb.utils import get_sim_time

from chip import DATA, GATES
from test import CLOCKS, power_up
from standards import Wrong, need
from check_models_astra import flip
import stepper_motor_model as motor

sys.path.insert(0, str(HERE.parents[1] / "tools" / "drawn"))
import stepper_motor as step
import flexray_model as fr
import flexray as flex
import sda2506_model as sda
import sda2506 as memory_program
import aud_model as aud
import aud as aud_program
import em4100_model as em
import em4100 as tag_program

CLK = 16_668
US = 1_000_000
WRONG = os.getenv("WRONG") == "yes"
SHORT = GATES or WRONG
ROOT = Path(os.environ["DRAW_ROOT"])


def now():
    return int(get_sim_time("ps"))


async def delay(ps):
    await Timer(ps, "ps")


async def start(dut, pull=255, inputs=0):
    dut.spi.value = 4
    dut.pull.value = pull
    dut.ext_oe.value = 0
    dut.ext_o.value = 0
    getattr(dut, "in").value = inputs
    chip, _ = await power_up(dut)
    return chip


async def load(chip, parts):
    mask = 0
    for thread, source, names, data in parts:
        for address, words in data.items():
            await chip.write(DATA, address, words)
        await chip.load(thread, source, names)
        mask |= 1 << thread
    return mask


async def observe(trace, sample, *signals):
    while True:
        await ReadOnly()
        value = sample()
        if not trace or value != trace[-1][1]:
            trace.append((now(), value))
        await First(*(s.value_change for s in signals))


def relative(trace):
    return [(t - trace[0][0], v) for t, v in trace]


def tape(name, edges, rate, decoder, show, expected, known=None):
    if os.getenv("TAPES") == "yes" and not WRONG:
        with (ROOT / "pins.jsonl").open("a") as out:
            print(json.dumps([name, relative(edges), rate, decoder, show, expected, known]), file=out)


def reject(reason, reader, *args, **kwargs):
    try:
        reader(*args, **kwargs)
    except Wrong as error:
        need(reason in str(error), f"expected {reason}, got {error}")
        return
    raise Wrong(f"accepted damage: {reason}")


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.failed = self.passed = 0

    def seeds(self):
        for i in range(int(os.getenv("SEEDS", "1"))):
            self.seed = os.getenv("SEED", "draw") + "-" + str(i + 1)
            yield random.Random(self.seed)

    async def case(self, name, test, *args, fault=None):
        label = f"{self.seed} {name}"
        try:
            await test(self.dut, label, *args)
        except Wrong as error:
            if WRONG and fault and fault in str(error):
                self.dut._log.info(f"YES {label} rejected: {error}")
            else:
                self.dut._log.error(f"NO {label}: {error}")
                self.failed += 1
                return
        except AssertionError as error:
            if WRONG or not str(error).endswith("sent nothing"):
                raise
            self.dut._log.error(f"NO {label}: {error}")
            self.failed += 1
            return
        else:
            if WRONG:
                self.dut._log.error(f"NO {label} accepted wrong program")
                self.failed += 1
                return
            self.dut._log.info(f"YES {label}")
        self.passed += 1

    def finish(self):
        self.dut._log.info(f"RESULT {self.passed} yes, {self.failed} no")
        assert self.passed and not self.failed


async def moves(dut, label, plan):
    chip = await start(dut, pull=0)
    mask = await load(chip, step.parts(wrong=WRONG))
    words, wanted = [], []
    time = position = 0
    for count, interval, change in plan:
        words.extend(step.move(count, interval, change))
        for _ in range(abs(count) or 1):
            time += interval * 16 * CLK
            if count:
                position += 1 if count > 0 else -1
                wanted.append((time, position))
            if 15 <= interval + change <= 32767:
                interval += change
    await chip.write(DATA, 256, words)
    await chip.run(mask)
    await delay(20 * US)
    trace = []
    task = cocotb.start_soon(observe(trace, lambda: int(dut.bus.value) & 3, dut.bus))
    await chip.send(0, step.start(256, len(plan)))
    launch = now()
    await delay(time + 10 * US)
    task.cancel()
    await delay(1)
    trace.append((now(), trace[-1][1]))
    got = motor.read(trace)
    need(motor.device(trace) == position, f"final position {got[-1]} expected {position}")
    need(len(got) == len(wanted), f"{len(got)} steps expected {len(wanted)}")
    offset = got[0][0] - wanted[0][0]
    need(abs(offset - launch) <= 2 * US, f"launch delay {offset - launch} ps")
    for (rise, count), (t, target) in zip(got, wanted):
        need(abs(rise - offset - t) <= CLK and count == target,
             f"step {(rise-offset, count)} expected {(t, target)}")
    rate = 60_000_000
    ticks = [round((t - trace[0][0]) * rate / 1e12) for t, _ in got]
    lines = []
    for a, b, (_, n) in zip(ticks, ticks[1:], got):
        lines.extend([f"{round(rate / (b - a))} steps/s", f"{n} steps"])
    tape(label, trace, rate, "stepper_motor:step=0:dir=1", "position:speed", lines)
    assert await chip.receive(0, 5) == 0
    assert await chip.receive(0, 5) == position & 65535
    assert await chip.read(DATA, 59) == [position & 65535]
    t = got[0][0]
    reject("STEP 1", motor.read, flip(trace, t + US, t + US + 100_000))
    reject("DIR setup", motor.read, flip(trace, t - 200_000, t - 100_000, 2))
    reject("DIR hold", motor.read, flip(trace, t + 300_000, t + 400_000, 2))
    dut._log.info(f"STEP {len(got)} rises, target {position}, 3 damages refused")


@cocotb.test()
async def stepper_motor(dut):
    bench = Bench(dut)
    for rng in bench.seeds():
        plan = [(2, 15, 0), (-1, 15, 0), (1, 15, 0)]
        if not SHORT:
            plan += [(0, 123, 0), (-9, 47, -3), (12, 15, 4)]
            plan += [(rng.choice((-1, 1)) * rng.randint(1, 12), rng.randint(15, 200),
                      rng.randint(-3, 5)) for _ in range(25)]
        await bench.case("1,2 reversals", moves, plan, fault="DIR setup")
        if not SHORT:
            await bench.case("1,2 long interval", moves, [(1, 15, 0), (-1, 32767, 0), (2, 15, 0)])
    bench.finish()


def reader(label, trace, start, hz, div, tag):
    # The reader counts field edges, not chip clocks. Check propagation
    # at each raw transition before assigning it to its triggering edge.
    after = [(t, v) for t, v in trace if t >= start]
    need(len(after) >= 3, "missing field transitions")
    counted = []
    lag = []
    for t, bit in after:
        k = round((t - start) * hz / 1e12)
        lag.append(t - start - round(k * 1e12 / hz))
        counted.append((k, bit))
    need(50_000 <= min(lag) <= max(lag) <= 90_000, f"field lag {min(lag)}..{max(lag)} ps")
    # The first rising transition is the centre of the priming stop.
    need(any(b for k, b in counted), "no rising edge after stop")
    stop = next(k for k, b in counted if b)
    origin = stop + div // 2
    if GATES and not WRONG:
        # A partial gate capture covers the header and first row.
        # Compare every switch transition against the model prefix.
        end = origin + 14 * div
        expected = em.wave(tag, 1, hz, div)
        prefix = [(round(t * hz / 1e12), v) for t, v in expected if 0 < t < round(14 * div * 1e12 / hz)]
        observed = [(k - origin, b) for k, b in counted if origin <= k < end]
        need(prefix == observed, f"header/row {observed} expected {prefix}")
        tape(label + " prefix", trace, 3_000_000,
             f"em4100:data=0:polarity=active-high:coilfreq={hz}:datarate={div}",
             "tag:rowparity-err:colparity-err", [])
        return min(lag), max(lag)
    end = origin + div * 128
    need(counted[-1][0] >= end + div // 2, "short capture")
    edges = [(0, 1)] + [(round((k - origin) * 1e12 / hz), b)
                        for k, b in counted if origin < k < end]
    need(not any(k in (origin, end) for k, b in counted), "edge at frame boundary")
    edges.append((round(128 * div * 1e12 / hz), edges[-1][1]))
    need(em.read(edges, hz, div) == [tag, tag], "different tag on wire")
    need(em.device(edges, field=hz, divider=div) == tag, "reader got a different identifier")
    # Save the pins, including the stop and following header for lock.
    left = start + round((stop - div // 4) * 1e12 / hz)
    right = start + round((end + div) * 1e12 / hz)
    clip = [(left, next(v for t, v in reversed(trace) if t <= left))]
    clip.extend((t, v) for t, v in trace if left < t < right)
    clip.append((right, clip[-1][1]))
    tape(label, clip, 3_000_000, f"em4100:data=0:polarity=active-high:coilfreq={hz}:datarate={div}",
         "tag:rowparity-err:colparity-err", [f"Tag: {tag:010X}"] * 2)
    for i, why in [(4, "header"), (13, "row parity"), (62, "column parity")]:
        a, b = [round(j * div * 1e12 / hz) for j in (i, i + 1)]
        reject(why, em.read, flip(edges, a, b), hz, div)
    return min(lag), max(lag)


async def check_tag(dut, label, trace, start, hz, div, tag):
    lo, hi = reader(label, trace, start, hz, div, tag)
    extent = "header and row" if GATES else "twice, 3 damages refused"
    dut._log.info(f"EM {tag:010X} {extent}, lag {lo}..{hi} ps")


async def tags(bench, rng, div, fields):
    # Independent tags on separate threads, each driven by its own
    # field. They share only the host port and the time of observation.
    dut = bench.dut
    chip = await start(dut)
    ids = [rng.getrandbits(40) for hz in fields]
    mask = 0
    for i, tag in enumerate(ids):
        mask |= await load(chip, tag_program.parts(thread=i, field=8 + i, out=i, cycles=div, wrong=WRONG))
        await chip.write(DATA, 256 + 3 * i, tag_program.identifier(tag >> 32, tag & 0xffffffff))
    await chip.run(mask)
    await delay(25 * US)
    trace = []
    task = cocotb.start_soon(observe(trace, lambda: int(dut.bus.value) & mask, dut.bus))
    for i in range(len(ids)):
        await chip.send(i, 256 + 3 * i)
    await delay(10 * US)
    phases = [rng.randrange(1, CLK) for hz in fields]
    events = {}
    for i, hz in enumerate(fields):
        high = 50_000 if hz == 150_000 else round(5e11 / hz)
        for k in range((16 if GATES and not WRONG else 131) * div):
            rise = phases[i] + round(k * 1e12 / hz)
            for t in (rise, rise + high):
                events[t] = events.get(t, 0) | 1 << i
    anchor = now()
    lines = getattr(dut, "in")
    pins = 0
    for t, change in sorted(events.items()):
        await delay(anchor + t - now())
        pins ^= change
        lines.value = pins
    await delay(US)
    task.cancel()
    await delay(1)
    for i, hz in enumerate(fields):
        wire = []
        for t, v in trace:
            level = v >> i & 1
            if not wire or wire[-1][1] != level:
                wire.append((t, level))
        await bench.case(f"1,2 {hz}/{div}", check_tag, wire, anchor + phases[i], hz, div, ids[i],
                         fault="row parity")


@cocotb.test()
async def em4100(dut):
    bench = Bench(dut)
    for rng in bench.seeds():
        for div in ([32] if SHORT else [32, 64]):
            await tags(bench, rng, div, [150_000] if SHORT else [100_000, 125_000, 150_000])
    bench.finish()


async def exact_clock(pin):
    # Three cycles in 50 ns. Rounding each half to 8334 ps would make
    # a six-cycle AUDCK 100008 ps, outside the standard.
    while True:
        for period in (16_667, 16_666, 16_667):
            await delay(8333)
            pin.value = 0
            await delay(period - 8333)
            pin.value = 1


async def branches(dut, label, rng, mhz):
    base = rng.randrange(1 << 28, 1 << 32)
    plan = [(base, 0, 0), (base ^ 0xf0000123, 0, 3), (base ^ 5, 0, 0),
            (base ^ 0xd4, 1, 0), (base ^ 0xa123, 0, 0)]
    if not SHORT:
        for i in range(40):
            width = rng.choice((1, 2, 4, 8))
            last = plan[-1][0]
            address = last ^ rng.randrange(1 << (4 * (width - 1)), 1 << (4 * width))
            plan.append((address, rng.choice((0, 0, 1, 3)), 0))
    wanted, words, symbols = [], [], []
    previous = 0
    for address, pause, cut in plan:
        words.extend(aud_program.branch(address, pause, cut))
        n = aud.width(previous, address)
        symbols.append(2 | (8 + aud.LENGTHS.index(n)) << 2)
        symbols.extend((address >> (4 * i) & 15) << 2 for i in range(cut or n))
        if not cut:
            previous = address
            wanted.append(address)
            symbols.extend([aud.IDLE] * pause)
    chip = await start(dut)
    mask = await load(chip, aud_program.parts(mhz=mhz, wrong=WRONG))
    await chip.write(DATA, 576, words)
    await RisingEdge(dut.clk)
    CLOCKS.pop().stop()
    clock = cocotb.start_soon(exact_clock(dut.clk))
    await chip.run(mask)
    await delay(45 * US)
    trace = []
    task = cocotb.start_soon(observe(trace, lambda: int(dut.bus.value) & 63, dut.bus))
    try:
        await chip.send(3, aud_program.start(576, len(plan)))
        assert await chip.receive(3, 500) == 0
        await delay(6 * US)
    finally:
        task.cancel()
        clock.cancel()
        await delay(1)
    rises = [i for i in range(1, len(trace)) if trace[i][1] & 1 and not trace[i - 1][1] & 1]
    need(len(rises) > 4, "missing AUD clock")
    begin = rises[0] - 1
    end = rises[-1]
    edges = trace[begin:end] + [(trace[end][0], trace[end - 1][1])]
    got = aud.device(edges)
    need(got == wanted, f"addresses {got[:6]} expected {wanted[:6]}")
    raw = [trace[i - 1][1] for i in rises[:-1]]
    first = next(i for i, v in enumerate(raw) if v != aud.IDLE)
    need(raw[first:first + len(symbols)] == symbols and all(v == aud.IDLE for v in raw[first + len(symbols):]),
         "wrong command, data or pause")
    tape(label, edges, 200_000_000, "aud:audck=0:naudsync=1:audata3=5:audata2=4:audata1=3:audata0=2",
         "dest", [f"0x{x:08X}" for x in wanted])
    t = trace[rises[0]][0]
    reject("duty", aud.read, flip(edges, t + 2000, trace[rises[0] + 1][0]))
    reject("glitch", aud.read, flip(edges, t + 2000, t + 4000, 2))
    reject("delay", aud.read, flip(edges, t + 41_000, t + 42_000, 4))
    dut._log.info(f"AUD {len(got)} destinations, {len(symbols)} symbols, 3 damages refused")


@cocotb.test()
async def aud_trace(dut):
    bench = Bench(dut)
    for rng in bench.seeds():
        for mhz in ([15] if SHORT else [10, 15]):
            await bench.case(f"1,2 {mhz} MHz", branches, rng, mhz, fault="wrong address compression")
    bench.finish()


async def memory_bus(dut, model, trace):
    while True:
        await ReadWrite()
        oe = int(dut.uio_oe.value)
        pins = int(dut.uio_out.value)
        drive = (pins >> 1) & 1 if oe & 2 else None
        need(oe & 5 == 5 and drive != 1, "expected clock, CE and open drain D")
        output = model.step(now(), pins & 1, pins >> 2 & 1, drive)
        dut.ext_oe.value = 2 if output == 0 else 0
        await ReadOnly()
        level = int(dut.bus.value) & 7 | (oe & 2) << 2
        if not trace or trace[-1][1] != level:
            trace.append((now(), level))
        events = [dut.uio_out.value_change, dut.uio_oe.value_change]
        if model.due is not None:
            events.append(Timer(model.due - now(), "ps"))
        await First(*events)


def shifts(trace):
    counts = []
    n = 0
    for (_, a), (_, b) in zip(trace, trace[1:]):
        if a & 4 and not b & 4:
            counts.append(n)
            n = 0
        if b & 5 == 5 and not a & 1:
            n += 1
    return counts


async def eeprom(dut, label, rng, op):
    initial = rng.randbytes(128)
    addr, other = rng.sample(range(128), 2)
    byte = rng.randrange(256)
    chip = await start(dut)
    mask = await load(chip, memory_program.parts(wrong=WRONG))
    await chip.run(mask)
    await delay(21 * US + rng.randrange(CLK))
    model = sda.device(initial)
    trace, wanted, lines = [], [], []
    task = cocotb.start_soon(memory_bus(dut, model, trace))
    shadow = bytearray(initial)
    first_read = None
    plan = [(0, addr)]
    if not GATES or WRONG:
        if op == 3:
            plan += [(3, addr), (0, addr), (4, addr)]
        else:
            plan += [(op, addr)]
        plan += [(0, addr), (0, other)]
    try:
        for code, a in plan:
            await chip.send(0, memory_program.request(code, a))
            if code:
                await chip.send(0, byte)
            # Let the active model report electrical faults before a
            # missing mailbox reply can conceal them.
            budget = {0: 300, 1: 32_000, 2: 32_000}.get(code, 16_000)
            await First(task.complete, Timer(budget * US, "ps"))
            if task.done():
                await task
            reply = await chip.receive(0, 10)
            need(reply == (256 if code else shadow[a]), f"answer {reply} for {code} at {a}")
            address = f"{a:02X}"
            if not code:
                wanted.append(("read", a, shadow[a]))
                lines.extend(["addr: " + address, "CB: 00", "read: " + address, "read", f"{shadow[a]:02X}"])
                if first_read is None:
                    first_read = trace[:] + [(now(), trace[-1][1])]
            else:
                if code != 4:
                    wanted.append(("erase", a, None))
                    shadow[a] = 255
                    lines.extend(["addr: " + address, "CB: 01", "Erase: " + address])
                if code != 3:
                    wanted.append(("write", a, byte))
                    shadow[a] &= byte
                    # sigrok labels the address on both selections,
                    # even when the EEPROM retained the register.
                    lines.extend(["addr: " + address, "CB: 01", f"data: {byte:02X}",
                                  f"Write to {address}: {byte:02X}"])
    finally:
        task.cancel()
        await delay(1)
    trace.append((now(), trace[-1][1]))
    need(model.transactions == wanted and model.memory == shadow, f"device observed {model.transactions}")
    need(sda.read(trace, initial) == wanted, "wire and request disagree")
    counts = [8] if GATES and not WRONG else {
        1: [8, 16, 0, 8, 8], 2: [8, 16, 16, 8, 8], 3: [8, 16, 8, 16, 8, 8]}[op]
    need(shifts(trace) == counts, f"shifted {shifts(trace)} bits before selections, expected {counts}")
    tape(label, trace, 800_000, "sda2506:clk=0:d=1:ce=2", "cmd:data", lines)
    # Same pin edges. At 60 MHz sigrok takes the previous bit,
    # beginning with the externally pulled-up line.
    early = (initial[addr] * 2 + 1) & 255
    tape(label + " early read", first_read, 60_000_000, "sda2506:clk=0:d=1:ce=2", "cmd:data",
         lines[:5], lines[:4] + [f"{early:02X}"])
    first = next(t for t, v in trace if v & 1)
    fall = next(t for t, v in trace if t > first and not v & 1)
    reject("clock high", sda.read, flip(trace, first + US, fall), initial)
    ce = next(t for t, v in trace if not v & 4)
    reject("clock to CE", sda.read, flip(trace, ce + US, ce + 2 * US), initial)
    reject("cut", sda.read, [(t, v) for t, v in trace if t <= ce], initial)
    dut._log.info(f"EEPROM {wanted}, 3 damages refused")


@cocotb.test()
async def sda2506(dut):
    bench = Bench(dut)
    for rng in bench.seeds():
        for op in ([3] if SHORT else [3, 1, 2]):
            await bench.case(f"1,2 operation {op}", eeprom, rng, op, fault="program duration")
    bench.finish()


def annotations(frame, channel, dts):
    raw = fr.frame_bytes(frame, channel)
    header = int.from_bytes(raw[:5], "big") >> 6 & 2047
    crc = int.from_bytes(raw[-3:], "big")
    lines = ["Transmission start sequence", "FSS", "Reserved bit: 0",
             f"Payload preamble indicator: {int(frame.preamble)}",
             "Null frame indicator: " + ("null frame" if frame.null else "data frame"),
             f"Sync frame indicator: {int(frame.sync)}", f"Startup frame indicator: {int(frame.startup)}",
             f"Frame ID: {frame.identifier}", f"Payload length: {len(frame.payload) // 2}",
             f"Header CRC: 0x{header:X} (OK)", f"Cycle: {frame.cycle}"]
    lines += [f"Data byte {i}: 0x{x:02x}" for i, x in enumerate(frame.payload)]
    lines += [f"Frame CRC: 0x{crc:X} (OK)", "Frame end sequence"]
    if dts:
        lines.append("Dynamic trailing sequence")
    return lines + ["Channel idle delimiter"]


def frame_tape(label, edges, frame, rate, channel, dts):
    tape(label, edges, 100_000_000, f"flexray:channel=0:channel_type={channel}:bitrate={rate}",
         "reserved-bit:ppi:null-frame:sync-frame:startup-frame:id:length:cycle:"
         "header-crc:frame-crc:data-byte:cid:dts:tss:fss:cid-delimiter", annotations(frame, channel, dts))


def frame_words(frame, dts=0):
    return flex.frame(frame.identifier, frame.payload, frame.cycle, frame.preamble, frame.null,
                      frame.sync, frame.startup, dts // 3)


async def fr_send(dut, label, chip, rate, channel, frame, dts):
    n = "AB".index(channel)
    await chip.write(DATA, 780, frame_words(frame, dts))
    trace = []
    task = cocotb.start_soon(observe(trace, lambda: int(dut.uo_out.value) >> (2 + 2 * n) & 3,
                                    dut.uo_out))
    try:
        await chip.send(n, 780)
        answer = await chip.receive(n, 400)
        await delay(6 * US)
    finally:
        task.cancel()
        await delay(1)
    need(answer == 0x4000, f"send status {answer:04x}")
    need(trace[0][1] == trace[-1][1] == 3, f"TxD/TxEN idle {trace[:3]} {trace[-3:]}")
    data = [(t, v & 1) for i, (t, v) in enumerate(trace) if not i or (v ^ trace[i - 1][1]) & 1]
    data.append((now(), 1))
    fr.device(data, frame, rate=rate, channel=channel, dts=dts)
    period = round(1e12 / rate)
    en = [(t, v >> 1) for i, (t, v) in enumerate(trace) if i and (v ^ trace[i - 1][1]) & 2]
    need(len(en) == 2 and en[0][0] <= data[1][0] and en[1][0] >= data[-2][0] + period,
         f"TxEN {en}, data {data[1]}..{data[-2]}")
    frame_tape(label, data, frame, rate, channel, dts)
    # Pin damage at a byte delimiter, the reserved bit and the CRC.
    for bit, reason in [(1, "BSS"), (2, "reserved"), ((len(frame.payload) + 5) * 10 + 2, "frame CRC")]:
        # Follow the transmitted clock when choosing the damaged cell.
        cell = CLK * (60_000_000 // rate)
        t = data[2][0] + (bit + 1) * cell
        reject(reason, fr.read, flip(data, t, t + cell), channel, rate, dts)


async def play(dut, waves, phase):
    lines = getattr(dut, "in")
    events = {}
    for n, wave in enumerate(waves):
        for t, bit in wave:
            events.setdefault(t, []).append((n, bit))
    pins = 3
    await delay(phase)
    start = now()
    for t, changes in sorted(events.items()):
        for n, bit in changes:
            pins = (pins & ~(1 << n)) | (bit << n)
        if start + t > now():
            await delay(start + t - now())
        lines.value = pins
        await ReadOnly()
        need(int(lines.value) == pins, "RxD mismatch")
    await delay(1)
    return start


async def fr_receive(dut, label, chip, rate, rng, frames, ppm, dts=0):
    waves = []
    for n, (frame, ch) in enumerate(zip(frames, "AB")):
        wave = fr.wave(frame, ch, rate, ppm if n == 0 else -ppm, fr.TSS[rate][n], dts)
        fr.device(wave, frame, channel=ch, rate=rate, dts=dts)
        waves.append(wave)
    await play(dut, waves, rng.randint(1, CLK))
    replies = [await chip.receive(n, 10) for n in range(2)]
    for n, (frame, ch) in enumerate(zip(frames, "AB")):
        frame_tape(label + " " + ch, waves[n], frame, rate, ch, dts)
        reply = replies[n]
        need(reply & 0xfc00 == 0x1000, f"RX {ch} status {reply:04x} at {ppm} ppm")
        words = frame_words(frame)
        got = await chip.read(DATA, (reply & 1023) + 1, len(words))
        need(got == words, f"RX {ch} words {got[:6]} expected {words[:6]}")


async def fr_errors(dut, label, chip, rate, rng):
    frame = fr.Frame(57, 8, rng.randbytes(4))
    tss = fr.TSS[rate][0]
    wire = fr.wave(frame, rate=rate)
    period = 10**12 // rate
    for index, code, reason in [(1, 0x2001, "BSS"), (52, 0x2003, "frame CRC")]:
        t = (12 + tss + 1 + index) * period
        bad = flip(wire, t, t + period)
        reject(reason, fr.read, bad, rate=rate)
        await play(dut, [bad], rng.randint(1, CLK))
        got = await chip.receive(0, 20)
        need(got == code, f"damage {reason} status {got:04x} expected {code:04x}")
    # Corrupt only the header check. Renew the outer check so that
    # a frame-CRC test alone would accept the altered message.
    original = fr.frame_bytes(frame, "A")
    altered = bytearray(original)
    altered[3] ^= 1
    bits = "".join(f"{b:08b}" for b in altered[:-3])
    altered[-3:] = fr.crc(bits, 24, 0x5D6DCB, fr.SEED["A"]).to_bytes(3, "big")
    bad = wire
    for j, (a, b) in enumerate(zip(original, altered)):
        for k in range(8):
            if (a ^ b) >> (7 - k) & 1:
                t = (12 + tss + 1 + j * 10 + 2 + k) * period
                bad = flip(bad, t, t + period)
    reject("header CRC", fr.read, bad, rate=rate)
    await play(dut, [bad], rng.randint(1, CLK))
    need(await chip.receive(0, 20) == 0x2002, "wrong header CRC not reported")
    await play(dut, [fr.wave(frame, "B", rate)], rng.randint(1, CLK))
    need(await chip.receive(0, 20) == 0x2003, "accepted channel B seed on A")
    # At 10 Mbit/s the host note explicitly disclaims this check.
    t = (12 + tss + 1 + len(original) * 10) * period
    await play(dut, [flip(wire, t, t + period)], rng.randint(1, CLK))
    got = await chip.receive(0, 20)
    if rate == 10_000_000 and got & 0xfc00 == 0x1000:
        dut._log.info("NO 2 at 10 Mbit/s: FES 11 accepted, as documented")
    else:
        need(got == 0x2004, f"FES 11 status {got:04x}")




async def fr_symbol(dut, label, chip, rate, channel):
    n = "AB".index(channel)
    start = {2_500_000: 3, 5_000_000: 6, 10_000_000: 9}[rate]
    for width, times, idle in [(start + 30, 1, False), (60 * rate // 10_000_000, 3, True)]:
        trace = []
        task = cocotb.start_soon(observe(trace, lambda: int(dut.uo_out.value) >> (2 + 2 * n) & 1,
                                        dut.uo_out))
        try:
            await chip.send(n, flex.symbol(width, times, idle))
            reply = await chip.receive(n, 100)
            await delay(6 * US)
        finally:
            task.cancel()
            await delay(1)
        need(reply == 0x4000 and len(trace) == 1 + 2 * times and trace[0][1] == trace[-1][1] == 1,
             f"symbol {reply:04x} {trace}")
        expected = width * (60_000_000 // rate) * CLK
        for (t, bit), (end, _) in zip(trace[1:], trace[2:]):
            need(end - t == expected * (3 if bit else 1), f"symbol width {end - t} ps")
        if not idle:
            tape(label + " CAS", trace + [(now(), 1)], 100_000_000,
                 f"flexray:channel=0:channel_type={channel}:bitrate={rate}", "cas",
                 ["Collision avoidance symbol"])
            # One CAS on RxD. The host sees its duration in timer ticks.
            await play(dut, [[(0, 1), (6 * US, 0), (6 * US + expected, 1), (12 * US + expected, 1)]],
                       1)
            got = await chip.receive(0, 20)
            need(got & 0xf000 == 0x3000 and abs((got & 4095) * 16 * CLK - expected) <= 16 * CLK,
                 f"received symbol {got:04x} expected {expected} ps")


async def fr_slot(dut, label, chip, rng):
    # One followed static slot and one cycle of holdover. Stop before
    # a third slot. This does not constitute a cluster state machine.
    ref = fr.Frame(23, 63, rng.randbytes(4))
    own = fr.Frame(77, 0, rng.randbytes(4))
    await chip.write(DATA, 780, frame_words(own))
    await chip.write(DATA, 208, [ref.identifier, 400, 800, 0, 780, 3])
    trace = []
    task = cocotb.start_soon(observe(trace, lambda: int(dut.uo_out.value) >> 2 & 1, dut.uo_out))
    try:
        wave = fr.wave(ref)
        start = await play(dut, [wave], rng.randint(1, CLK)) + wave[1][0]
        frame_tape(label + " reference", wave, ref, 10_000_000, "A", 0)
        need((await chip.receive(0, 20)) & 0xfc00 == 0x1000, "missing reference")
        for _ in range(2):
            need(await chip.receive(0, 100) == 0x4000, "missing static slot")
        await delay(10 * US)
    finally:
        task.cancel()
        await delay(1)
    times = []
    for i, cycle in enumerate((63, 0)):
        left = start + i * 800 * 16 * CLK
        right = left + 600 * 16 * CLK
        edges = [(t, v) for t, v in trace if left < t < right]
        need(edges and edges[-1][1] == 1, f"slot {i} missing")
        times.append(edges[0][0])
        frame = own._replace(cycle=cycle)
        capture = [(left, 1)] + edges + [(min(right, now()), 1)]
        fr.device(capture, frame)
        frame_tape(label + f" cycle {i}", capture, frame, 10_000_000, "A", 0)
    offset = times[0] - start - 400 * 16 * CLK
    period = times[1] - times[0]
    dut._log.info(f"slot start offset {offset} ps, cycle {period} ps")
    need(3_100_000 - 16 * CLK <= offset <= 3_300_000 + 16 * CLK, "slot start outside one timer tick")
    need(abs(period - 800 * 16 * CLK) <= 16 * CLK, "slot spacing")


@cocotb.test()
async def flexray(dut):
    bench = Bench(dut)
    for rng in bench.seeds():
        for rate in ([10_000_000] if SHORT else fr.TSS):
            chip = await start(dut, inputs=3)
            mask = await load(chip, flex.parts(speed=rate, wrong=WRONG))
            await chip.run(mask)
            await delay(70 * US)
            a = fr.Frame(rng.randint(1, 1023), rng.randrange(64), rng.randbytes(8))
            b = fr.Frame(rng.randint(1, 1023), rng.randrange(64), rng.randbytes(6), preamble=True)
            cases = [("A", a, 0), ("B", b, 0)]
            if not SHORT:
                cases += [("A", fr.Frame(1, 0, b""), 0),
                          ("B", fr.Frame(1023, 63, bytes(4), null=True, sync=True, startup=True), 0),
                          ("B", fr.Frame(2047, 17, rng.randbytes(254)), 6)]
            for ch, frame, dts in cases:
                await bench.case(f"2 TX {ch} {rate} {len(frame.payload)} bytes", fr_send, chip,
                                 rate, ch, frame, dts, fault="frame CRC")
            if WRONG:
                continue
            for ppm in ([0] if GATES else [-1500, 0, 1500]):
                await bench.case(f"2 RX A+B {rate} ppm {ppm}", fr_receive, chip, rate, rng, [a, b], ppm)
            if not GATES:
                dynamic = [fr.Frame(1735, 19, rng.randbytes(254)), fr.Frame(2047, 42, rng.randbytes(254))]
                await bench.case(f"2 RX dynamic A+B {rate}", fr_receive, chip, rate, rng, dynamic, 0, 6)
            await bench.case(f"2 damage {rate}", fr_errors, chip, rate, rng)
            if not GATES:
                await bench.case(f"1 symbols {rate}", fr_symbol, chip, rate, "A")
                if rate == 10_000_000:
                    await bench.case("1 slot", fr_slot, chip, rng)
    dut._log.info("NO 1 full node: no startup or wakeup state machine, clock agreement or cluster schedule")
    bench.finish()
