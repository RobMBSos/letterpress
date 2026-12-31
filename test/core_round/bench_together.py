# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""UART, SPI controller and I2C controller at the same time on one chip, with one load of the program memory.

The programs are tools/core/uart.py, spi.py and i2c.py as they are, with the plan of together_host.md. The judges are those of
bench_uart.py, bench_spi.py and bench_i2c.py with their models, also as they are. This file only connects: it gives each of them
its wires, shares the port of the host between three users, and counts. A check prints "POINT <number> ... yes" or "no":

    1  one load holds all programs, and the chip lost no word of the host
    2  all three at once, and each of them right by its own judge
    3  the edges of each one alone and together
    4  one is stopped, changed and started while the other two go on
    5  a mistake in one program is refused by the judge of that one only
    6  the short run for the gates

"keeps up" is told, not checked. It means: together, each of the three needs at most 1 % more time for the same traffic than
alone on the same chip with the same host, and RTS# of the chip never went high. The host here is an ideal one, it starts the
next transfer at once. `rest` is a pause after each transfer."""

import json
from bisect import bisect_left, bisect_right
import os
from pathlib import Path

import cocotb
from cocotb.triggers import Event, First, Lock, Timer

from bench_common import MS, NS, US, Points, Record, draw, fresh, keep, ps, same, stop, until
from chip import CONTROL, DATA, MAILBOX, Chip
from core import i2c, spi, uart
from standards import Wrong, need
import bench_i2c
import bench_spi
import bench_uart
import spi_model
import uart_model
from core_round import i2c_model                           # the name that bench_i2c uses, or its Wrong would be another one
from bench_i2c import Board, Trace, transaction
from bench_spi import CS, MISO, Bus, FlashHost, Partner, content, lane, period, readings
from bench_uart import FORMS, N81, Far, Heard, Port, given
from read_i2c import annotations
from spi_model import Flash, Order, Shape

# The plan of together_host.md. The UART has the places of its host note, so bench_uart.Port fits as it is.
UART_TX, UART_RX, SPI_PAGE, I2C_PAGE, RING, SPI_PAGE_2 = 0, 64, 128, 192, 256, 512
UART_OUT, UART_SIZE = (576, 672), 96                       # two blocks of words
UART_ORDER = {576: 251, 672: 253}                          # the order of each block, two words in the gap after the page of I2C
SPI_AREA, SPI_SIZE = (768, 832), 32                        # two blocks of values, two words each
I2C_LIST, I2C_SIZE = (896, 960), 64                        # two lists of words
T_TX, T_RX, T_SPI, T_I2C = 0, 1, 2, 3
SCL, SDA = 6, 7
TICK = 16.668 * NS
HOW = Path(__file__).resolve().parent.parent.parent / "build/core_bench/together/pair"
PAIR = HOW.read_text().strip() if HOW.exists() else "one"   # how the pair for the UART sender goes out, see Uart.pair
JUDGED = (AssertionError, Wrong, i2c_model.Wrong)


# ---- The port of the host, for three users -----------------------------------------------------------

class Desk:
    """One transfer after the other, in the order in which they are asked for. A word from a thread raises the interrupt, and then
    one reader fetches it for its user."""

    def __init__(self, dut, chip, rest=0):
        self.dut, self.chip, self.rest = dut, chip, rest
        self.lock, self.log, self.running, self.over = Lock(), [], 0, False
        self.boxes, self.news = [[] for _ in range(4)], [Event() for _ in range(4)]

    async def transfer(self, name, words, mhz=10):
        async with self.lock:
            return await self.now(name, words, mhz)

    async def now(self, name, words, mhz=10):
        begin, self.chip.half = ps(), round(500_000 / mhz)
        back = await self.chip.transfer(words)
        if self.rest:
            await Timer(self.rest, "ps")
        self.log.append((begin, ps(), name))
        return back

    async def series(self, name, *transfers):
        """These follow each other, and nobody comes between."""
        async with self.lock:
            for words in transfers:
                await self.now(name, words)

    async def turn(self, on=0, off=0):
        """The run bits of all threads are one word, so the host keeps a copy."""
        self.running = self.running & ~off | on
        await Line(self, "run").write(CONTROL, 0, [self.running])

    async def mail(self):
        line = Line(self, "mail")
        await line.write(CONTROL, 2, [1 << T_TX | 1 << T_SPI | 1 << T_I2C])
        while not self.over:
            if not int(self.dut.uo_out.value) >> 1 & 1:
                await self.dut.uo_out.value_change
                continue
            waits = (await line.status())["out"]
            for thread in range(4):
                if waits >> thread & 1:
                    self.boxes[thread].append((await line.read(MAILBOX, thread))[0])
                    self.news[thread].set()

    async def reply(self, thread, most):
        end = ps() + round(most)
        while not self.boxes[thread]:
            need(ps() < end, f"thread {thread} sent nothing for {most / MS:.3f} ms, at {ps() / US:.3f} us")
            self.news[thread].clear()
            await First(self.news[thread].wait(), Timer(max(1, end - ps()), "ps"))
        return self.boxes[thread].pop(0)

    def share(self, a, b):
        """How much of the time from a to b each user had the port, in %."""
        out = {}
        for begin, end, name in self.log:
            out[name] = out.get(name, 0) + max(0, min(end, b) - max(begin, a))
        return {name: 100 * time / (b - a) for name, time in out.items() if time}


class Line(Chip):
    """The port as one user sees it: a Chip whose transfers wait for their turn."""

    def __init__(self, desk, name):
        super().__init__(desk.chip.spi, desk.chip.out)
        self.desk, self.name = desk, name

    async def transfer(self, words):
        return await self.desk.transfer(self.name, words)

    async def free(self, thread):
        """Until the thread has taken the last word."""
        end = ps() + 50 * MS
        while (await self.status())["in"] >> thread & 1:
            need(ps() < end, f"thread {thread} took no word for 50 ms, at {ps() / US:.3f} us")
            await Timer(5, "us")

    async def send(self, thread, *words):
        await self.free(thread)
        await self.write(MAILBOX, thread, words)


# ---- The wires P0 to P7, for two far ends ------------------------------------------------------------

class Wires:
    """bench_spi.Bus and bench_i2c.Board each set all of P0 to P7. Here each gets a view with its own pins from P0 on."""

    def __init__(self, dut):
        self.dut, self.parts, self.dead = dut, {}, False

    def put(self, name, first, value):
        self.parts[name, first] = int(value) << first
        if not self.dead:                                   # a far end of the scene before may still do one step
            whole = 0
            for (other, _), part in self.parts.items():
                whole |= part if other == name else 0
            getattr(self.dut, name).value = whole

    def view(self, first):
        return View(self, first)


class Seen:
    def __init__(self, signal, first):
        self.signal, self.first = signal, first

    @property
    def value(self):
        return int(self.signal.value) >> self.first

    @property
    def value_change(self):
        return self.signal.value_change


class Driven:
    def __init__(self, wires, name, first):
        self.wires, self.name, self.first = wires, name, first

    def set(self, value):
        self.wires.put(self.name, self.first, value)

    value = property(None, set)


class View:
    def __init__(self, wires, first):
        self.bus, self.uio_oe, self.uio_out = (Seen(getattr(wires.dut, name), first) for name in ("bus", "uio_oe", "uio_out"))
        self.ext_oe, self.ext_o = Driven(wires, "ext_oe", first), Driven(wires, "ext_o", first)


def cut(trace, a, b):
    """The part of a record from a to b."""
    k = max(0, bisect_right(trace, a, key=lambda step: step[0]) - 1)
    return [(a, trace[k][1]), *(step for step in trace[k + 1 : bisect_right(trace, b, key=lambda step: step[0])])]


# ---- The three users ---------------------------------------------------------------------------------

class User:
    """What the three have in common. A session is what the judge gets in one piece: from a start to the next stop."""

    def __init__(self, scene, title):
        self.scene, self.desk, self.line, self.dut = scene, scene.desk, Line(scene.desk, self.name), scene.dut
        self.rng, self.faults, self.sessions, self.until, self.spots = draw(f"together {self.name} {title}"), [], [], 0, []
        self.broken = scene.broken == self.name

    async def safe(self, work):
        """What goes wrong here is a fault of this user, and the other two go on."""
        try:
            await work
        except JUDGED as why:
            self.faults.append(f"{(str(why).splitlines() or ['?'])[0]}, at {ps() / US:.1f} us")

    @property
    def goes(self):
        return ps() < self.until and not self.faults

    async def begin(self):
        await self.desk.turn(on=self.bits)
        await Timer(self.wait(), "ps")
        self.since = ps()

    async def halt(self):
        await self.desk.turn(off=self.bits)

    async def repeat(self, count, pauses, unit):
        """`count` units with pauses between them. Then it goes on until the others have theirs too, so that nobody ends alone."""
        while not all(len(user.spots) >= count or user.faults for user in self.scene.users):
            await Timer(round(pauses.uniform(1, 60) * US), "ps")
            begin = ps()
            await unit()
            self.spots.append((begin, ps()))

    async def judge(self):
        for session in self.sessions:
            await self.look(*session)
        need(not self.faults, self.faults and self.faults[0])


class Uart(User, Port):
    """Port of bench_uart gives the pages, the ring and the judge. New is that both ways never stop, as the host note allows it: one
    block goes out and one waits, and the ring is read and RTS# told all the time."""

    name, bits = "uart", 1 << T_TX | 1 << T_RX

    def __init__(self, scene, title, form, baud, error=0.01):
        Port.__init__(self, scene.dut, None)
        User.__init__(self, scene, title)
        self.chip, self.box, self.most = self.line, Lock(), error
        self.bytes_in, self.bytes_out = draw(f"together uart in {title}"), draw(f"together uart out {title}")
        self.first = (form, baud)
        self.loose, self.cts, self.fars, self.how, self.quiet, self.plain = False, [], [], PAIR, False, False

    async def load(self, chip):
        self.drive(1, 0)
        tx, rx = (uart.sender(), uart.receiver()) if self.plain else (uart.sender(9, 9), uart.receiver(8, 9))
        size = await chip.load(T_TX, tx, {"BASE": UART_TX}) + await chip.load(T_RX, rx, {"BASE": UART_RX, "RING": RING})
        await self.pages(*self.first)
        return size

    async def pages(self, form, baud):
        self.form, self.baud, self.bit = form, baud, 1e12 / baud
        self.frame = (uart_model.before(form) + form.stop) * self.bit
        tx, rx = uart.config(baud, bits=form.bits, kind=form.parity, stops=form.stop, broken=self.broken)
        await self.line.write(DATA, UART_TX, tx + rx)
        self.size = max(8, min(UART_SIZE, int(800 * US / self.frame)))      # a block takes less than a millisecond, so that it can end soon

    def wait(self):
        return round(25 * US + 2 * self.bit)

    async def begin(self):
        await User.begin(self)
        self.consumer, self.old, self.asked = 0, [], []

    async def block(self, slot, values):
        await self.line.write(DATA, slot, [uart.frame(v, self.form.bits, self.form.parity, self.form.stop) for v in values])
        self.asked += [("byte", v) for v in values]
        async with self.box:                                # the word for RTS# may come only between whole pairs
            await self.pair(slot, len(values))
        return slot + len(values)

    def mail(self, slot, count):
        """The one transfer to the mailbox that starts a block. The order itself is in data memory before."""
        return [MAILBOX << 14 | T_TX, UART_ORDER[slot]] if self.how == "order" else [MAILBOX << 14 | T_TX, slot, count]

    async def pair(self, *words):
        """"one" is what the host note of a3ada6e says: both words in one write. "slow" is one write at 5 MHz, and "two" waits until the
        first word is taken, both added after the first run. "order" is for correction 2: the pair is in data memory, and one word
        with its place goes to the mailbox."""
        if self.how == "order":
            await self.line.write(DATA, UART_ORDER[words[0]], uart.order(*words))
            await self.line.send(T_TX, UART_ORDER[words[0]])
            return
        await self.line.free(T_TX)
        if self.how == "two":
            await self.line.write(MAILBOX, T_TX, words[:1])
            await self.line.send(T_TX, words[1])
        else:
            await self.desk.transfer(self.name, [MAILBOX << 14 | T_TX, *words], 5 if self.how == "slow" else 10)

    async def done(self, want):
        most = 5 * MS + (200 if self.cts else 3) * UART_SIZE * self.frame
        back = await self.desk.reply(T_TX, most)
        need(back == want, f"the reply to a block is {back}, {want} is the address after it")

    def values(self):
        count = self.bytes_out.randrange(1, self.size + 1) if self.loose else self.size
        return [self.bytes_out.randrange(1 << self.form.bits) for _ in range(count)]

    async def send(self):
        waiting, turn = [], 0
        while self.goes or waiting and not self.faults:
            if self.goes and len(waiting) < (1 if self.plain else 2):      # only flow control lets a second one wait
                if self.loose:
                    await Timer(round(self.bytes_out.choice((0, 0, 1)) * self.bytes_out.uniform(0, 300) * US) + 1, "ps")
                waiting.append(await self.block(UART_OUT[turn], self.values()))
                turn ^= 1
            else:
                await self.done(waiting.pop(0))

    async def fetch(self, count):
        """The far end sends without a gap while RTS# is low."""
        error = self.bytes_in.uniform(-self.most, self.most)
        items = given([self.bytes_in.randrange(1 << self.form.bits) for _ in range(count)])
        if self.loose:
            items = [item._replace(gap=self.bytes_in.choice((0, 0, 0, self.bytes_in.uniform(0, 20)))) for item in items]
        far, times = Far(self, items, error, 0), []
        plain, talker = far.talker.step, far.talker

        def step(now, cts=0):
            before = talker.sent
            level = plain(now, 0 if self.plain else cts)     # without flow control nobody looks at P9
            if talker.sent != before:
                times.append(now)
            return level

        talker.step = step
        self.fars.append((far, times))
        try:
            pace = min(round(64 * self.frame), MS)
            while self.goes:
                await until(min(self.until, ps() + pace))
                await self.collect()
            talker.items.clear()                            # a frame that has begun goes to its end
            while not talker.done:
                await Timer(round(self.frame), "ps")
            await Timer(round(3 * self.frame) + 20 * US, "ps")
            await self.collect()
        finally:
            far.stop()
            self.want = uart_model.told(items[: talker.sent])

    async def collect(self):
        """The new limit, and then the word for RTS#. The host note names no time between the two. With "two" they follow each other at
        once, added after the ring had overrun: the ring was at its new limit, RTS# was high, and then the late word made it low."""
        if await self.drain() and not self.plain:
            limit = self.consumer + 254 & 0xFFFF
            if self.how == "two":
                async with self.box:
                    await self.line.free(T_TX)
                    await self.desk.series(self.name, [DATA << 14 | UART_RX + 63, limit], [MAILBOX << 14 | T_TX, 0xFFFF])
                return
            await self.line.write(DATA, UART_RX + 63, [limit])
            async with self.box:
                await self.line.send(T_TX, 0xFFFF)

    async def hand(self):
        """CTS# of the far end goes up and down."""
        rng = draw("together cts")
        while self.goes:
            for level in (1, 0):
                await Timer(round(rng.choice((rng.uniform(1, 30), rng.uniform(1, 90), rng.uniform(1, 200) if level == 0 else 1)) * self.bit), "ps")
                self.drive(1, level)
                self.cts.append((ps(), level))

    async def stream(self, out=None):
        count = round((min(self.until - ps(), 60 * MS)) / self.frame * 1.1) + 20
        hand = cocotb.start_soon(self.hand()) if self.cts else None
        task = cocotb.start_soon(self.safe(self.fetch(count)))
        await self.safe(out or self.send())
        if out:
            self.until = ps()
        await task
        if hand:
            await hand
        await Timer(round(3 * self.frame) + 20 * US, "ps")
        self.sessions.append((self.since, ps(), self.form, self.baud, self.asked, self.told(), self.want))

    async def units(self, count, pauses):
        async def unit():
            await self.done(await self.block(UART_OUT[0], [self.bytes_out.randrange(256) for _ in range(24)]))
        if self.quiet:                                      # the far end is still, so no word for RTS# comes into a block
            await self.safe(self.repeat(count, pauses, unit))
            await Timer(round(3 * self.frame), "ps")
            self.sessions.append((self.since, ps(), self.form, self.baud, self.asked, [], []))
            return
        self.until = ps() + 60 * MS
        await self.stream(self.repeat(count, pauses, unit))

    async def look(self, a, b, form, baud, asked, got, want):
        self.form, self.baud, self.bit = form, baud, 1e12 / baud
        wire = uart_model.squeeze([(when, level & 1) for when, level in cut(self.scene.outs.trace, a, b)])
        frames = self.sent_right(wire, b, asked)
        same(got, want)
        if self.cts:
            longest = bench_uart.held(frames, self.cts, form, baud)      # point 14 of uart_scope.md. uart_model.obeys asks for more
            self.dut._log.info(f"MEASURED a frame began at most {longest:.2f} bits after CTS# went high, at {baud:.0f} baud")

    def sent_right(self, wire, end, asked):
        frames = Port.sent(self, Heard(wire, end, asked, None, None))
        if self.plain:
            inside = [gap for k, gap in enumerate(uart_model.gaps(frames, self.baud), 1) if k % self.size]
            self.dut._log.info(f"MEASURED UART without flow control at {self.baud:.0f} baud: at most {max(inside, default=0):.2f} bits of silence in a block")
        return frames

    def edges(self):
        return [cut(uart_model.squeeze([(when, level & 1) for when, level in self.scene.outs.trace]), *spot)[1:] for spot in self.spots]

    def progress(self, begin):
        falls, out, frame = [when for when, level in uart_model.squeeze([(w, v & 1) for w, v in self.scene.outs.trace]) if not level], [], 0
        for when in falls:
            if when >= frame:
                out.append(when - begin)
                frame = when + self.frame - 0.6 * self.bit
        return {"uart out": out, "uart in": [when - begin for when in (self.fars[0][1] if self.fars else [])]}

    def stalled(self, a, b):
        """How long RTS# was high from a to b, in %."""
        steps = [*cut(self.fars[0][0].rts.trace, a, b), (b, 0)]
        return 100 * sum(right[0] - left[0] for left, right in zip(steps, steps[1:]) if left[1]) / (b - a)

    def tape(self):
        _, _, _, _, asked, _, want = self.sessions[0]
        items = [[uart_model.Item(*pair) for pair in side] for side in (asked, want)]
        return [("uart", judge) for judge in self.judges(keep.sent(8), items[0])], [("uart in", judge) for judge in self.judges(keep.heard(8), items[1])]


