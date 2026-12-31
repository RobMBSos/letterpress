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
