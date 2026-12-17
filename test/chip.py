# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Drives the host port of one chip, the way the RP2350 on the demo board would."""

import os
import sys
from pathlib import Path

from cocotb.triggers import Timer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from asm import assemble  # noqa: E402
from programs import LOADER  # noqa: E402

PROGRAM, DATA, MAILBOX, CONTROL = range(4)
CLOCK_PS = 16667
GATES = os.environ.get("GATES") == "yes"


def rounds(n):
    """How many times a test repeats with other data. SEEDS multiplies it. On the
    gates each test runs once unless SEEDS says otherwise."""
    if GATES and "SEEDS" not in os.environ:
        return 1
    return n * int(os.environ.get("SEEDS", 1))


class Chip:
    """`spi` is the {select, data, clock} signal of the chip and `out` its output pins."""

    def __init__(self, spi, out, mhz=10):
        self.spi, self.out, self.half = spi, out, round(500_000 / mhz)
        self.top, self.teach = 0, None

    async def transfer(self, words):
        back = []
        self.spi.value = 0b000
        await Timer(self.half, "ps")
        for word in words:
            got = 0
            for k in range(15, -1, -1):
                bit = word >> k & 1
                self.spi.value = bit << 1
                await Timer(self.half, "ps")
                got = got << 1 | (1 if str(self.out.value[0]) == "1" else 0)
                self.spi.value = bit << 1 | 1
                await Timer(self.half, "ps")
            back.append(got)
        self.spi.value = 0b000
        await Timer(self.half, "ps")
        self.spi.value = 0b100
        await Timer(self.half, "ps")
        return back

    async def write(self, space, address, words):
        await self.transfer([space << 14 | address, *words])

    async def read(self, space, address, count=1):
        return (await self.transfer([space << 14 | 1 << 13 | address] + [0] * (count + 1)))[2:]

    async def status(self):
        word = (await self.read(CONTROL, 1))[0]
        return {"halted": word >> 12, "out": word >> 8 & 15, "in": word >> 4 & 15, "busy": word & 15}

    async def load(self, thread, source, names=None):
        """Puts a program after the ones already loaded and sets its start address."""
        if self.teach is None:
            code, labels = assemble(LOADER, self.top)
            await self.write(PROGRAM, self.top, code)
            self.teach, self.top = labels["teach"], self.top + len(code)
        code, _ = assemble(source, self.top, {"teach": self.teach, **(names or {})})
        await self.write(PROGRAM, self.top, code)
        await self.write(CONTROL, 4 + thread, [self.top])
        self.top += len(code)
        return len(code)

    async def run(self, threads):
        await self.write(CONTROL, 0, [threads])

    async def send(self, thread, word):
        while (await self.status())["in"] >> thread & 1:
            pass
        await self.write(MAILBOX, thread, [word])

    async def receive(self, thread, tries=2000):
        for _ in range(tries):
            if (await self.status())["out"] >> thread & 1:
                return (await self.read(MAILBOX, thread))[0]
        raise AssertionError(f"thread {thread} sent nothing")