class Spi(User):
    """Targets on P3 and P5, a W25Q flash on P4. The host does what bench_spi.Controller does, with the places of the plan and with
    a page of configuration that stays as long as it is right."""

    name, bits = "spi", 1 << T_SPI

    def __init__(self, scene, title, hz, width=32):
        super().__init__(scene, title)
        self.partner = Partner(draw(f"together spi answers {title}"), (0, 20 * NS))
        self.flash = Flash(rng=draw(f"together flash {title}"), hurry=40)
        self.targets = self.partner.targets
        self.targets[CS + 1] = self.flash
        self.bus = Bus(scene.wires.view(0), self.targets)
        self.hz, self.loose = hz, False
        self.shape = Shape(self.rng.randrange(4), width, self.rng.random() < 0.5 and width == 32)
        self.memory = FlashHost(self, self.rng.choice((0, 3)), hz, self.rng)
        self.flash.poke(0, [self.rng.randrange(256) for _ in range(4096)])
        self.pages, self.last, self.idle, self.asked, self.finished = {SPI_PAGE: None, SPI_PAGE_2: None}, SPI_PAGE_2, 0, [], []

    async def load(self, chip):
        return await chip.load(T_SPI, spi.controller(selects=(3, 4, 5)))

    def wait(self):
        return 25 * US

    async def begin(self):
        await super().begin()
        self.asked, self.idle = [], 0

    async def transfer(self, shape, hz, words, select=1, lead=0, tail=0, idle=0, blocks=None):
        """One select. `blocks` is there because FlashHost gives it. The buffers of the plan decide here. FlashHost names no select."""
        target = self.targets[CS + select]
        for _ in range(500):
            if target.ss:
                break
            await Timer(100, "ns")
        if select != 1:
            self.partner.ready(select, shape)
        page = spi.config(mode=shape.mode, bits=shape.width, lsb=shape.low, hz=hz, select=select, lead=lead, tail=tail, idle=idle, broken=self.broken)
        at = next((place for place, words_there in self.pages.items() if words_there == page), None)
        if at is None:                                      # the one that was used last may still be in use
            at = SPI_PAGE + SPI_PAGE_2 - self.last
            await self.line.write(DATA, at, page)
            self.pages[at] = page
        self.last = at
        self.asked.append(Order(select, list(words), shape, period(hz), lead * NS, tail * NS, min(self.idle, idle) * NS))
        self.idle, number = idle, len(target.heard)
        parts = [words[k : k + SPI_SIZE] for k in range(0, len(words), SPI_SIZE)]
        pack = lambda k: self.line.write(DATA, SPI_AREA[k % 2], spi.pack(parts[k], shape.width, shape.low))
        most, got = 20 * MS + SPI_SIZE * shape.width * period(hz) * 2, []
        await self.line.send(T_SPI, at)
        await pack(0)
        for k, part in enumerate(parts):
            head = SPI_AREA[k % 2] | (0x8000 if k + 1 < len(parts) else 0)
            if k == 0:
                await self.line.send(T_SPI, head)
                await self.line.send(T_SPI, len(part))
                if len(parts) > 1:
                    await pack(1)
            back = await self.desk.reply(T_SPI, most)
            need(back == head + 2 * len(part), f"the reply to a block is {back:#x}, {head + 2 * len(part):#x} is the address after it")
            if k + 1 < len(parts):                          # first the next block goes out, then this one is read
                await self.line.send(T_SPI, SPI_AREA[(k + 1) % 2] | (0x8000 if k + 2 < len(parts) else 0))
                await self.line.send(T_SPI, len(parts[k + 1]))
            got += spi.unpack(await self.line.read(DATA, SPI_AREA[k % 2], 2 * len(part)), shape.width, shape.low)
            if k + 2 < len(parts):
                await pack(k + 2)
        self.finished.append((select, self.asked[-1], got, number))
        return got

    async def read(self, count, fast=True):
        place = self.rng.randrange(4096 - count)
        got = await self.memory.call([*FlashHost.place(0x0B if fast else 0x03, place), *([0] if fast else [])], count)
        same(got, self.flash.peek(place, count))

    async def steady(self):
        while self.goes:
            await self.transfer(self.shape, self.hz, content(self.rng, self.shape, 40), 0)
            if self.goes:
                await self.read(59)

    async def small(self):
        """For the gates."""
        same(await self.memory.call([0x9F], 3), [0xEF, 0x40, 0x14])
        await self.transfer(self.shape, self.hz, content(self.rng, self.shape, 3), 0)

    async def wild(self):
        """Any shape and rate to two targets, and all that a flash is used for."""
        rng, flash = self.rng, self.flash
        while self.goes:
            kind = rng.choice(("target", "target", "read", "program", "erase"))
            if kind == "target":
                shape = Shape(rng.randrange(4), rng.choice((8, 16, 32, rng.randrange(4, 33))), rng.random() < 0.5)
                times = {key: rng.choice((0, 0, rng.randrange(4000))) for key in ("lead", "tail", "idle")}
                await self.transfer(shape, rng.choice((15e6, 1e6, self.hz, 15e6 * 0.05 ** rng.random())), content(rng, shape, rng.randrange(1, 80)), rng.choice((0, 2)), **times)
            elif kind == "read":
                await self.read(rng.randrange(1, 100), rng.random() < 0.5)
            else:
                size = rng.randrange(1, 60)
                place = rng.randrange(16) * 256 + rng.randrange(256 - size)
                old, values = flash.peek(place, size), [rng.randrange(256) for _ in range(size)]
                await self.memory.call([0x06])
                if kind == "erase":
                    await self.memory.call(FlashHost.place(0x20, place))
                    want = [0xFF] * size
                else:
                    await self.memory.call(FlashHost.place(0x02, place) + values)
                    want = [a & b for a, b in zip(old, values)]
                await self.memory.ready(20 * MS)
                same(flash.peek(place, size), want)
                same(await self.memory.call(FlashHost.place(0x03, place), size), want)

    async def stream(self, work=None):
        await self.safe(work or (self.wild() if self.loose else self.steady()))
        await Timer(60, "us")
        self.sessions.append((self.since, ps(), self.asked))

    async def units(self, count, pauses):
        async def unit():
            shape = Shape(self.rng.randrange(4), self.rng.choice((8, 16, 32)), self.rng.random() < 0.5)
            await self.transfer(shape, self.hz, content(self.rng, shape, 16), self.rng.choice((0, 2)))
        await self.stream(self.repeat(count, pauses, unit))

    async def look(self, a, b, asked):
        for select, order, got, number in self.finished:
            target = self.targets[CS + select]
            need(number < len(target.heard), "the target was not selected")
            same(spi_model.words_of(target.heard[number], order.shape), order.words)
            if select != 1:
                same(got, target.sent[number][: len(order.words)])
        for target in self.targets.values():
            need(not target.errors, target.errors and target.errors[0])
        need(not self.flash.ignored, f"the flash refused {self.flash.ignored[:3]}")
        trace = cut(self.scene.pins.trace, a, b)
        for when, (bus, drives, _) in trace:
            need(not drives >> MISO & 1, f"the chip drives MISO at {when / US:.3f} us")
            need(bus >> CS & 7 == 7 or drives & 3 == 3, f"SCK or MOSI are not driven in a select at {when / US:.3f} us")
        wires = [(when, bus) for when, (bus, _, _) in trace]
        spi_model.watch(lane(wires, 0), lane(wires, 1), [lane(wires, CS + k) for k in range(3)], asked)

    def edges(self):
        """SCK, MOSI and the selects, from each fall of a select to its rise."""
        wires, out = spi_model.squeeze([(when, bus & 0b111011) for when, (bus, _, _) in self.scene.pins.trace]), []
        for (_, before), (when, now) in zip(wires, wires[1:]):
            if before >> CS == 7 and now >> CS != 7:
                out.append([])
            if out and (now >> CS != 7 or before >> CS != 7):
                out[-1].append((when, now))
        return out

    def progress(self, begin):
        return {"spi": [when - begin for when, _ in lane([(w, bus) for w, (bus, _, _) in self.scene.pins.trace], 0) if when > begin]}

    def tape(self):
        plain = [(order, got) for select, order, got, _ in self.finished if select == 0]
        memory = [(order, got) for select, order, got, _ in self.finished if select == 1]
        mode = self.memory.shape.mode
        stack = [["spi", {"clk": 0, "mosi": 1, "miso": MISO, "cs": CS + 1, "cpol": mode >> 1, "cpha": mode & 1}], ["spiflash", {"chip": "winbond_w25q80dv"}]]
        judges = readings([order for order, _ in plain], [got for _, got in plain])
        return [("spi", judges[0]), ("spi", {"stack": stack, "show": "spiflash=commands:fields", "expect": spi_model.printed(*zip(*memory))})], [("spi in", judges[1])]


