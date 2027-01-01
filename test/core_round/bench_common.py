# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""What the benches of the core round share: numbered points, records of the wires, a fresh chip and the tapes for sigrok.

    SEED    any text. It changes all contents, phases, errors and pauses.
    WRONG   yes: the programs get the mistake that their host notes name (broken=True).
    LONG    yes: only then the tests with a long wire exist, those that begin with <protocol>_long."""

import math
import os
import random
import sys
from contextlib import contextmanager
from pathlib import Path

import cocotb
from cocotb.triggers import First, ReadOnly, Timer
from cocotb.utils import get_sim_time

for folder in (".", "test", "tools"):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / folder))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test as basic  # noqa: E402
from chip import MAILBOX  # noqa: E402
import tape as keep  # noqa: E402
from standards import Wrong  # noqa: E402

SEED = os.environ.get("SEED", "letterpress")
WRONG = os.environ.get("WRONG") == "yes"
LONG = os.environ.get("LONG") == "yes"
NS, US, MS = 1000, 1_000_000, 1_000_000_000                 # ps


def ps():
    return round(get_sim_time("ps"))


def draw(name):
    return random.Random(f"{SEED} {name}")


def long_test():
    return cocotb.test() if LONG else (lambda test: None)


async def until(when):
    left = math.ceil(when) - ps()                          # rounded down it could be 0 for ever
    if left > 0:
        await Timer(left, "ps")


class Points:
    """The checks of one test. A judge that refuses, or a comparison that fails, is a no. Any other error stops the test.
    `soft` is for what the sheet does not ask: a no is told, and the test does not fail for it."""

    def __init__(self, dut):
        self.log, self.bad = dut._log, []

    @contextmanager
    def __call__(self, name, soft=False):
        try:
            yield
            self.log.info(f"POINT {name} yes")
        except (AssertionError, Wrong) as why:
            text = (str(why).splitlines() or ["?"])[0][:200]
            self.log.info(f"POINT {name} no: {text}")
            if not soft:
                self.bad.append(f"{name}: {text}")

    def end(self):
        assert not self.bad, f"{len(self.bad)} points do not hold: " + " | ".join(self.bad)


class Record:
    """What `read` gives, as [(ps, value), ...], each time all changes of one instant are done."""

    def __init__(self, signals, read):
        self.signals, self.read = signals, read
        self.trace = [(ps(), read())]
        self.over = False                       # and no cancel(): cocotb 2.1 does not allow it inside of First
        cocotb.start_soon(self.run())

    async def run(self):
        while not self.over:
            await First(*(signal.value_change for signal in self.signals))
            await ReadOnly()
            if self.over:
                return
            now = self.read()
            if now != self.trace[-1][1]:
                self.trace.append((ps(), now))

    def stop(self):
        self.over = True
        return self.trace


async def fresh(dut):
    dut.spi.value = 0b100                       # a test that failed can leave the port of the host in the middle of a word
    chip, _ = await basic.power_up(dut)
    dut.peer_rst_n.value = 0
    dut.ext_oe.value, dut.ext_o.value, dut.pull.value = 0, 0, 0xFF
    dut.__getattr__("in").value = 0x1F
    return chip


async def answer(chip, thread, most):
    """The next word from a thread, in `most` ps."""
    end = ps() + most
    while not (await chip.status())["out"] >> thread & 1:
        assert ps() < end, f"thread {thread} sent nothing for {most / MS:.3f} ms"
        await Timer(5, "us")
    return (await chip.read(MAILBOX, thread))[0]


async def stop(dut, reel, test, judges, every=1):
    """Like keep.stop, but every sample gets four bytes instead of three: sigrok-cli reads a file in pieces of 4 MiB, and
    a piece that ends inside a sample moves all channels from there on. Keeps one sample of `every`."""
    if reel is None:
        return
    await keep.stop(dut, reel, test, judges)
    old, note = Path(f"tapes/{reel}.bin"), Path(f"tapes/{reel}.json")
    if judges:
        folder = Path(f"tapes/{60_000_000 // every}")
        folder.mkdir(exist_ok=True)
        whole = old.read_bytes()
        count = (len(whole) // 3 + every - 1) // every
        wide = bytearray(4 * count)
        for k in range(3):
            wide[k::4] = whole[k :: 3 * every][:count]
        (folder / old.name).write_bytes(wide)
        note.rename(folder / note.name)
    else:
        note.unlink()
    old.unlink()


def same(got, want):
    """Two lists that have to be equal. The text names the first place where they are not."""
    if got != want and not (hasattr(got, "__len__") and hasattr(want, "__len__")):
        raise Wrong(f"{got} came, {want} was asked")
    if got != want:
        k = next((k for k, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
        raise Wrong(f"{len(got)} came, {len(want)} were asked, from number {k} on came {got[k : k + 3]}, asked {want[k : k + 3]}")
