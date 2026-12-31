# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The bench for tools/core/spi.py, by the author of spi_model.py. The program is of the other author and a black box here:
only its host note was read. A check prints "POINT <number> ... yes" or "no", the numbers are those of spi_scope.md. "note" is
a claim of the host note, "beyond" is a measurement outside of what the sheet asks. bench.sh runs it.

    spi_ctl_*     the chip is the controller, targets and the flash of the model answer
    spi_tgt_*     the chip is a target, the model plays the wires of a controller
    spi_mem_*     the chip is a small flash. The flash of the model gets the same wires, and both have to answer the same"""

import math

import cocotb
from cocotb.triggers import First, ReadOnly, Timer

from bench_common import MS, NS, US, WRONG, Points, Record, answer, draw, fresh, keep, ps, same, stop, until
from chip import DATA
from core import spi as program
from standards import Wrong, need
import spi_model as model
from spi_model import Flash, Order, Shape, Target

SCK, MOSI, MISO, CS = 0, 1, 2, 3                           # the pins of the host note
TICK = 16.668                                              # ns, the clock that power_up gives the chip


def lane(trace, bit):
    return model.squeeze([(when, value >> bit & 1) for when, value in trace])


def note(shape, hz):
    return f"mode {shape.mode}, {shape.width} bits, {'low' if shape.low else 'high'} bit first, {hz / 1e6:g} MHz"


def content(rng, shape, count):
    full = (1 << shape.width) - 1
    return [rng.choice((0, full, rng.randrange(full + 1), rng.randrange(full + 1), rng.randrange(full + 1), rng.randrange(full + 1))) for _ in range(count)]


# ---- The chip as controller --------------------------------------------------------------------------

def period(hz, shape=None):
    """The rule of the host note, in ps: 8 ticks a bit when CPHA is 0 and the divider is not even, else 4."""
    q = math.ceil(15e6 / hz)
    n = 8 if shape and not shape.mode & 1 and 65536 % q else 4
    return 1e12 / 60e6 * 65536 * n / (16384 * n // q) * TICK / (1e3 / 60)


class Bus:
    """The targets of the model on the wires of the chip, {pin of the select: target}."""

    def __init__(self, dut, targets):
        self.dut, self.targets, self.over = dut, targets, False
        cocotb.start_soon(self.run())

    async def run(self):
        dut = self.dut
        while not self.over:
            dues = [t.due for t in self.targets.values() if t.due is not None]
            wake = [Timer(max(1, round(min(dues)) - ps()), "ps")] if dues else []
            await First(dut.bus.value_change, *wake)
            await ReadOnly()
            now, bus = ps(), int(dut.bus.value)
            await Timer(1, "ps")                            # out of the read only phase
            levels = [t.step(now, bus >> pin & 1, bus & 1, bus >> MOSI & 1) for pin, t in self.targets.items()]
            levels = [v for v in levels if v is not None]
            dut.ext_oe.value = bool(levels) << MISO
            dut.ext_o.value = bool(levels and levels[0]) << MISO


class Controller:
    """The host of the chip as controller, as the host note says it. `asked` are the orders for the judge."""

    def __init__(self, dut, rng, targets):
        self.dut, self.rng, self.targets = dut, rng, targets

    async def open(self):
        self.chip = await fresh(self.dut)
        self.size = await self.chip.load(0, program.controller(selects=(3, 4, 5)))
        await self.chip.run(1)
        await Timer(25, "us")
        self.bus = Bus(self.dut, self.targets)
        self.asked, self.at, self.idle = [], 0, 0
        self.record = Record((self.dut.bus, self.dut.uio_oe), lambda: (int(self.dut.bus.value), int(self.dut.uio_oe.value)))

    async def transfer(self, shape, hz, words, select=0, lead=0, tail=0, idle=0, blocks=None):
        """One select. `words` go out in blocks of these sizes. Gives the words that came back. lead, tail and idle in ns."""
        page = program.config(mode=shape.mode, bits=shape.width, lsb=shape.low, hz=hz, select=select, lead=lead, tail=tail, idle=idle,
                              sck=SCK, mosi=MOSI, miso=MISO, broken=WRONG)  # fmt: skip
        self.at ^= 64                                       # the last one may still be in use for the idle time
        await self.chip.write(DATA, self.at, page)
        # which of two selects the idle time between them belongs to is not said, so the shorter one counts
        self.asked.append(Order(select, list(words), shape, period(hz, shape), lead * NS, tail * NS, min(self.idle, idle) * NS))
        self.idle = idle
        await self.chip.send(0, self.at)
        most = 100 * US + (len(words) * shape.width + 4) * period(hz, shape) * 1.5 + 4 * (lead + tail + idle) * NS + len(words) * 20 * US      # it may pause
        got, sizes = [], list(blocks or [])
        while sum(sizes) < len(words):
            sizes.append(min(224, len(words) - sum(sizes)))
        areas, begin = (128, 576), 0
        await self.chip.write(DATA, areas[0], program.pack(words[: sizes[0]], shape.width, shape.low))
        for k, size in enumerate(sizes):
            area, last = areas[k % 2], k == len(sizes) - 1
            head = area | (0 if last else 0x8000)
            await self.chip.send(0, head)
            await self.chip.send(0, size)
            begin += size
            if not last:                                    # the next block is ready before this one ends, if the host is fast enough
                await self.chip.write(DATA, areas[(k + 1) % 2], program.pack(words[begin : begin + sizes[k + 1]], shape.width, shape.low))
            back = await answer(self.chip, 0, most)
            need(back == head + 2 * size, f"the reply to a block is {back:#x}, {head + 2 * size:#x} is the address after it")
            got += program.unpack(await self.chip.read(DATA, area, 2 * size), shape.width, shape.low)
        return got

    async def end(self):
        """All that the wires did, for the judge. The controller must never drive MISO, and SCK and MOSI always in a select."""
        await Timer(60, "us")
        self.bus.over = True
        trace = self.record.stop()
        self.trace = [(when, bus) for when, (bus, _) in trace]
        for when, (bus, drives) in trace:
            need(not drives >> MISO & 1, f"the chip drives MISO at {when / US:.3f} us")
            need(bus >> CS & 7 == 7 or drives & 3 == 3, f"SCK or MOSI are not driven in a select at {when / US:.3f} us")
        return model.watch(lane(self.trace, SCK), lane(self.trace, MOSI), [lane(self.trace, CS + k) for k in range(3)], self.asked)


class Partner:
    """Three targets. Before each transfer the one that is meant learns the shape. Checks what both sides got."""

    def __init__(self, rng, late):
        self.rng = rng
        self.targets = {CS + k: Target(Shape(0), self.reply, late, rng) for k in range(3)}
        self.shape = Shape(0)

    def reply(self, transfer, word, heard):
        return self.rng.randrange(1 << self.shape.width)

    def ready(self, select, shape):
        self.shape = shape
        self.targets[CS + select].shape = shape

    def check(self, select, words, got):
        target = self.targets[CS + select]
        need(target.heard, "the target was not selected")
        same(model.words_of(target.heard[-1], self.shape), list(words))
        same(got, target.sent[-1][: len(words)])
        errors, target.errors = target.errors, []
        need(not errors, errors and errors[0])


async def order(host, partner, point, text, shape, hz, words, select=0, **options):
    partner.ready(select, shape)
    with point(text):
        got = await host.transfer(shape, hz, words, select, **options)
        await Timer(round(2 * period(hz, shape)) + 20 * US + options.get("tail", 0) * 2 * NS, "ps")       # the last word is replied before the select ends
        partner.check(select, words, got)


def readings(orders, replies, select=0):
    """The decoder `spi` on both wires, for orders of one shape to one target. Point 18."""
    shape = orders[0].shape
    wires = {"clk": SCK, "mosi": MOSI, "miso": MISO, "cs": CS + select, **model.spi_options(shape)}
    text = lambda word: f"{word:0{(shape.width + 3) // 4}X}"
    return [{"stack": [["spi", wires]], "show": f"spi={wire}-data", "expect": [text(word) for part in parts for word in part]}
            for wire, parts in (("mosi", [o.words for o in orders]), ("miso", replies))]


@cocotb.test()
@cocotb.parametrize(mode=[0, 1, 2, 3], late=[0, 6, 20])
async def spi_ctl_modes(dut, mode, late):
    """Points 1, 2, 5 and 9 at the highest clock. MISO comes at any time up to `late` ns after its edge."""
    point, rng = Points(dut), draw(f"ctl modes {mode} {late}")
    for low in (False, True):
        shape = Shape(mode, 8, low)
        partner = Partner(rng, (0, late * NS) if late else 0)
        host = Controller(dut, rng, partner.targets)
        await host.open()
        reel = await keep.start(dut)
        for k in range(8):
            words = content(rng, shape, rng.choice((1, 2, 3, rng.randrange(1, 60))))
            await order(host, partner, point, f"{'5' if low else '1'} {note(shape, 15e6)}, MISO up to {late} ns late, {len(words)} words", shape, 15e6, words)
        with point(f"2 the wires, {note(shape, 15e6)}, MISO up to {late} ns late"):
            await host.end()
        target = partner.targets[CS]
        await stop(dut, reel, "spi controller", readings(host.asked, [sent[: len(o.words)] for sent, o in zip(target.sent, host.asked)]))
    point.end()


@cocotb.test()
@cocotb.parametrize(low=[False, True], case=[0, 1])
async def spi_ctl_words(dut, low, case):
    """Point 4: every width, with random modes, at the highest clock and at others."""
    point, rng = Points(dut), draw(f"ctl words {low} {case}")
    partner = Partner(rng, (0, 20 * NS))
    host = Controller(dut, rng, partner.targets)
    await host.open()
    for width in range(4, 33):
        shape = Shape((width + 2 * case + rng.randrange(2)) % 4, width, low)
        hz = 15e6 if case == 0 else rng.uniform(1e6, 15e6)
        words = content(rng, shape, rng.randrange(1, 24))
        await order(host, partner, point, f"4 {note(shape, hz)}, {len(words)} words", shape, hz, words, select=rng.randrange(3))
    with point(f"2 the wires, words of 4 to 32 bits, {'low' if low else 'high'} bit first"):
        await host.end()
    point.end()


@cocotb.test()
@cocotb.parametrize(mode=[0, 1, 2, 3])
async def spi_ctl_length(dut, mode):
    """Point 3."""
    point, rng = Points(dut), draw(f"ctl length {mode}")
    partner = Partner(rng, (0, 20 * NS))
    host = Controller(dut, rng, partner.targets)
    await host.open()
    shape = Shape(mode, 8, rng.random() < 0.5)
    for count in (1, 2, 3, 4, 5, 127, 128, 255, 256, 257, 1024, 1025, *([5000] if mode in (0, 3) else [2000])):
        words = [rng.randrange(256) for _ in range(count)]
        blocks = [rng.randrange(1, 225) for _ in range(rng.randrange(4))] if count > 1000 else []
        await order(host, partner, point, f"3 {count} bytes in one select, {note(shape, 15e6)}", shape, 15e6, words, blocks=blocks)
    with point(f"2 the wires, selects of up to 5000 bytes, mode {mode}"):
        await host.end()
    point.end()


@cocotb.test()
@cocotb.parametrize(hz=[15e6, 3e6, 400e3])
async def spi_ctl_times(dut, hz):
    """Point 6: from half a period to 10 us and more. How much longer they are is measured."""
    point, rng = Points(dut), draw(f"ctl times {hz}")
    partner = Partner(rng, (0, 20 * NS))
    host = Controller(dut, rng, partner.targets)
    await host.open()
    half = round(period(hz) / 2 / NS)
    for asked in (0, 1000, 10_000, half, 100, 300, 2000, 5000, 20_000, rng.randrange(20_000), rng.randrange(3000)):
        shape = Shape(rng.randrange(4), rng.choice((4, 8, 8, 16, 32)), rng.random() < 0.5)
        for _ in range(2):                                  # two of the same, so that the idle time between them is known
            await order(host, partner, point, f"6 lead, tail and idle of {asked} ns, {note(shape, hz)}", shape, hz, content(rng, shape, 2),
                        lead=asked, tail=asked, idle=asked)  # fmt: skip
    for _ in range(12):
        shape, times = Shape(rng.randrange(4), 8), {key: rng.choice((0, rng.randrange(12_000))) for key in ("lead", "tail", "idle")}
        await order(host, partner, point, f"6 {times}, {note(shape, hz)}", shape, hz, content(rng, shape, 2), **times)
    with point(f"6 the times on the wires at {hz / 1e6:g} MHz"):
        seen = await host.end()
        extra = {"tL": [], "tT": []}
        for transfer, o in zip(seen, host.asked):
            extra["tL"].append((transfer.lead - max(o.lead, o.period / 2)) / NS)
            extra["tT"].append((transfer.trail - max(o.trail, o.period / 2)) / NS)
        idles = [(t.idle / NS, o.idle / NS) for t, o in zip(seen[1:], host.asked[1:])]
        for key, much in extra.items():
            dut._log.info(f"MEASURED {key} at {hz / 1e6:g} MHz is {min(much):.0f} to {max(much):.0f} ns longer than asked")
        dut._log.info(f"MEASURED the shortest tI at {hz / 1e6:g} MHz with this host is {min(idles)[0]:.0f} ns")
    point.end()


@cocotb.test()
@cocotb.parametrize(case=[0, 1, 2])
async def spi_ctl_mixed(dut, case):
    """Points 7 and 8: every transfer with its own target, length, mode, word, order, rate and times, without a load."""
    point, rng = Points(dut), draw(f"ctl mixed {case}")
    partner = Partner(rng, (0, 20 * NS))
    host = Controller(dut, rng, partner.targets)
    await host.open()
    for k in range(50):
        shape = Shape(rng.randrange(4), rng.choice((8, 8, 16, rng.randrange(4, 33))), rng.random() < 0.5)
        hz = rng.choice((15e6, 15e6, 7.5e6, 5e6, 15e6 * 0.01 ** rng.random()))
        words = content(rng, shape, rng.choice((1, 2, 4, rng.randrange(1, 40))))
        times = {key: rng.choice((0, 0, rng.randrange(4000))) for key in ("lead", "tail", "idle")}
        select = rng.randrange(3)
        await order(host, partner, point, f"8 transfer {k} to target {select}, {len(words)} words, {note(shape, hz)}", shape, hz, words, select=select, **times)
    with point("7 the wires, three selects"):
        await host.end()
    point.end()


@cocotb.test()
async def spi_ctl_clocks(dut):
    """Point 9: the clocks that can be set, by the rule of the host note. No clock is faster than asked."""
    point, rng = Points(dut), draw("ctl clocks")
    partner = Partner(rng, (0, 20 * NS))
    host = Controller(dut, rng, partner.targets)
    await host.open()
    asked = [1e3, 10e3, 100e3, 400e3, 1e6, 2e6, 3e6, 3.75e6, 4e6, 5e6, 7.5e6, 10e6, 14.9e6, 15e6, *(15e6 * 0.005 ** rng.random() for _ in range(14))]
    for hz in asked:
        shape = Shape(rng.randrange(4), 8, rng.random() < 0.5)
        words = content(rng, shape, 2 if hz < 5e3 else 5)
        await order(host, partner, point, f"9 {note(shape, hz)}", shape, hz, words)
    with point("9 the wires with every clock"):
        seen, sck = await host.end(), lane(host.trace, SCK)
        real = []
        for transfer, o in zip(seen, host.asked):           # inside of the first word: the clock may rest between two
            edges = [when for when, _ in sck if transfer.start < when < transfer.end][: 2 * o.shape.width - 1]
            real.append(1e12 * (o.shape.width - 1) / (edges[-1] - edges[0]))
        dut._log.info(f"MEASURED clocks as (asked, real) in kHz: {[(round(a / 1e3, 1), round(b / 1e3, 1)) for a, b in zip(asked, real)]}")
        for a, b in zip(asked, real):
            need(b <= a * 1.0002, f"{b:.0f} Hz, asked were {a:.0f}")
    point.end()


@cocotb.test()
async def spi_ctl_note(dut):
    """What the host note says in numbers, and the change of the width inside a select."""
    point, rng = Points(dut), draw("ctl note")
    partner = Partner(rng, (0, 20 * NS))
    host = Controller(dut, rng, partner.targets)
    await host.open()
    with point("note: 135 words of program"):
        same(host.size, 135)
    chip, target = host.chip, partner.targets[CS]
    for first, second in ((8, 16), (16, 8), (8, 32), (5, 12)):
        with point(f"note: words of {first} and then of {second} bits in one select"):
            mode = rng.randrange(4)
            shapes = [Shape(mode, first), Shape(mode, second)]
            words = [content(rng, shape, 3) for shape in shapes]
            back = [content(rng, shape, 3) for shape in shapes]
            bits = [model.bits_of(w, s) for w, s in zip(words, shapes)]
            answers = [model.bits_of(b, s) for b, s in zip(back, shapes)]
            flat = answers[0] + answers[1]
            target.shape, target.answers = Shape(mode, 1), lambda transfer, k, heard: flat[k] if k < len(flat) else 0
            page = program.config(mode=mode, bits=first, hz=15e6, broken=WRONG)
            await chip.write(DATA, 0, page)
            await chip.write(DATA, 64, program.pack(words[0], first))
            await chip.write(DATA, 128, program.pack(words[1], second))
            for word in (0, 64 | 0x8000, 3):
                await chip.send(0, word)
            same(await answer(chip, 0, MS), (64 | 0x8000) + 6)
            await chip.write(DATA, 63, [second - 3])
            for word in (128, 3):
                await chip.send(0, word)
            same(await answer(chip, 0, MS), 134)
            await Timer(20, "us")
            host.asked.append(Order(0, bits[0] + bits[1], Shape(mode, 1), period(15e6)))
            same(target.heard[-1], bits[0] + bits[1])
            same([program.unpack(await chip.read(DATA, a, 6), w) for a, w in ((64, first), (128, second))], back)
    with point("2 the wires, two widths in one select"):
        await host.end()
    point.end()


class FlashHost:
    """The commands of a W25Q through the chip as controller."""

    def __init__(self, host, mode, hz, rng):
        self.host, self.shape, self.hz, self.rng, self.replies = host, Shape(mode), hz, rng, []

    async def call(self, head, read=0):
        words = [*head, *(self.rng.randrange(256) for _ in range(read))]
        got = await self.host.transfer(self.shape, self.hz, words, blocks=[self.rng.randrange(1, 225)] if len(words) > 224 else [])
        self.replies.append(got)
        return got[len(head) :]

    @staticmethod
    def place(command, address):
        return [command, address >> 16 & 255, address >> 8 & 255, address & 255]

    async def ready(self, most):
        end, count = ps() + most, 0
        while (await self.call([0x05], 1))[0] & 1:
            need(ps() < end, "BUSY does not end")
            count += 1
        return count


@cocotb.test()
@cocotb.parametrize(mode=[0, 3], hurry=[40, 1])
async def spi_ctl_flash(dut, mode, hurry):
    """Point 15. With hurry=1 program and erase take the times of the part."""
    point, rng = Points(dut), draw(f"ctl flash {mode} {hurry}")
    flash = Flash(rng=rng, hurry=hurry)
    host = Controller(dut, rng, {CS: flash})
    await host.open()
    chip, reel = FlashHost(host, mode, 15e6, rng), await keep.start(dut) if hurry > 1 else None
    title = f"mode {mode}, {'the times of the part' if hurry == 1 else 'program and erase 40 times faster'}"
    with point(f"15a identity, {title}"):
        same(await chip.call([0x9F], 3), [0xEF, 0x40, 0x14])
        same(await chip.call(chip.place(0x90, 0), 2), [0xEF, 0x13])
    sector = rng.randrange(1, 255) * 4096
    around = {sector + d: [rng.randrange(256) for _ in range(32)] for d in (-32, 0, 1000, 4096 - 32, 4096)}
    for address, values in around.items():
        flash.poke(address, values)
    with point(f"15b write enable and the status, {title}"):
        same(await chip.call([0x05], 1), [0])
        await chip.call([0x06])
        same(await chip.call([0x05], 2), [2, 2])
    with point(f"15c erase of a sector, {title}"):
        await chip.call(chip.place(0x20, sector + rng.randrange(4096)))
        need((await chip.call([0x05], 1))[0] & 1, "the status is not BUSY after the erase")
        count = await chip.ready(2 * flash.SLOWEST["sector"])
        dut._log.info(f"MEASURED the status was read {count} times until the sector was erased")
        need(not flash.ignored, f"the flash refused {flash.ignored}")
        same(flash.peek(sector, 4096), [0xFF] * 4096)
        for d in (-32, 4096):
            same(flash.peek(sector + d, 32), around[sector + d])
            same(await chip.call(chip.place(0x03, sector + d), 32), around[sector + d])
    want = {}
    for size in (256, 1, rng.randrange(2, 256)):
        page = sector + 256 * rng.randrange(1, 14)
        at = page if size == 256 else page + rng.randrange(256 - size)
        values = [rng.randrange(256) for _ in range(size)]
        with point(f"15d program of {size} bytes, {title}"):
            old = flash.peek(at, size)
            await chip.call([0x06])
            await chip.call(chip.place(0x02, at) + values)
            same(flash.log[-1][1:], (0x02, at, size))
            status = (await chip.call([0x05], 1))[0]        # the host reads the reply back first, 3.2 us for each byte. The part takes 800 us
            need(hurry > 1 or size > 100 or status & 1, "the status is not BUSY after the program")
            await chip.ready(2 * flash.SLOWEST["program"])
            same(flash.peek(at, size), [a & b for a, b in zip(old, values)])
            same(await chip.call(chip.place(0x03, at), size), [a & b for a, b in zip(old, values)])
    for address, count in ((sector - 7, 40), (sector + 250, 12), (sector - 100, 1024), (sector + 3900, 1500), (rng.randrange(1 << 20), 1), (rng.randrange(1 << 20), 50)):
        filled = [rng.randrange(256) if flash.peek(address + k, 1) == [0xFF] else flash.peek(address + k, 1)[0] for k in range(count)]
        flash.poke(address, filled)
        with point(f"15e read of {count} bytes, {title}"):
            same(await chip.call(chip.place(0x03, address), count), filled)
        with point(f"15e fast read of {count} bytes, {title}"):
            same(await chip.call([*chip.place(0x0B, address), 0], count), filled)
    with point(f"15 the flash saw no broken time and refused nothing, {title}"):
        need(not flash.errors, flash.errors[:1] and flash.errors[0])
        need(not flash.ignored, f"{flash.ignored[:3]}")
    with point(f"2 the wires with a flash, {title}"):
        await host.end()
    judges = []
    if reel:
        stack = [["spi", {"clk": SCK, "mosi": MOSI, "miso": MISO, "cs": CS, "cpol": mode >> 1, "cpha": mode & 1}], ["spiflash", {"chip": "winbond_w25q80dv"}]]
        judges = [{"stack": stack, "show": "spiflash=commands:fields", "expect": model.printed(host.asked, chip.replies)}]
    await stop(dut, reel, "flash, chip is controller", judges)
    point.end()


# ---- The chip as target ------------------------------------------------------------------------------

class Player:
    """The far end as controller: it plays the orders of the model on P0, P1, P3 and P4, and records MISO of the chip. A second
    target, on P4, drives MISO while it is selected, and then `listen` allows the chip to drive nothing."""

    def __init__(self, dut, rng):
        self.dut, self.rng = dut, rng

    async def fresh(self, mode):
        self.chip = await fresh(self.dut)
        self.levels(mode >> 1, 0, 1, 1)
        self.record = Record((self.dut.uio_out, self.dut.uio_oe), self.miso)

    def miso(self):
        return int(self.dut.uio_out.value) >> MISO & 1 if int(self.dut.uio_oe.value) >> MISO & 1 else None

    def levels(self, sck, mosi, cs, other):
        self.dut.ext_o.value = sck | mosi << MOSI | self.rng.randrange(2) << MISO | cs << CS | other << CS + 1
        self.dut.ext_oe.value = 0b11011 | (not other) << MISO

    async def play(self, orders, late=0, duty=0.5):
        """Gives what the controller took, a list of bits for each order to the chip. Wrong if MISO breaks point 11."""
        wires = model.play(orders, ps() + 100 * NS, 2, late, self.rng, duty)
        self.record.trace = self.record.trace[-1:]
        mine = [wires["sck"], wires["mosi"], *wires["ss"]]
        times = sorted({when for trace in mine for when, _ in trace})
        spots, now = [0] * 4, [trace[0][1] for trace in mine]
        for when in times:
            for k, trace in enumerate(mine):
                while spots[k] < len(trace) and trace[spots[k]][0] <= when:
                    now[k] = trace[spots[k]][1]
                    spots[k] += 1
            await until(when)
            self.levels(*now)
        await until(wires["end"] + 400 * NS)
        self.wires = wires
        trace = [(min(wires["sck"][0][0], self.record.trace[0][0]), self.record.trace[0][1]), *self.record.trace[1:]]
        self.off = max(getattr(self, "off", 0), model.off_after(wires, trace))
        if not any(o.select == 0 for o in orders):
            need([v for _, v in trace] == [None], "MISO is driven while the chip is not selected")
            return []
        return model.listen(wires, trace, orders)


class Generic(Player):
    """The generic target and its host with the two rings. In "packed" a word of the ring has two bytes."""

    SPEED = {"receive": 4e6, "stream": 4e6, "delayed": 4e6, "packed": 4e6, "command": 1.25e6}

    async def open(self, style, mode, low=False):
        self.sick, self.setting = False, (style, mode, low)
        self.style, self.shape, self.step = style, Shape(mode, 8, low), 2 if style == "packed" else 1
        await self.fresh(mode)
        self.size = await self.chip.load(0, program.target(style, cs=CS))
        await self.chip.load(3, program.guard(cs=CS, miso=MISO))
        await self.chip.write(DATA, 0, program.target_config(mode, SCK, MOSI, MISO, CS, broken=WRONG))
        self.count, self.selects, self.ring = 0, 0, []      # words of the ring that were used, and all words that were put in
        self.table = [self.rng.randrange(256) for _ in range(256)]
        if style in ("command", "delayed"):
            await self.chip.write(DATA, 256, program.answers(self.table, low))
        await self.fill(256)
        await self.chip.run(9)
        await Timer(25, "us")

    async def fill(self, count):
        """New random words for the TX ring, in at most two bursts."""
        while count:
            at = len(self.ring) & 255
            size = min(count, 256 - at)
            new = [[self.rng.randrange(256) for _ in range(self.step)] for _ in range(size)]
            self.ring += new
            words = [sum((program.outgoing([b], self.shape.low)[0] >> 8 * k) for k, b in enumerate(group)) for group in new]
            await self.chip.write(DATA, 768 + at, words)
            count -= size

    async def drain(self, first, last):
        """The words of the RX ring with these numbers, as groups of bytes."""
        out = []
        while first < last:
            size = min(last - first, 256 - (first & 255))
            for word in await self.chip.read(DATA, 512 + (first & 255), size):
                out.append(list(program.incoming([word >> 8, word & 255] if self.step == 2 else [word], self.shape.low)))
            first += size
        return out

    def expected(self, words, start):
        """What the chip has to send while it hears these bytes, if the select begins with this word of the ring."""
        sent = [b for group in self.ring[start : start + (len(words) + self.step - 1) // self.step] for b in group][: len(words)]
        place = {"command": 1, "delayed": 2}.get(self.style)
        if place and len(words) > place:
            sent[place] = self.table[words[0]]
        return sent

    async def exchange(self, orders, late=20 * NS):
        """Plays orders that end after whole bytes or, with a width of 1, anywhere. Then it checks both directions and the counts."""
        assert sum(len(o.words) * o.shape.width // 8 // self.step + 1 for o in orders if o.select == 0) < 256, "too much for the ring"
        if self.sick:                                       # after a transfer that went wrong all starts again
            await self.open(*self.setting)
        self.sick = True
        taken = await self.play(orders, late)
        await Timer(5, "us")
        start, count, want, sent = self.count, self.count, [], []
        mine = [o for o in orders if o.select == 0]
        for o, bits in zip(mine, taken):
            whole = o.words if o.shape.width == 8 else model.words_of(o.words, self.shape)
            back = model.words_of([bit if bit is not None else -1 for bit in bits], self.shape) if None not in bits else None
            if self.style == "receive":
                need(set(bits) <= {None}, "MISO is driven, and this style only receives")
            else:
                need(back is not None, f"MISO is not driven for bit {bits.index(None) if None in bits else 0} of {len(bits)}")
                sent.append((back, self.expected(whole + ([] if len(whole) * 8 == len(bits) else [0]), count)[: len(whole)]))
            want.append(whole)
            count += (len(whole) + self.step - 1) // self.step
        for number, (back, right) in enumerate(sent):
            if back != right:
                k = next(k for k, (a, b) in enumerate(zip(back, right)) if a != b)
                raise Wrong(f"in transfer {number} of {len(sent)} the byte {k} of {len(right)} on MISO is {back[k]:#x}, {right[k]:#x} was put in")
        counts = await self.chip.read(DATA, 59, 2)
        same(counts, [count & 0xFFFF, self.selects + len(mine) & 0xFFFF])
        got, at = await self.drain(start, count), 0
        for number, whole in enumerate(want):
            size = (len(whole) + self.step - 1) // self.step
            same([b for group in got[at : at + size] for b in group][: len(whole)], whole)
            at += size
        self.count, self.selects = count, self.selects + len(mine)
        await self.fill(count - start)
        self.sick = False
        return [back for back, _ in sent]

    def order(self, count, hz, lead=1000, tail=0, idle=None, cut=0, select=0):
        """One transfer. `cut`: it ends so many bits before the end of its last byte. tail 0 is half a period. The
        idle time is that of the host note, 4 us for "packed"."""
        idle = idle or (4000 if self.style == "packed" else 2000)
        words = [self.rng.choice((0, 255, *(self.rng.randrange(256) for _ in range(6)))) for _ in range(count)]
        shape = self.shape
        if cut:
            words, shape = model.bits_of(words, shape)[:-cut], shape._replace(width=1)
        return Order(select, words, shape, 1e12 / hz, lead * NS, tail * NS, idle * NS)


@cocotb.test()
@cocotb.parametrize(style=["receive", "stream", "command", "delayed", "packed"], mode=[0, 1, 2, 3])
async def spi_tgt_modes(dut, style, mode):
    """Points 10, 11 and 13 at the clock that the host note names, with its shortest times, in both bit orders."""
    point, rng = Points(dut), draw(f"tgt modes {style} {mode}")
    far, hz = Generic(dut, rng), Generic.SPEED[style]
    number = "13" if style in ("command", "delayed") else "10"
    for low in (False, True):
        await far.open(style, mode, low)
        reel = await keep.start(dut)
        orders, replies = [], []
        for part in range(3):
            some = [far.order(rng.choice((1, 2, 3, 4, rng.randrange(1, 40))), hz) for _ in range(6)]
            with point(f"{number} {style}, mode {mode}, {'low' if low else 'high'} bit first, {hz / 1e6:g} MHz, transfers {6 * part} to {6 * part + 5}"):
                replies += await far.exchange(some)
                orders += some
        dut._log.info(f"MEASURED {style} mode {mode}: MISO was off at most {far.off / NS:.1f} ns after the end of select")
        await stop(dut, reel, f"spi target {style}", readings(orders, replies)[: 2 if replies else 1] if orders else [])
    point.end()


@cocotb.test()
@cocotb.parametrize(style=["receive", "stream", "delayed", "command", "packed"], mode=[0, 3])
async def spi_tgt_long(dut, style, mode):
    """Point 10: more than 1024 bytes in one select, while the host refills and reads each half of the rings. The clock is what
    10 MHz of host port can feed, less than half of that of the ring for a style with two words for each byte."""
    point, rng = Points(dut), draw(f"tgt long {style} {mode}")
    far, hz = Generic(dut, rng), {"receive": 4e6, "packed": 4e6, "command": 1.25e6}.get(style, 2e6)
    await far.open(style, mode)
    count = 1400 if style != "packed" else 2400
    whole = [rng.randrange(256) for _ in range(count)]
    o, got, state = Order(0, whole, far.shape, 1e12 / hz, US), [], {"over": False}

    async def serve():
        done = 0
        while not state["over"] or done < count // far.step:
            over = state["over"]                            # asked before the count is read, not after
            total = (await far.chip.read(DATA, 59))[0]
            ready = total // 128 * 128 if total < count // far.step else total
            if ready > done:
                need(total - done <= 256, f"the host is too slow: {total - done} words wait")
                got.extend(await far.drain(done, ready))
                if style != "receive":
                    await far.fill(ready - done)
                done = ready
            elif over:
                need(total >= count // far.step, f"{total} of {count // far.step} words were counted")
            await Timer(5, "us")

    with point(f"10 {style}, mode {mode}, {count} bytes in one select at {hz / 1e6:g} MHz"):
        host = cocotb.start_soon(serve())
        try:
            bits = (await far.play([o], 20 * NS))[0]
            await Timer(5, "us")
            state["over"] = True
            await host
        finally:
            if not host.done():
                host.cancel()
        same([b for group in got for b in group], whole)
        if style != "receive":
            need(None not in bits, "MISO was not driven all the time")
            same(model.words_of(bits, far.shape), far.expected(whole, 0))
        same(await far.chip.read(DATA, 60), [1])
    point.end()


@cocotb.test()
@cocotb.parametrize(style=["receive", "stream", "command", "delayed", "packed"])
async def spi_tgt_cut(dut, style):
    """Point 12, and 11 with a second target. Between the transfers there are edges of SCK without a select."""
    point, rng = Points(dut), draw(f"tgt cut {style}")
    far, hz = Generic(dut, rng), Generic.SPEED[style]
    for mode in range(4):
        await far.open(style, mode)
        for cut in rng.sample(range(1, 8), 7):
            count = rng.choice((1, 2, 3, rng.randrange(2, 12)))
            with point(f"12 {style}, mode {mode}: a select ends {8 * count - cut} bits after its begin, and the next one is right"):
                await far.exchange([far.order(count, hz, cut=cut), far.order(rng.randrange(1, 9), hz)])
        for _ in range(3):
            with point(f"12 {style}, mode {mode}: edges without a select"):
                loose = Order(None, [rng.randrange(2) for _ in range(rng.randrange(1, 30))], Shape(mode, 1), 1e12 / hz)
                await far.exchange([far.order(2, hz), loose, far.order(rng.randrange(1, 9), hz)])
            with point(f"11 {style}, mode {mode}: a transfer to a second target between two"):
                await far.exchange([far.order(3, hz), far.order(rng.randrange(1, 20), hz, select=1), far.order(rng.randrange(1, 9), hz)])
        with point(f"12 {style}, mode {mode}: a select without an edge"):
            if far.sick:
                await far.open(style, mode)
            far.levels(mode >> 1, 0, 0, 1)
            await Timer(3, "us")
            far.levels(mode >> 1, 0, 1, 1)
            await Timer(4, "us")
            far.selects = (await far.chip.read(DATA, 60))[0]
            await far.exchange([far.order(5, hz)])
    point.end()


@cocotb.test()
@cocotb.parametrize(style=["receive", "stream", "command", "delayed", "packed"], mode=[0, 1, 2, 3])
async def spi_tgt_many(dut, style, mode):
    """Points 10 to 13 at the clock of the host note and just below it, 200 transfers with other phases, some cut. Added after the
    first run: in modes 1 and 3 the first errors came at the next step of the clock."""
    point, rng = Points(dut), draw(f"tgt many {style} {mode}")
    far, named = Generic(dut, rng), Generic.SPEED[style]
    await far.open(style, mode)
    for hz in (named, 0.99 * named, 0.96 * named, rng.uniform(0.85, 1) * named, rng.uniform(0.5, 1) * named):
        with point(f"10 {style}, mode {mode}, 40 transfers at {hz / 1e3:.0f} kHz"):
            for _ in range(5):
                await far.exchange([far.order(rng.randrange(1, 20), hz, cut=rng.choice((0, 0, 0, rng.randrange(1, 8)))) for _ in range(8)])
    point.end()


async def highest(far, dut, attempt, rates):
    """The last rate before the first one that fails."""
    good = None
    for hz in rates:
        try:
            for _ in range(3):
                await attempt(hz)
        except (Wrong, AssertionError) as why:
            return good, hz, str(why)[:120]
        good = hz
    return good, None, ""


@cocotb.test()
@cocotb.parametrize(style=["receive", "stream", "command", "delayed", "packed"])
async def spi_tgt_limits(dut, style):
    """Point 14: the highest clock, and the shortest lead and idle time, in every mode."""
    point, rng = Points(dut), draw(f"tgt limits {style}")
    far, named = Generic(dut, rng), Generic.SPEED[style]
    rates = [k * 125e3 for k in range(6, 25)] if style == "command" else [k * 500e3 for k in range(4, 31)]
    for mode in range(4):
        await far.open(style, mode)

        async def fast(hz):
            await far.exchange([far.order(rng.randrange(1, 20), hz) for _ in range(8)], late=min(20 * NS, 0.1e12 / hz))

        good, bad, why = await highest(far, dut, fast, rates)
        dut._log.info(f"MEASURED {style} mode {mode}: right up to {(good or 0) / 1e3:.0f} kHz, the first errors at {(bad or 0) / 1e3:.0f} kHz: {why}")
        with point(f"14 {style}, mode {mode}: the clock of the host note, {named / 1e6:g} MHz, is inside of the limit"):
            need((good or 0) >= named, f"right only up to {(good or 0) / 1e3:.0f} kHz")
        for what, longest in (("lead", 1000), ("idle", 4000 if style == "packed" else 2000)):
            for hz in (1e6, named):
                least = None
                await far.open(style, mode)
                for ns in range(longest, 0, -100):
                    try:
                        await far.exchange([far.order(rng.randrange(1, 9), hz, **{what: ns}) for _ in range(12)])
                    except (Wrong, AssertionError):
                        break
                    least = ns
                    if (ns - 100) * NS < 0.5e12 / hz:       # the bus never has less than half a period
                        break
                dut._log.info(f"MEASURED {style} mode {mode}: the shortest {what} at {hz / 1e3:.0f} kHz is {least} ns")
                with point(f"14 {style}, mode {mode}: {what} of {longest} ns at {hz / 1e3:.0f} kHz"):
                    need(least is not None, "it is not enough")
    point.end()


# ---- The chip as a small flash -----------------------------------------------------------------------

class Memory(Player):
    """The image of a W25Q in the chip, and the flash of the model with 512 bytes on the same wires."""

    HZ = 500e3

    async def open(self, mode, identity=(0xEF, 0x40, 0x14, 0x13)):
        self.mode, self.shape = mode, Shape(mode)
        await self.fresh(mode)
        chip = self.chip
        self.size = [await chip.load(0, program.flash(cs=CS, flag=0)), await chip.load(1, program.worker(flag=0)), await chip.load(3, program.guard())]
        await chip.write(DATA, 0, program.flash_config(mode=mode, jedec=bytes(identity[:3]), ident=bytes((identity[0], identity[3])), broken=WRONG))
        start = [self.rng.randrange(256) for _ in range(512)]
        await chip.write(DATA, 512, start)
        self.model = Flash(size=512, identity=identity, late=0, rng=self.rng, pace=True, strict=False)
        self.model.poke(0, start)
        await chip.run(11)
        await Timer(25, "us")
        self.asked, self.replies, self.during = [], [], set()

    async def call(self, head, read=0, cut=0, hz=None, lead=2000, tail=1000, idle=2000):
        """One command. Every bit that the model drives has to be the same. Gives the bytes after `head`, None where nobody drove."""
        words, shape = [*head, *(self.rng.randrange(256) for _ in range(read))], self.shape
        if cut:
            words, shape = model.bits_of(words, shape)[:-cut], Shape(self.mode, 1)
        o = Order(0, words, shape, 1e12 / (hz or self.HZ), lead * NS, tail * NS, idle * NS)
        bits = (await self.play([o], 20 * NS))[0]
        right = model.listen(self.wires, model.meet(self.model, self.wires), [o])[0]
        for k, (a, b) in enumerate(zip(bits, right)):
            need(b is None or a == b, f"bit {k % 8} of byte {k // 8} after {[hex(b) for b in head[:5]]} is {a}, the part gives {b}")
        whole = [None if None in bits[k : k + 8] else model.words_of(bits[k : k + 8], Shape(0))[0] for k in range(0, len(bits) // 8 * 8, 8)]
        self.bits = bits
        if not cut:
            self.asked.append(o)
            self.replies.append(whole)
        return whole[len(head) :]

    def quiet(self, after=8):
        """Point 16 g: nobody drives after the command byte."""
        need(set(self.bits[after:]) <= {None}, f"MISO is driven, from bit {next((k for k, b in enumerate(self.bits) if k >= after and b is not None), 0)} on")

    async def status(self):
        """05h without the model."""
        o = Order(0, [0x05, 0], self.shape, 1e12 / self.HZ, 2 * US, US, 2 * US)
        return model.words_of([b or 0 for b in (await self.play([o], 20 * NS))[0]], Shape(0))[1]

    async def finish(self):
        """Asks the status until BUSY is 0. The model ends its work then too."""
        begin = ps()
        first = True
        while True:
            status = await self.status()
            if not status & 1:
                need(status == 0, f"the status is {status} after the work, WEL has to be 0")
                break
            self.during.add(status)
            first = False
            need(ps() - begin < 20 * MS, "BUSY does not end in 20 ms")
        need(not first, "BUSY was never seen")
        self.model.finish()
        return ps() - begin

    async def compare(self):
        """16 f: the host finds what was written."""
        got = [word & 255 for word in await self.chip.read(DATA, 512, 512)]
        same(got, self.model.peek(0, 512))

    async def tape(self):
        self.asked, self.replies = [], []
        return await keep.start(self.dut)

    async def judge(self, reel):
        wires = {"clk": SCK, "mosi": MOSI, "miso": MISO, "cs": CS, "cpol": self.mode >> 1, "cpha": self.mode & 1}
        lines = model.printed(self.asked, self.replies)
        await stop(self.dut, reel, "flash, chip is the memory",
                   [{"stack": [["spi", wires], ["spiflash", {"chip": "winbond_w25q80dv"}]], "show": "spiflash=commands:fields", "expect": lines}])  # fmt: skip


def place(command, address):
    return [command, address >> 16 & 255, address >> 8 & 255, address & 255]


@cocotb.test()
@cocotb.parametrize(mode=[0, 3])
async def spi_mem_read(dut, mode):
    """Points 16 a, b, f and g."""
    point, rng = Points(dut), draw(f"mem read {mode}")
    memory = Memory(dut, rng)
    for identity in ((0xEF, 0x40, 0x14, 0x13), tuple(rng.randrange(256) for _ in range(4))):
        await memory.open(mode, identity)
        reel = await memory.tape()
        with point(f"16a mode {mode}, 9Fh with identity {bytes(identity).hex()}"):
            same(await memory.call([0x9F], 3), list(identity[:3]))
        for address in (0, 1):
            pair = [identity[0], identity[3]] if not address else [identity[3], identity[0]]
            with point(f"16a mode {mode}, 90h with address {address}"):
                same(await memory.call(place(0x90, address), 2), pair)
        with point(f"16a mode {mode}, 05h for 20 bytes"):
            same(await memory.call([0x05], 20), [0] * 20)
        await memory.judge(reel)
        for address in (0, 1):
            pair = [identity[0], identity[3]] if not address else [identity[3], identity[0]]
            with point(f"16a mode {mode}, 90h with address {address} goes on (WB 8.5.23)"):
                same(await memory.call(place(0x90, address), 6), pair * 3)
    reel = await memory.tape()
    for address, count in ((0, 16), (511, 3), (rng.randrange(1 << 24), 20), (rng.randrange(512), 1), (rng.randrange(1 << 24), 1), (500, 40), (rng.randrange(512), 700)):
        for command in (0x03, 0x0B):
            with point(f"16b mode {mode}, {command:02X}h, {count} bytes from {address:#x}"):
                await memory.call(place(command, address) + [0] * (command == 0x0B), count)
    await memory.judge(reel)
    with point(f"16f mode {mode}, new data from the host"):
        for _ in range(4):
            at, new = rng.randrange(500), [rng.randrange(256) for _ in range(12)]
            await memory.chip.write(DATA, 512 + at, new)
            memory.model.poke(at, new)
            same(await memory.call(place(0x03, at), 12), new)
    for command in (0x00, 0xFF, 0x9E, 0x75, 0x5A, 0xB7, rng.choice([c for c in range(256) if c not in (0x9F, 0x90, 5, 3, 0xB, 6, 4, 2, 0x20, 0x35, 0xAB, 0xC7, 0x60, 0x52, 0xD8)])):
        with point(f"16g mode {mode}, the unknown command {command:02X}h"):
            await memory.call([command], 6)
            memory.quiet()
            same(await memory.call([0x05], 1), [0])
        with point(f"16g mode {mode}, MISO during the byte of the unknown command {command:02X}h"):
            await memory.call([command], 6)
            memory.quiet(0)
    with point(f"16g mode {mode}, nothing changed"):
        await memory.compare()
    dut._log.info(f"MEASURED the memory in mode {mode}: MISO was off at most {memory.off / NS:.1f} ns after the end of select")
    point.end()


@cocotb.test()
@cocotb.parametrize(mode=[0, 3])
async def spi_mem_write(dut, mode):
    """Points 16 c, d and f."""
    point, rng = Points(dut), draw(f"mem write {mode}")
    memory = Memory(dut, rng)
    await memory.open(mode)
    reel = await memory.tape()
    with point(f"16c mode {mode}, 06h and 04h"):
        for command, status in ((6, 2), (6, 2), (4, 0), (4, 0), (6, 2), (4, 0)):
            await memory.call([command])
            same(await memory.call([0x05], 2), [status] * 2)
    with point(f"16c mode {mode}, 02h and 20h without WEL"):
        for head in (place(0x02, 5) + [0, 0], place(0x20, 0)):
            await memory.call(head)
            same(await memory.call([0x05], 1), [0])
        await memory.compare()
    longest = 0
    for at, size in ((0, 256), (256, 1), (rng.randrange(512), 1), (rng.randrange(256) + 100, 40), (250, 10), (rng.randrange(1 << 24) | 0xF8, 20),
                     (rng.randrange(512), rng.randrange(1, 257)), (300, 256)):  # fmt: skip
        with point(f"16d mode {mode}, program of {size} bytes from {at:#x}"):
            await memory.call([0x06])
            await memory.call(place(0x02, at) + [rng.randrange(256) for _ in range(size)])
            longest = max(longest, await memory.finish())
            await memory.compare()
            await memory.call(place(0x03, at & 0x1FF), 12)
    await memory.judge(reel)
    with point(f"16d mode {mode}, program of 300 bytes: the last 256 count"):
        await memory.call([0x06])
        await memory.call(place(0x02, 256 + 30) + [rng.randrange(256) for _ in range(300)])
        await memory.finish()
        await memory.compare()
    for cut in rng.sample(range(1, 8), 4):
        with point(f"16d mode {mode}, a program that ends {cut} bits before the end of a byte does nothing"):
            await memory.call([0x06])
            await memory.call(place(0x02, 40) + [0] * rng.randrange(1, 9), cut=cut)
            need(not await memory.status() & 1, "the chip is BUSY")
            await Timer(300, "us")
            await memory.compare()
            await memory.call([0x04])
    for why, head, cut in (("an erase that ends in a byte", place(0x20, 0), 3), ("an erase with a byte more (WB 8.5.15)", place(0x20, 0) + [0], 0),
                           ("a program without data", place(0x02, 0), 0), ("an erase with half an address", place(0x20, 0)[:3], 0),
                           ("half a command", [0x9F], 4)):  # fmt: skip
        with point(f"16d mode {mode}, {why} does nothing"):
            await memory.call([0x06])
            await memory.call(head, cut=cut)
            need(not await memory.status() & 1, "the chip is BUSY")
            await Timer(300, "us")
            await memory.compare()
            await memory.call([0x04])
    for _ in range(2):
        with point(f"16d mode {mode}, erase"):
            await memory.call([0x06])
            await memory.call(place(0x20, rng.randrange(1 << 24)))
            longest = max(longest, await memory.finish())
            same(memory.model.peek(0, 512), [0xFF] * 512)
            await memory.compare()
            await memory.call([0x06])
            await memory.call(place(0x02, rng.randrange(256)) + [rng.randrange(256) for _ in range(100)])
            await memory.finish()
            await memory.compare()
    with point(f"16 mode {mode}, WEL stays 1 until the work is done (WB 8.5.13)"):
        same(sorted(memory.during), [3])
    dut._log.info(f"MEASURED the longest BUSY in mode {mode} is about {longest / US:.0f} us")
    point.end()


@cocotb.test()
@cocotb.parametrize(mode=[0, 3])
async def spi_mem_busy(dut, mode):
    """Point 16 e, and 05h that goes on while the work ends (16 a)."""
    point, rng = Points(dut), draw(f"mem busy {mode}")
    memory = Memory(dut, rng)
    await memory.open(mode)

    async def work():
        await memory.call([0x06])
        await memory.call(place(0x02, rng.randrange(512)) + [rng.randrange(256) for _ in range(rng.randrange(1, 60))])

    for head, read in (([0x06], 0), ([0x04], 0), ([0x9F], 3), (place(0x03, 7), 2), (place(0x90, 0), 2), (place(0x02, 100) + [0], 0), (place(0x20, 0), 0),
                       (place(0x0B, 9) + [0], 1), ([0xB5], 2)):  # fmt: skip
        with point(f"16e mode {mode}, {head[0]:02X}h while BUSY does nothing"):
            await work()
            await memory.call(head, read)
            memory.quiet()
            await memory.finish()
            await memory.compare()
            same(await memory.call([0x05], 1), [0])
    for _ in range(3):
        with point(f"16a mode {mode}, 05h follows BUSY"):
            await work()
            o = Order(0, [0x05, *(rng.randrange(256) for _ in range(40))], memory.shape, 2 * US, 2 * US, US, 2 * US)
            seen = model.words_of([b or 0 for b in (await memory.play([o], 20 * NS))[0]], Shape(0))[1:]
            need(seen[0] & 1 and seen[-1] == 0, f"the status went {seen}")
            same(seen, sorted(seen, reverse=True))
            need(len(set(seen)) == 2, f"the status went {seen}")
            memory.model.finish()
            await memory.compare()
    point.end()


@cocotb.test()
@cocotb.parametrize(mode=[0, 3], case=[0, 1])
async def spi_mem_random(dut, mode, case):
    """All of point 16 in random order, against the model."""
    point, rng = Points(dut), draw(f"mem random {mode} {case}")
    memory = Memory(dut, rng)
    await memory.open(mode)
    reel = await memory.tape()
    for turn in range(40):
        kind, at = rng.choice(("read", "read", "fast", "write", "write", "erase", "enable", "disable", "id", "status", "raw")), rng.randrange(1 << 24)
        with point(f"16 mode {mode}, random {case} step {turn}: {kind}"):
            if kind in ("read", "fast"):
                await memory.call(place(0x03 if kind == "read" else 0x0B, at) + [0] * (kind == "fast"), rng.randrange(1, 40))
            elif kind in ("write", "erase"):
                if rng.random() < 0.8:
                    await memory.call([0x06])
                enabled = memory.model.wel
                await memory.call(place(0x02, at) + [rng.randrange(256) for _ in range(rng.randrange(1, 40))] if kind == "write" else place(0x20, at))
                if enabled:
                    await memory.finish()
                await memory.compare()
            elif kind == "raw":
                await memory.call([rng.choice((0x01, 0x11, 0xA5, 0xFF))], rng.randrange(4))
                memory.quiet()
            else:
                await memory.call([{"enable": 0x06, "disable": 0x04, "id": 0x9F, "status": 0x05}[kind]], {"id": 3, "status": 2}.get(kind, 0))
    await memory.judge(reel)
    point.end()


@cocotb.test()
@cocotb.parametrize(mode=[0, 3])
async def spi_mem_limits(dut, mode):
    """Point 17: the highest clock of each command, then the shortest lead and idle at 500 kHz, down to half a period."""
    point, rng = Points(dut), draw(f"mem limits {mode}")
    memory = Memory(dut, rng)
    slow, quick = [k * 125e3 for k in range(4, 21)], [k * 500e3 for k in range(1, 25)]
    for title, head, read, rates in (("9Fh", [0x9F], 3, slow), ("90h", place(0x90, 0), 2, slow), ("05h", [0x05], 3, slow), ("03h", None, 12, slow), ("0Bh", None, 12, quick)):
        await memory.open(mode)

        async def fast(hz):
            for _ in range(4):
                at = rng.randrange(1 << 24)
                await memory.call(head or place(int(title[:2], 16), at) + [0] * (title == "0Bh"), read, hz=hz)

        good, bad, why = await highest(memory, dut, fast, rates)
        dut._log.info(f"MEASURED {title} in mode {mode}: right up to {(good or 0) / 1e3:.0f} kHz, the first errors at {(bad or 0) / 1e3:.0f} kHz: {why}")
        with point(f"17 {title} in mode {mode} at the 500 kHz of the host note"):
            need(good, why)
    for what, longest in (("lead", 2000), ("idle", 2000)):
        await memory.open(mode)
        least = None
        for ns in range(longest, 999, -100):
            try:
                for _ in range(4):
                    await memory.call(place(0x03, rng.randrange(1 << 24)), 3, **{what: ns})
                    await memory.call([0x9F], 3, **{what: ns})
            except (Wrong, AssertionError):
                break
            least = ns
        dut._log.info(f"MEASURED the memory in mode {mode}: the shortest {what} at 500 kHz is {least} ns, half a period is 1000")
        with point(f"17 {what} of {longest} ns at 500 kHz in mode {mode}"):
            need(least, "it is not enough")
    point.end()


# ---- Short versions for the gates --------------------------------------------------------------------

@cocotb.test()
async def spi_gates_ctl(dut):
    point, rng = Points(dut), draw("gates ctl")
    partner = Partner(rng, (0, 20 * NS))
    host = Controller(dut, rng, partner.targets)
    await host.open()
    for k, shape in enumerate((Shape(0), Shape(1, 8, True), Shape(2, 13), Shape(3, 32))):
        await order(host, partner, point, f"8 {note(shape, 15e6)}", shape, 15e6 if k != 2 else 5e6, content(rng, shape, 5), select=k % 3)
    with point("2 the wires"):
        await host.end()
    point.end()


@cocotb.test()
@cocotb.parametrize(style=["stream", "command", "packed"])
async def spi_gates_tgt(dut, style):
    point, rng = Points(dut), draw(f"gates tgt {style}")
    far, hz = Generic(dut, rng), Generic.SPEED[style]
    mode = rng.randrange(4)
    await far.open(style, mode)
    with point(f"10 {style}, mode {mode}"):
        await far.exchange([far.order(count, hz) for count in (1, 2, 3, 9)])
    with point(f"12 {style}, mode {mode}: a select ends in a byte"):
        await far.exchange([far.order(3, hz, cut=3), far.order(4, hz, idle=4000)])
    point.end()


@cocotb.test()
async def spi_gates_mem(dut):
    point, rng = Points(dut), draw("gates mem")
    memory, mode = Memory(dut, rng), rng.choice((0, 3))
    await memory.open(mode)
    with point(f"16a mode {mode}, 9Fh"):
        same(await memory.call([0x9F], 3), [0xEF, 0x40, 0x14])
    with point(f"16a mode {mode}, 90h goes on (WB 8.5.23)"):
        same(await memory.call(place(0x90, 1), 5), [0x13, 0xEF, 0x13, 0xEF, 0x13])
    with point(f"16b mode {mode}, 03h and 0Bh"):
        await memory.call(place(0x03, 510), 4)
        await memory.call(place(0x0B, 100) + [0], 3)
    with point(f"16d mode {mode}, program"):
        await memory.call([0x06])
        await memory.call(place(0x02, 254) + [rng.randrange(256) for _ in range(4)])
        await memory.finish()
        await memory.compare()
    with point(f"16 mode {mode}, WEL stays 1 until the work is done (WB 8.5.13)"):
        same(sorted(memory.during), [3])
    point.end()