class I2c(User):
    """One target of i2c_model with 256 registers. While one list is worked on, the place of the next one waits in the mailbox."""

    name, bits = "i2c", 1 << T_I2C

    def __init__(self, scene, title, khz, slowest=None):
        super().__init__(scene, title)
        self.khz, self.slowest, self.loose, self.short = khz, slowest or khz, False, False
        self.address = self.rng.randrange(8, 120)
        self.board = Board(scene.wires.view(SCL), self.line)
        self.device = i2c_model.Registers(self.address, self.rng.randbytes(256))
        self.memory, self.pointer = bytearray(self.device.memory), 0
        self.task = cocotb.start_soon(self.board.device(self.device))
        self.wanted = []

    def role(self, khz):
        return i2c.controller(scl=SCL, sda=SDA, thread=T_I2C, base=I2C_PAGE, speed=khz * 1000, broken=self.broken)[0]

    async def load(self, chip):
        """The program knows how long the bus has to be free. The value of the slowest rate is right for all."""
        thread, source, names, _ = self.role(self.slowest)
        size = await chip.load(thread, source, names)
        await self.page(self.khz)
        return size

    async def page(self, khz):
        self.khz = khz
        for place, words in self.role(khz)[3].items():
            await self.line.write(DATA, place, words)

    def wait(self):
        return 20 * US

    async def begin(self):
        await super().begin()
        self.wanted = []

    def write(self, count):
        """The parts of a list, what the wires have to show, and what is read."""
        place, values = self.rng.randrange(256), self.rng.randbytes(count)
        for k, value in enumerate(values):
            self.memory[(place + k) % 256] = value
        self.pointer = (place + count) % 256
        return (self.address, bytes([place]) + values, 0), transaction(self.address, bytes([place]) + values), []

    def read(self, count, place=None):
        self.pointer = self.pointer if place is None else place
        values = bytes(self.memory[(self.pointer + k) % 256] for k in range(count))
        self.pointer = (self.pointer + count) % 256
        first = None if place is None else bytes([place])
        return (self.address, first, count), transaction(self.address, first, values), list(values)

    def order(self):
        rng = self.rng
        if self.short:
            return [self.write(1), self.read(1, rng.randrange(256))]
        if not self.loose:
            return [self.write(8), self.read(12, rng.randrange(256))]
        parts, room = [], I2C_SIZE - 1
        while not parts or rng.random() < 0.5:
            count = rng.randrange(1, 17)
            if room < count + 8:
                break
            room -= count + 8
            parts.append(rng.choice((lambda: self.write(count), lambda: self.read(count), lambda: self.read(count, rng.randrange(256))))())
        return parts

    async def give(self, slot, parts):
        listing = i2c.order(*(part for part, _, _ in parts))
        need(len(listing) <= I2C_SIZE, "the bench asks for too long a list")
        await self.line.write(DATA, slot, listing)
        for k, (_, events, _) in enumerate(parts):          # one list has one START, repeated ones and one STOP
            self.wanted += (["Sr"] if k else ["S"]) + events[1:-1]
        self.wanted.append("P")
        await self.line.send(T_I2C, slot)
        return slot, listing, [values for _, _, values in parts if values]

    async def done(self, slot, listing, values):
        back = await self.desk.reply(T_I2C, 60 * MS)
        same(i2c.answer(back, listing, slot), (i2c.OK, None))
        if values:
            same(i2c.received(listing, await self.line.read(DATA, slot, len(listing))), values)

    async def steady(self):
        waiting, turn = [], 0
        while self.goes or waiting and not self.faults:
            if self.goes and len(waiting) < 2:
                if self.loose:
                    await Timer(round(self.rng.choice((0, 1)) * self.rng.uniform(0, 400) * US) + 1, "ps")
                waiting.append(await self.give(I2C_LIST[turn], self.order()))
                turn ^= 1
            else:
                await self.done(*waiting.pop(0))

    async def stream(self, work=None):
        await self.safe(work or self.steady())
        await Timer(30, "us")
        self.sessions.append((self.since, ps(), self.khz, self.wanted))

    async def units(self, count, pauses):
        async def unit():
            await self.done(*await self.give(I2C_LIST[0], [self.write(3), self.read(3, self.rng.randrange(256))]))
        await self.stream(self.repeat(count, pauses, unit))

    async def look(self, a, b, khz, wanted):
        """Trace.verify of bench_i2c, with a part of the one record in place of its own."""
        bench_i2c.RATE, bench_i2c.T = khz, i2c_model.TIMES[khz]
        trace = Trace.__new__(Trace)
        trace.board, trace.name, trace.start, trace.task, trace.edges = self.board, f"i2c at {khz} kHz", a, Nothing(), []
        trace.samples = [(when, bus >> SCL & 1, bus >> SDA & 1, drives >> SCL, (out & drives) >> SCL) for when, (bus, drives, out) in cut(self.scene.pins.trace, a, b)]
        for when, scl, sda, drives, _ in trace.samples:
            if not trace.edges or (scl, sda) != trace.edges[-1][1:3]:
                trace.edges.append((when, scl, sda, drives))
        try:
            await trace.verify(wanted, "controller")
        except i2c_model.Wrong as why:
            raise Wrong(str(why)) from why
        same(list(self.device.memory), list(self.memory))

    def wire(self):
        return spi_model.squeeze([(when, bus >> SCL) for when, (bus, _, _) in self.scene.pins.trace])

    def edges(self):
        return [cut(self.wire(), *spot)[1:] for spot in self.spots]

    def progress(self, begin):
        return {"i2c": [when - begin for when, level in lane(self.wire(), 0) if level and when > begin]}

    def tape(self):
        return [("i2c", {"stack": [["i2c", {"scl": SCL, "sda": SDA}]], "show": "i2c=addr-data", "expect": list(annotations(self.sessions[0][3]))})], []


