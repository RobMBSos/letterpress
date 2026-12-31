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
    for line in (root / "pins.jsonl").read_text().splitlines():
        name, *args = json.loads(line)
        try:
            checks.decode(*args)
        except AssertionError as error:
            print(f"NO sigrok {name}: {str(error)[:350]}")
            errors += 1
        else:
            print(f"YES sigrok {name}, {len(args[4])} annotations")
    print(f"sigrok {checks.decoded} matches, {checks.faults} known faults, {errors} errors")
    return int(errors > 0 or checks.decoded == 0)


if __name__ == "__main__":
    sys.exit(decode(Path(sys.argv[1])))

import cocotb
from cocotb.triggers import First, ReadOnly, ReadWrite, Timer
from cocotb.utils import get_sim_time

from chip import DATA, GATES
from test import power_up
from standards import Wrong, need
from check_models_astra import flip
import stepper_motor_model as motor

sys.path.insert(0, str(HERE.parents[1] / "tools" / "drawn"))
import stepper_motor as step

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