def lost(errors):
    """The error bits of docs/ISA.md, control word 3."""
    names = [text for bit, text in enumerate(("a memory access was lost", "a word was written to a full mailbox and lost")) if errors >> bit & 1]
    need(not names, " and ".join(names))


class Nothing:
    def cancel(self):
        pass


# ---- One scene: a fresh chip with all programs -------------------------------------------------------

class Scene:
    """All programs are always loaded. `only` runs the threads of one user, the others stay stopped."""

    def __init__(self, dut, broken="", rest=0):
        self.dut, self.broken, self.rest = dut, broken, rest

    async def open(self, title, baud, hz, khz, only="", form=N81, error=0.01, width=32, slowest=None, plain=False):
        self.chip = await fresh(self.dut)
        self.desk, self.wires = Desk(self.dut, self.chip, self.rest), Wires(self.dut)
        self.uart, self.spi = Uart(self, f"{title} {baud}", form, baud, error), Spi(self, f"{title} {hz}", hz, width)
        self.i2c, self.uart.plain = I2c(self, f"{title} {khz}", khz, slowest), plain
        self.all = [self.uart, self.spi, self.i2c]
        self.users = [user for user in self.all if only in ("", user.name)]
        chip = Line(self.desk, "load")
        self.sizes = [await user.load(chip) for user in self.all]
        self.top = chip.top
        dut = self.dut
        self.pins = Record((dut.bus, dut.uio_oe, dut.uio_out), lambda: (int(dut.bus.value), int(dut.uio_oe.value), int(dut.uio_out.value)))
        self.outs = Record((dut.uo_out,), lambda: int(dut.uo_out.value) >> 2 & 3)
        cocotb.start_soon(self.desk.mail())
        for user in self.users:
            await user.begin()
        return self

    async def together(self, *work):
        for task in [cocotb.start_soon(one) for one in work]:
            await task

    async def play(self, window):
        """All users stream for this time, and then end what they have begun."""
        self.start = ps()
        for user in self.users:
            user.until = self.start + window
        await self.together(*(user.stream() for user in self.users))

    async def close(self):
        """Gives the error bits of the chip."""
        errors = (await Line(self.desk, "end").read(CONTROL, 3))[0]
        self.desk.over = self.spi.bus.over = self.wires.dead = True
        self.i2c.task.cancel()
        self.pins.stop(), self.outs.stop()
        return errors

    async def judge(self, point, title, errors):
        with point(f"1 {title}: the chip lost no word"):
            lost(errors)
        for user in self.users:
            with point(f"{title}: {user.name}"):
                try:
                    await user.judge()
                except i2c_model.Wrong as why:
                    raise Wrong(str(why)) from why

    def progress(self):
        out = {}
        for user in self.users:
            out.update(user.progress(self.start))
        return out


def level(steps, window):
    """How many events there are up to the end of the window."""
    return bisect_right(steps, window)


ALONE = {}


async def alone(dut, name, rate, window, rest, plain):
    """The same traffic of one user, with the threads of the others stopped."""
    key = name, rate, window, rest, plain and name == "uart"
    if key not in ALONE:
        rates = {"uart": 1e6, "spi": 15e6, "i2c": 400, name: rate}
        scene = await Scene(dut, rest=rest).open("rates", rates["uart"], rates["spi"], rates["i2c"], only=name, plain=plain)
        await scene.play(window)
        errors = await scene.close()
        point = Points(dut)
        await scene.judge(point, f"2 alone, {name} at {rate:g}", errors)
        ALONE[key] = scene.progress(), scene.desk.share(scene.start, scene.start + window), point.bad
        busy = sum(ALONE[key][1].values())
        dut._log.info(f"MEASURED alone, {name} at {rate:g}: {pace(ALONE[key][0], window)}, the port of the host is busy {busy:.0f} %")
    return ALONE[key]


SIZE = {"uart out": (1, "kB/s"), "uart in": (1, "kB/s"), "spi": (1 / 16, "kB/s"), "i2c": (1 / 9, "kB/s")}      # an event is a frame, an edge or a clock


def pace(progress, window):
    return ", ".join(f"{name} {level(steps, window) * SIZE[name][0] / (window / MS):.1f} {SIZE[name][1]}" for name, steps in progress.items())


async def compare(dut, point, baud, hz, khz, window=6 * MS, rest=0, plain=False):
    """One run of all three at these rates, against each of them alone. True if all keep up."""
    before = {}
    for name, rate in (("uart", baud), ("spi", hz), ("i2c", khz)):
        progress, _, bad = await alone(dut, name, rate, window, rest, plain)
        before.update(progress)
        point.bad += [text for text in bad if text not in point.bad]
    scene = await Scene(dut, rest=rest).open("rates", baud, hz, khz, plain=plain)
    await scene.play(window)
    errors = await scene.close()
    title = f"UART {'without flow control ' if plain else ''}{baud / 1e3:g} kbaud, SPI {hz / 1e6:g} MHz, I2C {khz} kHz{f', {rest / US:g} us between transfers' if rest else ''}"
    await scene.judge(point, f"2 {title}", errors)
    now, parts, good = scene.progress(), [], True
    for name, steps in now.items():
        count = min(level(steps, window), len(before[name]))
        ratio = (before[name][count - 1] - before[name][0]) / (steps[count - 1] - steps[0]) if count > 1 else 0      # without the wait for the first one
        good &= ratio >= 0.99
        parts.append(f"{name} {100 * ratio:.1f} %")
    high = 0 if plain else scene.uart.stalled(scene.start, scene.start + window) if scene.uart.fars else 100
    good &= high == 0
    share = scene.desk.share(scene.start, scene.start + window)
    dut._log.info(f"MEASURED {title}: {'all keep up' if good else 'NOT all keep up'}. Speed against alone: {', '.join(parts)}. RTS# high {high:.0f} %. "
                  f"{pace(now, window)}. Port busy {sum(share.values()):.0f} %: {', '.join(f'{name} {part:.0f}' for name, part in share.items())}")  # fmt: skip
    return good


# ---- The tests ---------------------------------------------------------------------------------------

@cocotb.test()
@cocotb.parametrize(baud=[115_200, 1_000_000, 3_000_000])
async def together_rates(dut, baud):
    """Points 1 and 2: all the rates that were asked for, with contents that never stop."""
    point = Points(dut)
    for hz in (1e6, 15e6):
        for khz in (100, 400):
            await compare(dut, point, baud, hz, khz)
    point.end()


@cocotb.test()
@cocotb.parametrize(baud=[115_200, 500_000, 1_000_000, 2_000_000, 3_000_000])
async def together_limit(dut, baud):
    """How fast SPI can be with this UART and I2C at 400 kHz until one of them has to wait. A word of SPI has 32 bits."""
    point, best = Points(dut), None
    for hz in (1e6, 2e6, 3e6, 5e6, 7.5e6):
        if not await compare(dut, point, baud, hz, 400):
            break
        best = hz
    dut._log.info(f"MEASURED with UART at {baud / 1e3:g} kbaud and I2C at 400 kHz all keep up with SPI {f'up to {best / 1e6:g} MHz' if best else 'at none of the clocks from 1 MHz on'}")
    point.end()


@cocotb.test()
@cocotb.parametrize(baud=[115_200, 1_000_000])
async def together_slow_host(dut, baud):
    """The same with a host that needs 2 us between two transfers."""
    point = Points(dut)
    for hz in (1e6, 15e6):
        await compare(dut, point, baud, hz, 400, rest=2 * US)
    point.end()


@cocotb.test()
@cocotb.parametrize(case=[0, 1, 2, 3])
async def together_mixed(dut, case):
    """Point 2 with everything at any moment: formats, shapes, clocks, targets, erase and program, CTS#, gaps, repeated START."""
    point, rng = Points(dut), draw(f"together mixed {case}")
    form, baud = rng.choice(FORMS), (3e6, 1e6, 115_200, round(3e6 * 0.05 ** rng.random()))[case]
    khz, hz = (400, 100, 400, 100)[case], (15e6, 1e6, 15e6, 5e6)[case]
    scene = await Scene(dut).open(f"mixed {case}", baud, hz, khz, form=form, error=uart_model.tolerance(form))
    for user in scene.users:
        user.loose = True
    scene.uart.cts = [(ps(), 0)]
    with point("1 one load of the program memory holds all: 442 words by the notes"):
        dut._log.info(f"MEASURED the programs have {scene.sizes} words, with the loader {scene.top} of 512")
        same(scene.top, 442)
    await scene.play(12 * MS)
    await scene.judge(point, f"2 mixed, UART {bench_uart.name(form)} at {baud:.0f} baud, I2C at {khz} kHz", await scene.close())
    dut._log.info(f"MEASURED mixed {case}: UART {len(scene.uart.asked)} out and {len(scene.uart.want)} in, SPI {len(scene.spi.finished)} selects, "
                  f"I2C {scene.i2c.wanted.count('P')} lists with {scene.i2c.wanted.count('Sr')} repeated START")  # fmt: skip
    point.end()


UNITS = 10


def moved(first, other):
    """How far the edges of the second run are from those of the first one, counted from the first edge of each unit, in clocks."""
    need(len(first) == len(other) == UNITS, f"{len(other)} units, {len(first)} before")
    worst = 0
    for a, b in zip(first, other):
        a, b = ([(when - side[0][0], value) for when, value in side] for side in (a, b))
        same([value for _, value in b], [value for _, value in a])
        worst = max([worst, *(abs(round((x - y) / TICK)) for (x, _), (y, _) in zip(a, b))])
    return worst


@cocotb.test()
@cocotb.parametrize(rates=[(3_000_000, 15e6, 400), (1_000_000, 1e6, 400), (115_200, 5e6, 100)], quiet=[False, True])
async def together_edges(dut, rates, quiet):
    """Point 3. A unit is a block of 24 frames, a select or a list. Each run has the same units and other pauses between them. How far
    the edges of a unit move from run to run is measured alone first: a pause moves the start against the divider of the voice. Together
    they may move by one clock more than that. `quiet`, added after the first run: RXD of the chip is still, so RTS# needs no words."""
    point, runs = Points(dut), {}
    for only, number in [(name, k) for name in ("uart", "spi", "i2c") for k in range(4)] + [("", 4), ("", 5)]:
        scene = await Scene(dut).open("edges", *rates, only=only)
        scene.uart.quiet = quiet
        await scene.together(*(user.units(UNITS, draw(f"pauses {user.name} {number}")) for user in scene.users))
        await scene.judge(point, f"3 {'together' if not only else 'alone'}, run {number} at {rates}", await scene.close())
        for user in scene.users:
            runs.setdefault(user.name, []).append(user.edges()[:UNITS])
    for name, (first, *others) in runs.items():
        with point(f"3 {name}: the edges together are where they are alone, at {rates}{', RXD is still' if quiet else ''}"):
            far = [moved(first, other) for other in others]
            dut._log.info(f"MEASURED at {rates}{', RXD still,' if quiet else ''} the edges of {name} move by up to {far[:3]} clocks from run to run alone, and by {far[3:]} together. "
                          f"{sum(len(unit) for unit in first)} edges in {len(first)} units")  # fmt: skip
            need(max(far[3:]) <= max(far[:3]) + 1, f"{max(far[3:])} clocks together, {max(far[:3])} alone")
    point.end()


@cocotb.test()
@cocotb.parametrize(victim=["uart", "spi", "i2c"])
async def together_change(dut, victim):
    """Point 4, without a new load. The other two never stop, and one judge gets all that they did in one piece."""
    point, rng = Points(dut), draw(f"together change {victim}")
    scene = await Scene(dut).open(f"change {victim}", 1_000_000, 5e6, 400, slowest=100)
    one = getattr(scene, victim)
    others, changes, still = [user for user in scene.users if user is not one], [], []
    scene.start = ps()

    async def turns():
        for number in range(6):
            one.until = ps() + round(rng.uniform(0.5, 1.5) * MS)
            await one.stream()
            if number == 5 or one.faults:
                break
            await one.halt()
            await Timer(round(rng.uniform(0, 100) * US) + 1, "ps")
            if victim == "uart":
                form, baud = rng.choice(FORMS), rng.choice((115_200, 1_000_000, 3_000_000, round(3e6 * 0.03 ** rng.random())))
                one.most = uart_model.tolerance(form)
                await one.pages(form, baud)
                changes.append(f"{bench_uart.name(form)} at {baud}")
            elif victim == "spi":
                one.hz = one.memory.hz = rng.choice((1e6, 15e6, 15e6 * 0.05 ** rng.random()))
                one.shape = Shape(rng.randrange(4), rng.randrange(4, 33), rng.random() < 0.5)
                one.memory.shape = Shape(rng.choice((0, 3)))
                changes.append(f"mode {one.shape.mode}, {one.shape.width} bits at {one.hz / 1e6:.2f} MHz")
            else:
                await one.page(500 - one.khz)
                changes.append(f"{one.khz} kHz")
            await one.begin()
        still.extend(user.goes for user in others)
        for user in others:                                 # they go on for a while after the last change
            user.until = min(user.until, ps() + 300 * US)

    for user in others:
        user.until = scene.start + 40 * MS
    await scene.together(turns(), *(user.stream() for user in others))
    errors = await scene.close()
    dut._log.info(f"MEASURED {victim} was changed to {', '.join(changes)}, in {(ps() - scene.start) / MS:.1f} ms")
    with point(f"4 {victim} was stopped, changed and started 5 times while the other two went on"):
        same(len(changes), 5)
        need(all(still) and all(len(user.sessions) == 1 for user in others), "one of the others had stopped before")
    await scene.judge(point, f"4 {victim} changes", errors)
    point.end()


@cocotb.test()
@cocotb.parametrize(how=["one", "slow", "two"], baud=[115_200, 500_000, 1_000_000, 2_000_000, 3_000_000])
async def together_pair(dut, how, baud):
    """Added after the first run, in which the count of a pair was lost: how often that is. Only the sender works, with blocks of 6
    frames. After each pair the host reads the error bits. A lost word ends a try, because after it the sender is out of step."""
    point, rng, sent, tries = Points(dut), draw(f"pair {baud}"), 0, []
    for number in range(8 if baud > 2e5 else 2):
        scene = await Scene(dut).open(f"pair {number}", baud, 15e6, 400, only="uart")
        one, waiting, turn = scene.uart, [], 0
        one.how = how
        for _ in range(60):
            await Timer(rng.randrange(1, 20 * US), "ps")
            if len(waiting) == 2:
                await one.done(waiting.pop(0))
            waiting.append(await one.block(UART_OUT[turn], [rng.randrange(256) for _ in range(6)]))
            taken = scene.desk.log[-1]
            turn, sent = turn ^ 1, sent + 1
            if (await one.line.read(CONTROL, 3))[0]:
                falls = [when for when, level in uart_model.squeeze([(w, v & 1) for w, v in scene.outs.trace]) if not level and when < taken[1]]
                starts = [when for k, when in enumerate(falls) if not k or when > falls[k - 1]]
                first = taken[1] - 1.75 * US if how == "one" else taken[0]
                tries.append(f"try {number}, pair {sent}: the first word was in the box at about {first / US:.3f} us, the last falls of TXD before the second one {[round(w / US, 3) for w in starts[-3:]]} us")
                break
        await scene.close()
    dut._log.info(f"MEASURED pairs as '{how}' at {baud / 1e3:g} kbaud: {len(tries)} of {sent} lost their count. {' | '.join(tries[:2])}")
    with point(f"1 no word of a pair is lost, '{how}' at {baud / 1e3:g} kbaud"):
        need(not tries, f"{len(tries)} of {sent} lost")
    point.end()


@cocotb.test()
@cocotb.parametrize(baud=[115_200, 500_000, 1_000_000, 2_000_000, 3_000_000])
async def together_pair_at(dut, baud):
    """Added after together_pair, which lost pairs at 2 Mbaud only. Here the first word of the pair comes into the box at a chosen
    moment: 0.3 of a frame after the start of frame 3 or of the last one, in a block of 6."""
    point, rng = Points(dut), draw(f"pair at {baud}")
    for how in ("one", "slow", "two"):
        for frame in (3, 6):
            lost_at, count, tell = 0, 8 if baud > 2e5 else 3, ""
            for number in range(count):
                scene = await Scene(dut).open(f"pair at {number}", baud, 15e6, 400, only="uart")
                one, begin = scene.uart, ps()
                one.how = "two"
                await one.block(UART_OUT[0], [rng.randrange(256) for _ in range(6)])
                await one.line.write(DATA, UART_OUT[1], [uart.frame(0x55)] * 6)

                def starts():
                    return [when + begin for when in one.progress(begin)["uart out"]]

                while len(starts()) < 2:
                    await Timer(100, "ns")
                first = starts()
                step, word = first[1] - first[0], (3.2 if how == "slow" else 1.6) * US
                await until(first[0] + (frame - 0.7) * step - (2 * word if how != "two" else 2 * 1.6 * US))
                one.how = how
                aim = ps()
                if how == "two":
                    await one.line.write(MAILBOX, T_TX, [UART_OUT[1]])
                    await one.line.send(T_TX, 6)
                else:
                    await scene.desk.transfer("uart", [MAILBOX << 14 | T_TX, UART_OUT[1], 6], 5 if how == "slow" else 10)
                if (await one.line.read(CONTROL, 3))[0]:
                    lost_at += 1
                    tell = tell or f"for example frame 1 from {first[0] / US:.3f} us, the first word in the box at {(aim + 2 * word) / US:.3f}, the second at {(aim + 3 * word) / US:.3f}"
                await scene.close()
            title = f"'{how}' at {baud / 1e3:g} kbaud, the first word comes in frame {frame} of 6"
            dut._log.info(f"MEASURED {title}: {lost_at} of {count} lost their count {tell}")
            with point(f"1 {title}"):
                need(not lost_at, f"{lost_at} of {count} lost")
    point.end()


@cocotb.test()
@cocotb.parametrize(baud=[115_200, 1_000_000])
async def together_plain(dut, baud):
    """Point 2 with the UART that most will take: no CTS# and RTS#. One block after the other, as the host note allows it then."""
    point = Points(dut)
    scene = await Scene(dut).open("plain", baud, 1e6, 400, plain=True)
    dut._log.info(f"MEASURED with the UART without flow control the programs have {scene.sizes} words, with the loader {scene.top} of 512")
    await scene.close()
    for hz in (1e6, 15e6):
        for khz in (100, 400):
            await compare(dut, point, baud, hz, khz, plain=True)
    point.end()


@cocotb.test()
@cocotb.parametrize(baud=[115_200, 500_000, 1_000_000, 2_000_000, 3_000_000])
async def together_order_phase(dut, baud):
    """The first fault of a3ada6e as a case of its own. The word that starts the second block comes to the mailbox at 48 moments, from half
    a frame before the last frame of the first block to one frame after its end. Both blocks have to come, and right."""
    point, rng, bad, scene = Points(dut), draw(f"order phase {baud}"), [], None
    frame, count = 10e12 / baud, 48 if baud > 2e5 else 24
    for number in range(count):
        if scene is None:
            scene = await Scene(dut).open("order phase", baud, 15e6, 400, only="uart")
        one, phase = scene.uart, -0.5 + 2.5 * number / (count - 1)
        blocks = [[rng.randrange(256) for _ in range(6)] for _ in range(2)]
        begin, before = ps(), len(one.asked)
        try:
            await one.line.write(DATA, UART_OUT[1], [uart.frame(v) for v in blocks[1]])
            if one.how == "order":
                await one.line.write(DATA, UART_ORDER[UART_OUT[1]], uart.order(UART_OUT[1], 6))
            want = await one.block(UART_OUT[0], blocks[0])
            spots = []
            while len(spots) < 2:
                await Timer(100, "ns")
                spots = [when + begin for when in one.progress(begin)["uart out"]]
            await until(spots[0] + (5 + phase) * (spots[1] - spots[0]) - 3.2 * US)
            if one.how == "two":
                await one.pair(UART_OUT[1], 6)
            else:
                await scene.desk.transfer("uart", one.mail(UART_OUT[1], 6))
            one.asked += [("byte", v) for v in blocks[1]]
            for place in (want, UART_OUT[1] + 6):
                same(await scene.desk.reply(T_TX, 200 * US + 14 * frame), place)
            await Timer(round(2 * frame), "ps")
            lost((await one.line.read(CONTROL, 3))[0])
            wire = uart_model.squeeze([(when, level & 1) for when, level in cut(scene.outs.trace, begin, ps())])
            one.sent_right(wire, ps(), one.asked[before:])
        except JUDGED as why:
            bad.append(f"{phase:+.2f}: {str(why).splitlines()[0]}")
            await scene.close()
            scene = None
    dut._log.info(f"MEASURED a second block at {baud / 1e3:g} kbaud, '{PAIR}': {len(bad)} of {count} moments are wrong. "
                  f"In frames from the start of the last frame: {' | '.join(bad[:1] + bad[-1:])}")  # fmt: skip
    with point(f"2 a second block starts at every moment around the last frame, {baud / 1e3:g} kbaud"):
        need(not bad, f"{len(bad)} of {count} moments are wrong, the first at {bad and bad[0]}")
    point.end()


@cocotb.test()
@cocotb.parametrize(baud=[115_200, 1_000_000, 3_000_000])
async def together_late_word(dut, baud):
    """The second fault as a case of its own. The host reads all and writes the new limit. The word for RTS# comes some frames before or
    after the ring is at that limit. The ring must not overrun, all bytes have to come, and RTS# goes low when there is room."""
    point = Points(dut)
    for late in (-20, -2, -1, 0, 0.5, 1, 2, 5, 60):
        rng = draw(f"late word {baud} {late}")
        scene = await Scene(dut).open("late word", baud, 15e6, 400, only="uart")
        one = scene.uart
        items = given([rng.randrange(256) for _ in range(700)])
        far, frame = Far(one, items, 0.0, 0), one.frame
        with point(f"2 the word for RTS# comes {late:+g} frames from a full ring, {baud / 1e3:g} kbaud"):
            try:
                await Timer(round(120 * frame), "ps")
                await one.drain()
                limit = one.consumer + 254
                await one.line.write(DATA, UART_RX + 63, [limit])
                while far.talker.sent < limit + min(0, int(late)):
                    await Timer(round(frame / 4), "ps")
                await Timer(round((1 + max(0, late)) * frame), "ps")
                await one.line.send(T_TX, 0xFFFF)
                await Timer(round(40 * frame), "ps")         # an overrun needs only 3 more
                unread = (await one.line.read(DATA, UART_RX + 61))[0] - one.consumer
                need(unread <= 256, f"{unread} words are in the ring of 256, RTS# is {one.out(3)}")
                end = ps() + 1500 * frame
                while len(one.old) < len(items) and ps() < end:
                    if await one.drain():
                        await one.line.write(DATA, UART_RX + 63, [one.consumer + 254 & 0xFFFF])
                        await one.line.send(T_TX, 0xFFFF)
                    await Timer(round(8 * frame), "ps")
                same(one.told(), uart_model.told(items))
                same([one.out(3)], [0])
            finally:
                far.stop()
        await scene.close()
    point.end()


def bring(reel, notes, must):
    """The readings of the wires with a mistake, for bench_together_sigrok.py. In UART and SPI all levels are turned over, and sigrok
    has to refuse that. In I2C SDA comes too late, and the decoder looks at no times, so there it is only told what it does."""
    if reel is not None and notes:
        folder = Path("tapes/60000000/refuse")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{reel}.json").write_text(json.dumps({"judges": notes, "must": must}))


@cocotb.test()
@cocotb.parametrize(broken=["none", "uart", "spi", "i2c"])
async def together_tape(dut, broken):
    """Point 5. With TAPES=yes sigrok reads all from one tape. The mistake in UART is in the sender only, so what the chip hears
    is right also then. The one in SPI is in both ways: the host gets the answers turned over."""
    point = Points(dut)
    scene = await Scene(dut, broken=broken).open("tape", 1_000_000, 5e6, 400, width=8)
    reel = await keep.start(dut)
    await scene.play(4 * MS)
    errors = await scene.close()
    agree, refuse = [], []
    for user in scene.users:
        with point(f"5 {'all right' if broken == 'none' else f'a mistake in {broken}'}: {user.name} is {'refused' if user.name == broken else 'right'}"):
            try:
                why = await user.judge()
            except JUDGED as fault:
                why = str(fault).splitlines()[0]
                dut._log.info(f"MEASURED a mistake in {broken}, the judge of {user.name}: {why[:170]}")
            need((why is not None) == (user.name == broken), why or "the judge found nothing")
        if user.sessions and (user.name != "spi" or len(user.finished) > 1):
            out, back = user.tape()
            (refuse if user.name == broken else agree).extend(judge for _, judge in out)
            (refuse if user.name == broken == "spi" else agree).extend(judge for _, judge in back)     # this mistake turns MISO over too
    with point("5 the chip lost no word"):
        lost(errors)
    await stop(dut, reel, f"together, mistake: {broken}", agree)
    bring(reel, refuse, broken != "i2c")
    point.end()


@cocotb.test()
async def together_gates(dut):
    """Point 6: all three at once for a moment, at the highest rates."""
    point = Points(dut)
    scene = await Scene(dut).open("gates", 3_000_000, 15e6, 400)
    with point("1 one load of the program memory holds all: 442 words by the notes"):
        same(scene.top, 442)
    scene.i2c.short, scene.uart.size = True, 24
    scene.start = ps()
    for user in scene.users:
        user.until = scene.start + 60 * US
    await scene.together(scene.uart.stream(), scene.spi.stream(scene.spi.small()), scene.i2c.stream())
    await scene.judge(point, "6 the short run", await scene.close())
    dut._log.info(f"MEASURED UART {len(scene.uart.asked)} out and {len(scene.uart.want)} in, SPI {len(scene.spi.finished)} selects, "
                  f"I2C {len(scene.i2c.wanted)} events, {(ps() - scene.start) / US:.0f} us")  # fmt: skip
    point.end()
