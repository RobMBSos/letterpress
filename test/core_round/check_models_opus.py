# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The models of UART, SPI and 10BASE-T must accept right signals up to the edge of the tolerance and refuse wrong ones.

    python3 test/core_round/check_models_opus.py            a minute, no simulator

The class Sigrok gives the same signals to the decoders of the sigrok project, which are not ours. It needs the docker image
letterpress-sigrok (tools/sigrok.Dockerfile) and says "skipped" without it. A signal that a decoder reads wrong although it is right
is kept there under the name test_fault_..., with what the decoder says about it."""

import random
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spi_model as spi
import standards
import tenbase_model as eth
import uart_model as uart
from spi_model import MS, NS, US, Flash, Order, Shape, Target
from standards import Wrong
from uart_model import Format, Item

TICK = 1e12 / 60e6                                         # the chip can only place an edge on a clock of 60 MHz
N81 = Format(8, "none", 1)


def grid(trace):
    """The same signal with every edge on the next clock of the chip."""
    return [(round(round(ps / TICK) * TICK), level) for ps, level in trace]


class Case(unittest.TestCase):
    def refuse(self, text, call, *args, **options):
        with self.assertRaisesRegex(Wrong, text):
            call(*args, **options)

    def told(self, text, device):
        self.assertTrue(any(re.search(text, error) for error in device.errors), f"{text!r} is not in {device.errors}")


# ---- UART --------------------------------------------------------------------------------------------

def some(rng, form, count, gap=0.0):
    return [Item("byte", rng.randrange(1 << form.bits), rng.choice((0, 0, rng.uniform(0, 9))) if gap else 0) for _ in range(count)]


def hurt(rng, form, count):
    """Good bytes with all damages between them, and after each the silence of point 7."""
    items = []
    for item in some(rng, form, count):
        items.append(item)
        kind = rng.choice(("byte", "parity", "framing", "break", "glitch"))
        value = rng.randrange(1, 1 << form.bits)
        if kind == "parity" and form.parity != "none":
            items.append(Item(kind, value))
        elif kind == "framing":
            items.append(Item(kind, value, 2))
        elif kind == "break":
            items.append(Item(kind, uart.before(form) + rng.uniform(2, 40), 1))
        elif kind == "glitch":
            items[-1] = items[-1]._replace(gap=1)
            items.append(Item(kind, rng.uniform(0.02, 0.25), 1))
    return items


class Uart(Case):
    def test_by_hand(self):
        """0x4B, seven bits and even parity, written out by hand: start, 1 1 0 1 0 0 1, four ones so 0, stop."""
        trace = uart.wave(Format(7, "even", 1), 1e6, [Item("byte", 0x4B)], rest=1)
        self.assertEqual(trace, [(0, 1), *((k * US, level) for k, level in ((1, 0), (2, 1), (4, 0), (5, 1), (6, 0), (8, 1), (9, 0), (10, 1)))])
        for parity, bit in (("odd", 1), ("mark", 1), ("space", 0)):
            self.assertEqual(uart.levels(Format(7, parity, 1), 0x4B), [0, 1, 1, 0, 1, 0, 0, 1, bit])

    def test_good(self):
        rng = random.Random(1)
        for form in uart.FORMS:
            items = some(rng, form, 40)
            for baud in (300, 115_200, 3_000_000, 5_000_000):
                got = uart.read(grid(uart.wave(form, baud, items)), form, baud)
                self.assertEqual([frame.value for frame in got], [item.value for item in items])
            self.assertLess(max(map(abs, uart.gaps(got, baud))), 0.1)
            for error in (0.0095, -0.0095):
                self.assertEqual(len(uart.read(uart.wave(form, 1e6, items, error), form, 1e6)), 40)

    def test_silence_is_no_rate(self):
        """0.26 bit of silence after each frame is no slow rate, but slow bits are, and so are fast ones, and frames without edges prove
        nothing."""
        rng, bit = random.Random(5), 2 * US

        def spaced(values, silence, error=0.0):
            trace, at = [(0, 1)], 4 * US
            for value in values:
                one = uart.wave(N81, 5e5, [Item("byte", value)], error, start=at, rest=0)
                trace += one[1:] if one[0][0] < at + 1 and one[0][1] else one
                at += (10 / (1 + error) + silence) * bit
            return [(round(ps), level) for ps, level in trace]

        values = [rng.randrange(256) for _ in range(60)]
        for clock in (False, True):
            trace = spaced(values, 0.26)
            got = uart.read(grid(trace) if clock else trace, N81, 5e5)
            self.assertEqual([frame.value for frame in got], values)
            self.assertAlmostEqual(uart.speed(got, 5e5) / 5e5, 1, 2)
            self.assertAlmostEqual(max(uart.gaps(got, 5e5)), 0.26, 1)
        for error in (0.013, -0.013):
            for silence in (0, 0.1, 0.26):
                self.refuse("too long|the rate|early|edge", uart.read, spaced(values, silence, error), N81, 5e5)
                frames = [uart.Frame(round(k * (10 / (1 + error) + silence) * bit), "byte", 0x55, 10,
                                     tuple((j * bit, j * bit * (1 / (1 + error) - 1)) for j in range(1, 10))) for k in range(30)]  # fmt: skip
                if silence < 0.2 if error < 0 else not silence:            # more than that is no row of frames
                    self.refuse("too long|the rate", uart.speed, frames, 5e5)
        self.refuse("the rate", uart.read, spaced([255] * 60, 0.26), N81, 5e5)

    def test_break_is_read(self):
        items = [Item("byte", 0x55), Item("break", 11, 1), Item("byte", 0), Item("break", 200, 1), Item("byte", 0xFF)]
        got = uart.read(uart.wave(N81, 1e6, items), N81, 1e6)
        self.assertEqual([(frame.kind, frame.value) for frame in got], uart.told(items))
        self.assertAlmostEqual(got[3].bits, 200, 3)

    def test_heard(self):
        """The receiver of the application note is right at both ends of the tolerance, for each phase of its clock."""
        rng = random.Random(2)
        for form in uart.FORMS:
            limit = uart.tolerance(form)
            for error in (limit, -limit, 0):
                items = hurt(rng, form, 25)
                for phase in (0, 0.37, 0.999):
                    self.assertEqual(uart.hear(uart.wave(form, 1e6, items, error), form, 1e6, phase), uart.told(items), (form, error))
        self.assertEqual([round(100 * uart.tolerance(Format(b, p, 1)), 1) for b, p in ((5, "none"), (7, "none"), (8, "none"), (8, "odd"), (9, "odd"))],
                         [4.8, 3.7, 3.3, 3.0, 2.7])  # fmt: skip

    def test_true_limit(self):
        """Half a bit at the stop bit is the end for any receiver. Bytes back to back, the far end too slow or too fast."""
        rng = random.Random(3)
        items = some(rng, N81, 200)
        for error in (0.5 / 9.5 + 0.012, -0.5 / 9.5 - 0.012):
            self.assertNotEqual(uart.hear(uart.wave(N81, 1e6, items, error), N81, 1e6), uart.told(items))

    def test_refused(self):
        rng = random.Random(4)
        items = some(rng, N81, 60)
        for error, text in ((0.02, "off|too early|edge"), (-0.02, "off|edge"), (0.2, "edge|early|stop|parity|off"), (-0.5, "edge|early|stop|break")):
            self.refuse(text, uart.read, uart.wave(N81, 1e6, items, error), N81, 1e6)
        self.refuse("low stop bit", uart.read, uart.wave(N81, 1e6, [Item("framing", 5, 3)]), N81, 1e6)
        even = Format(8, "even", 1)
        self.refuse("wrong parity", uart.read, uart.wave(even, 1e6, [Item("parity", 5, 3)]), even, 1e6)
        self.refuse("wrong parity", uart.read, uart.wave(even, 1e6, some(rng, even, 9)), even._replace(parity="odd"), 1e6)
        for stop in (1.5, 2):
            self.refuse("too early", uart.read, uart.wave(N81, 1e6, items), N81._replace(stop=stop), 1e6)
        self.refuse("an edge 0.04", uart.read, uart.wave(N81, 1e6, [Item("glitch", 0.04, 20)]), N81, 1e6)
        self.refuse("less than a frame", uart.read, [(0, 1), (US, 0), (round(11.5 * US), 1)], N81, 1e6)
        self.refuse("stays low", uart.read, [(0, 1), (US, 0)], N81, 1e6)
        self.refuse("not high", uart.read, [(0, 0), (US, 1)], N81, 1e6)
        self.refuse("inside the last stop", uart.read, uart.wave(N81, 1e6, [Item("byte", 0)]), N81, 1e6, until=11 * US)
        trace = uart.wave(N81, 1e6, [Item("byte", 0x55)] * 9)
        trace[20] = (trace[20][0] + 0.2 * US, trace[20][1])
        self.refuse("an edge", uart.read, trace, N81, 1e6)

    def test_flow(self):
        """CTS# goes high in the middle of a frame. The Talker ends it, sends `extra` more, waits, and goes on."""
        for extra in (0, 1):
            talker, cts, trace, ps = uart.Talker(N81, 1e6, some(random.Random(5), N81, 8), extra=extra), [(0, 0), (25 * US, 1), (90 * US, 0)], [(0, 1)], 0
            while not talker.done or talker.due:
                trace.append((ps, talker.step(ps, uart.level(cts, ps))))
                ps = min([p for p, _ in cts if p > ps] + ([talker.due] if talker.due else []), default=None)
            frames = uart.read(uart.squeeze(trace), N81, 1e6)
            self.assertEqual([round(frame.ps / US) for frame in frames], [0, 10, 20] + [30] * extra + [90 + 10 * k for k in range(5 - extra)])
            if extra:
                self.refuse("after CTS", uart.obeys, frames, cts, N81, 1e6)
            else:
                uart.obeys(frames, cts, N81, 1e6)
        uart.obeys(frames[:1], [(0, 0), (uart.CLOCK, 1)], N81, 1e6)


# ---- SPI ---------------------------------------------------------------------------------------------

def orders_for(rng, count, period=100 * NS, widths=(8,), selects=(0,), low=(False, True), modes=(0, 1, 2, 3), most=12):
    out = []
    for _ in range(count):
        shape = Shape(rng.choice(modes), rng.choice(widths), rng.choice(low))
        words = [rng.randrange(1 << shape.width) for _ in range(rng.randrange(1, most))]
        out.append(Order(rng.choice(selects), words, shape, period, *(rng.choice((0, rng.uniform(50, 900) * NS)) for _ in range(3))))
    return out


class Spi(Case):
    def test_by_hand(self):
        """Mode 1 and mode 2 with the bits 1 0, written out by hand from BG 4.4."""
        one = spi.play([Order(0, [2], Shape(1, 2), 100)], rest=0)
        self.assertEqual(one["ss"], [[(0, 1), (50, 0), (300, 1)]])
        self.assertEqual(one["sck"], [(0, 0), (100, 1), (150, 0), (200, 1), (250, 0)])
        two = spi.play([Order(0, [2], Shape(2, 2), 100)], rest=0)
        self.assertEqual(two["sck"], [(0, 1), (100, 0), (150, 1), (200, 0), (250, 1)])
        self.assertEqual(two["mosi"][:3], [(0, 0), (50, 1), (150, 0)])

    def watch(self, orders, wires):
        return spi.watch(wires["sck"], wires["mosi"], wires["ss"], orders)

    def test_controller(self):
        rng = random.Random(6)
        for period in (100 * NS, 200 * NS, 2 * US):
            orders = orders_for(rng, 60, period, range(4, 33), (0, 1, 2))
            for duty, late in ((0.5, 0), (0.41, 0.08), (0.59, 0.08)):
                wires = spi.play(orders, count=3, duty=duty, late=late * period, rng=rng)
                got = self.watch(orders, wires)
                self.assertEqual([list(t.words) for t in got], [order.words for order in orders])
        long = [Order(0, [rng.randrange(256) for _ in range(5000)], Shape(3), 100 * NS)]
        self.assertAlmostEqual(self.watch(long, spi.play(long))[0].period, 100 * NS, 3)

    def test_controller_refused(self):
        orders = [Order(k % 2, [0x5A, 0xC3, 0x0F], Shape(k % 4), 100 * NS, 200 * NS, 300 * NS, 400 * NS) for k in range(6)]
        wires = spi.play(orders)

        def wrong(text, change=None, asked=orders):
            hurt = {"sck": list(wires["sck"]), "mosi": list(wires["mosi"]), "ss": [list(trace) for trace in wires["ss"]]}
            if change:
                change(hurt)
            self.refuse(text, self.watch, asked, hurt)

        for name, text in (("lead", "tL"), ("trail", "tT"), ("idle", "tI")):
            wrong(text, asked=[orders[0], orders[1]._replace(**{name: 500 * NS}), *orders[2:]])
        wrong("words of 9", asked=[orders[0]._replace(shape=Shape(0, 9))] + orders[1:])
        wrong("wrong words", asked=[orders[0]._replace(shape=Shape(0, 8, True), words=[0x5A, 0xC3, 0xF1])] + orders[1:])
        wrong("SCK is not 1", asked=[orders[0]._replace(shape=Shape(2))] + orders[1:])
        wrong("MOSI changes", asked=[orders[0]._replace(shape=Shape(1))] + orders[1:])
        wrong("selects", asked=[orders[0]._replace(select=1)] + orders[1:])
        wrong("a period|stays", asked=[order._replace(period=140 * NS) for order in orders])
        wrong("inside a word", asked=[order._replace(period=70 * NS) for order in orders])

        def both(wires):
            wires["ss"][1][1] = (wires["ss"][0][1][0] + NS, 0)
        wrong("low at once", both)

        def missing(wires):
            del wires["sck"][5:7]
        wrong("inside a word", missing)

        def one_more(wires):
            end = wires["ss"][0][2][0] - 20 * NS
            at = next(k for k, step in enumerate(wires["sck"]) if step[0] > end)
            wires["sck"][at:at] = [(end, 1), (end + 10 * NS, 0)]
        wrong("tT|stays", one_more)

        def stray(wires):
            end = wires["ss"][0][2][0] + 20 * NS
            at = next(k for k, step in enumerate(wires["sck"]) if step[0] > end)
            wires["sck"][at:at] = [(end, 1), (end + 10 * NS, 0)]
        wrong("nobody is selected", stray)

        def shaky(wires):
            k = next(k for k, step in enumerate(wires["mosi"]) if step[0] > wires["ss"][0][1][0])
            wires["mosi"][k] = (wires["mosi"][k][0] + 30 * NS, wires["mosi"][k][1])
        wrong("MOSI changes|wrong words", shaky)

    def test_target(self):
        """The Target of this file through the controller of this file, with its output as late as the setup allows."""
        rng = random.Random(8)
        for mode in range(4):
            for low in (False, True):
                shape = Shape(mode, 8, low)
                orders = [Order(rng.randrange(2), [rng.randrange(256) for _ in range(rng.randrange(1, 40))], shape, 100 * NS, 0, 0, 300 * NS) for _ in range(20)]
                mine = [order for order in orders if order.select == 0]
                replies = [[rng.randrange(256) for _ in range(len(order.words) + 1)] for order in mine]
                target = Target(shape, lambda transfer, word, heard, replies=replies: replies[transfer][word], (0, 44 * NS), rng)
                wires = spi.play(orders, count=2, late=20 * NS)
                miso = spi.meet(target, wires)
                got = spi.listen(wires, miso, orders)
                self.assertEqual([spi.words_of(bits, shape) for bits in got], [reply[: len(order.words)] for reply, order in zip(replies, mine)])
                self.assertEqual([spi.words_of(bits, shape) for bits in target.heard], [order.words for order in mine])
                self.assertFalse(target.errors)
                self.assertEqual(spi.off_after(wires, miso), 7 * NS)

    def test_target_refused(self):
        shape = Shape(0)
        orders = [Order(0, [0xA5, 0x3C], shape, 100 * NS, 0, 0, US)] * 3
        wires = spi.play(orders)
        for late, off, text in ((47 * NS, 0, "5 are needed"), (0, 300 * NS, "still driven")):
            self.refuse(text, spi.listen, wires, spi.meet(Target(shape, lambda *a: 0x5A, late, off=off), wires), orders)
        self.refuse("before the select", spi.listen, wires, [(0, 1)], orders)
        miso = spi.meet(Target(shape), wires)
        end = wires["ss"][0][2][0]
        k = next(k for k, step in enumerate(miso) if step[0] > end + 7 * NS)
        self.refuse("not selected|before the select", spi.listen, wires, miso[:k] + [(end + 500 * NS, 1), (end + 600 * NS, None)] + miso[k:], orders)

    def test_cut(self):
        """A select that ends inside a byte: whole bytes are kept, the next transfer is right."""
        shape, bit = Shape(0), Shape(0, 1)
        bits = [1, 0, 1, 1, 0, 0, 1, 0, 1, 1, 1]
        orders = [Order(0, bits, bit, 100 * NS, 0, 0, US), Order(None, bits, bit, 100 * NS), Order(0, [0x42], shape, 100 * NS)]
        target = Target(shape, lambda transfer, word, heard: 0x81 + word)
        got = spi.listen(wires := spi.play(orders), spi.meet(target, wires), orders)
        self.assertEqual([spi.words_of(b, shape) for b in target.heard], [[0xB2], [0x42]])
        self.assertEqual(got[0], spi.bits_of([0x81, 0x82], shape)[:11])


def flash_orders(rng, mode, model, period=100 * NS):
    """A session with all commands of the sheet, and what each has to answer. `model` says how long program and erase last."""
    shape, orders, want = Shape(mode), [], []

    def add(send, answer=(), idle=200 * NS):
        orders.append(Order(0, list(send) + [rng.randrange(256) for _ in answer], shape, period, 0, 0, idle))
        want.append((len(send), list(answer)))

    def at(command, address):
        return [command, address >> 16 & 255, address >> 8 & 255, address & 255]

    sector = rng.randrange(256)
    page = sector * 4096 + 256 * rng.randrange(1, 14)
    data = [rng.randrange(256) for _ in range(256)]
    add([0x9F], [0xEF, 0x40, 0x14])
    add(at(0x90, 0), [0xEF, 0x13])
    add([0x06])
    add([0x05], [2])
    add([0x04])
    add([0x05], [0])
    add(at(0x02, page) + data)                             # without write enable: nothing happens
    add(at(0x03, page), [0xFF] * 3)
    add([0x06])
    add(at(0x20, page))
    add([0x05], [3, 3, 3])
    add(at(0x03, page), [None] * 2)                        # not while it is busy
    add([0x05], [0], idle=model.SECTOR / model.hurry + US)
    add([0x06])
    add(at(0x02, page) + data)
    add([0x05], [3])
    add([0x05], [0], idle=model.PROGRAM / model.hurry + US)
    add(at(0x03, page - 2), [0xFF, 0xFF] + data + [0xFF])
    add(at(0x0B, page + 7) + [0], data[7:])
    add([0x06])
    add(at(0x02, page + 250) + data[:10])                  # goes round inside the page, and only ones can become zeros
    add([0x05], [3])
    after = [data[k] & (data[k - 250] if k >= 250 else data[k + 6] if k < 4 else 255) for k in range(256)]
    add(at(0x03, page), after, idle=model.PROGRAM / model.hurry + US)
    return orders, want, page


class W25q(Case):
    def test_session(self):
        for mode in (0, 3):
            for period in (24 * NS, 100 * NS):
                rng = random.Random(mode)
                flash = Flash(rng=rng, hurry=40)
                orders, want, page = flash_orders(rng, mode, flash, period)
                wires = spi.play(orders, late=3 * NS)
                got = spi.listen(wires, spi.meet(flash, wires), orders)
                self.assertFalse(flash.errors)
                for order, bits, (skip, answer) in zip(orders, got, want):
                    values = [spi.words_of(bits[k : k + 8], Shape(0))[0] if None not in bits[k : k + 8] else None for k in range(0, len(bits), 8)]
                    self.assertEqual(values[skip:], answer, f"command {order.words[0]:02x}")
                self.assertEqual([why for _, _, why in flash.ignored], ["no write enable", "busy"])
                self.assertEqual(flash.peek(page - 1, 1), [0xFF])

    def test_erase(self):
        flash = Flash(hurry=10**6)
        for place in (0x1FFF, 0x2000, 0x2FFF, 0x3000):
            flash.poke(place, [0])
        orders = [Order(0, words, Shape(0), 100 * NS, idle=5 * US) for words in ([6], [0x20, 0, 0x2A, 0xBC])]
        spi.meet(flash, spi.play(orders))
        flash.finish()
        self.assertEqual([flash.peek(p, 1)[0] for p in (0x1FFF, 0x2000, 0x2FFF, 0x3000)], [0, 255, 255, 0])

    def test_refused(self):
        def run(words, shape=Shape(0), period=100 * NS, late=0, change=None, **more):
            flash = Flash(hurry=1000)
            wires = spi.play([Order(0, w, shape, period, **more) for w in words], late=late)
            if change:
                change(wires)
            spi.meet(flash, wires)
            return flash
        self.assertFalse(run([[6], [5, 0]], idle=60 * NS).errors)
        self.told("tSHSL", run([[6], [5, 0]], idle=0, period=80 * NS))
        self.told("MOSI changes", run([[6], [5, 0]], late=49.5 * NS))
        self.told("the period of SCK", run([[3, 0, 0, 0, 0]], period=19 * NS))
        self.assertFalse(run([[5, 0, 0]], period=12 * NS, idle=60 * NS).errors)
        self.told("tSLCH", run([[5, 0, 0]], period=9.9 * NS, idle=60 * NS))
        self.told("SCK (low|high)", run([[5, 0, 0]], period=7 * NS))
        self.told("tCHSH", run([[6]], Shape(3), period=5 * NS))
        self.assertEqual([why for *_, why in run([[6], [0x02, 0, 0, 0]], idle=US).ignored], ["bits"])
        cut = run([spi.bits_of([6], Shape(0))[:8], spi.bits_of([2, 0, 0, 0, 1], Shape(0))[:-3]], Shape(0, 1), idle=US)
        self.assertEqual(([why for *_, why in cut.ignored], cut.wel, cut.peek(0, 1)), (["bits"], 1, [255]))
        self.assertEqual([why for *_, why in run([[0xEE, 1, 2], [6, 0], [3]], idle=US).ignored], ["unknown"])
        self.assertEqual(run([[6, 0]]).wel, 0)

    def test_small(self):
        """A memory of 512 bytes with its own identity: the address goes round, the sector is all of it."""
        flash = Flash(512, (0xEF, 0x40, 0x09, 0x08), pace=True)
        flash.poke(0, range(256))
        orders = [Order(0, words, Shape(0), 100 * NS, idle=US) for words in ([0x9F, 0, 0, 0], [3, 0x12, 0x35, 0xFE, 0, 0, 0, 0], [6], [0x20, 0, 0, 0], [5, 0, 0], [5, 0])]
        wires = spi.play(orders)
        got = spi.listen(wires, spi.meet(flash, wires), orders)
        self.assertEqual(spi.words_of(got[0][8:], Shape(0)), [0xEF, 0x40, 0x09])
        self.assertEqual(spi.words_of(got[1][32:], Shape(0)), [0xFF, 0xFF, 0, 1])
        self.assertEqual((flash.peek(0, 512), flash.busy > 0, flash.wel), ([255] * 512, True, 1))
        flash.finish()
        self.assertEqual((flash.busy, flash.wel), (0, 0))


# ---- 10BASE-T ----------------------------------------------------------------------------------------

ME, YOU = bytes.fromhex("020000000001"), bytes.fromhex("0200000000fe")


def packet(rng, size, to=YOU):
    return eth.frame(to, ME, 0x88B5, rng.randbytes(size - 18))


class Tenbase(Case):
    def test_by_hand(self):
        """The bits 1 1 0, and the check sequence of a frame that others have published: CRC-32 of "123456789" is CBF43926."""
        self.assertEqual(eth.signal([1, 1, 0]), [(0, -1), (50_000, 1), (100_000, -1), (150_000, 1), (250_000, -1), (300_000, 1), (600_000, 0)])
        self.assertEqual(eth.filled(b"123456789", 0)[-4:], bytes.fromhex("2639f4cb"))

    def test_good(self):
        rng = random.Random(11)
        for size in (64, 65, 100, 1518, *(rng.randrange(64, 1519) for _ in range(12))):
            body = packet(rng, size)
            for shake, idle in ((0, 300 * NS), (10.5 * NS, 250 * NS), (0, 450 * NS)):
                got = eth.read(eth.wave(body, 5 * US, shake=shake, rng=rng, idle=idle))
                self.assertEqual([one.body for one in got], [body])
            self.assertEqual(eth.read(grid(eth.wave(body, 5 * US)))[0].body, body)
        self.assertEqual(eth.read(eth.wave(packet(rng, 64)[:20]))[0].body[20:], bytes(40))
        self.assertEqual({eth.wave(rng.randbytes(60))[-2][0] % 100_000 for _ in range(40)}, {0, 50_000})     # both last bits were there

    def test_older_judge(self):
        """test/standards.py was written before by itself. Each reads what the other one sends."""
        rng = random.Random(12)
        for _ in range(20):
            body = packet(rng, rng.randrange(64, 400))
            self.assertEqual(standards.ethernet_frame([(ps / 1000, level) for ps, level in eth.wave(body)]), body)
            self.assertEqual(eth.read([(round(ps * 1000), level) for ps, level in standards.ethernet_wave(body)])[0].body, body)
            for spoil in eth.SPOILS:
                if spoil != "long":                        # that one it does not look for
                    with self.assertRaises(Wrong):
                        standards.ethernet_frame([(ps / 1000, level) for ps, level in eth.wave(body, spoil=spoil, rng=rng)])

    def test_refused(self):
        rng = random.Random(13)
        body = packet(rng, 200)
        for spoil, text in (("check", "wrong check"), ("short", "64 to 1518"), ("long", "64 to 1518"), ("bits", "more than whole|check"),
                            ("code", "a level of|no edge"), ("cut", "")):  # fmt: skip
            for _ in range(10):
                self.refuse(text, eth.read, eth.wave(body, spoil=spoil, rng=rng))
        self.refuse("a level of|from its place", eth.read, eth.wave(body, shake=14 * NS, rng=rng))
        self.refuse("ppm", eth.read, eth.wave(body, ppm=300))
        self.refuse("preamble|starts low", eth.read, eth.wave(body, missing=2))
        for idle in (240, 460):
            self.refuse("start of idle", eth.read, eth.wave(body, idle=idle * NS))
        self.refuse("starts low", eth.read, [(ps, -level) for ps, level in eth.wave(body)])

    def test_line(self):
        """Gaps and link pulses at the ends of what is allowed, and beyond."""
        body = packet(random.Random(14), 64)
        one = eth.wave(body, US)
        end = eth.read(one)[0].end
        for quiet, good in ((9.6 * US, True), (9.5 * US, False), (24 * MS, True), (24.1 * MS, False)):
            line = eth.join([one, eth.wave(body, end + quiet)])
            if good:
                self.assertEqual(len(eth.read(line)), 2)
            else:
                self.refuse("after the signal|of silence", eth.read, line)
        for quiet, width, text in ((8 * MS, 60, None), (24 * MS, 200, None), (7.9 * MS, 100, "8 are the least"), (24.1 * MS, 100, "of silence"),
                                   (16 * MS, 50, "60 to 200"), (16 * MS, 210, "60 to 200")):  # fmt: skip
            line = eth.join([one, eth.pulse(end + quiet, width * NS)])
            if text is None:
                self.assertEqual([type(x) for x in eth.read(line, end + quiet + 20 * MS)], [eth.Frame, eth.Pulse])
            else:
                self.refuse(text, eth.read, line)
        self.refuse("positive", eth.read, eth.join([one, eth.pulse(end + 16 * MS, sign=-1)]))
        self.refuse("no link pulse", eth.read, one, end + 25 * MS)

    def link(self, times, told, until, **options):
        eth.judge_link([("pulse", round(t * MS), round(t * MS) + 100 * NS) for t in times], [(round(t * MS), up) for t, up in told], round(until * MS), **options)

    def test_link(self):
        steady = [16 * k for k in range(1, 30)]
        for at in (33, 100, 160):                          # up after 2 to 10 pulses
            self.link(steady, [(0, 0), (at, 1)], 470)
        self.refuse("can not be", self.link, steady, [(0, 0), (25, 1)], 470)
        self.refuse("has to be up", self.link, steady, [(0, 0), (180, 1)], 470)
        for at in (464 + 51, 464 + 150):                   # down 50 to 150 ms after the last one
            self.link(steady, [(0, 0), (100, 1), (at, 0)], 700)
        self.refuse("has to be up", self.link, steady, [(0, 0), (100, 1), (464 + 45, 0)], 700)
        self.refuse("can not be", self.link, steady, [(0, 0), (100, 1), (464 + 160, 0)], 700)
        for gap in (1.9, 151):                             # these never bring it up
            wrong = [gap * k for k in range(1, 25)]
            self.link(wrong, [(0, 0)], wrong[-1])
            self.refuse("can not be", self.link, wrong, [(0, 0), (wrong[-3], 1)], wrong[-1])
        for gap in (7.1, 24):
            right = [gap * k for k in range(1, 25)]
            self.refuse("has to be up", self.link, right, [(0, 0)], right[-1])
        signs = [("frame", 5 * MS, 5 * MS + 60 * US)]
        eth.judge_link(signs, [(0, 0), (6 * MS, 1), (100 * MS, 0)], 300 * MS)
        self.refuse("has to be up", eth.judge_link, signs, [(0, 0)], 300 * MS)

    def test_fast_pulses(self):
        line = eth.join([eth.burst(16 * MS * k) for k in range(1, 20)])
        signs = eth.activity(line)
        self.assertEqual(len(signs), 19 * 19)
        eth.judge_link(signs, [(0, 0), (70 * MS, 1)], 320 * MS, fast=True)
        eth.judge_link(signs, [(0, 0)], 320 * MS)          # a chip without point 15
        self.refuse("has to be up", eth.judge_link, signs, [(0, 0)], 320 * MS, fast=True)

    def test_collision(self):
        rng = random.Random(15)
        body = packet(rng, 200)
        bits = standards.bits_of(b"\x55" * 7 + b"\xd5" + eth.filled(body))
        first = eth.signal(bits[:150], 100 * US)
        other = eth.signal(bits[:110], 110 * US)
        clear = other[-1][0] + eth.GAP
        for slots, more, text in ((0, 0, None), (1, 0, None), (0, -US, "was silent"), (2, 0, "too late")):
            line = eth.join([first, eth.wave(body, clear + slots * eth.SLOT + more)])
            if text:
                self.refuse(text, eth.collisions, line, eth.join([other]))
            else:
                (count, sent, wait), = eth.collisions(line, eth.join([other]))
                self.assertEqual((count, round(sent), round(wait / US)), (1, 53, round((clear - first[-1][0]) / US + 51.2 * slots)))
        self.refuse("bits after", eth.collisions, eth.join([eth.signal(bits[:115], 100 * US)]), eth.join([eth.signal(bits[:110], 109 * US)]))
        self.refuse("bits after", eth.collisions, eth.join([eth.wave(body, 100 * US)]), eth.join([other]))

    def test_filter(self):
        body = packet(random.Random(16), 64)
        self.assertEqual([eth.accepts(body, own, every) for own, every in ((YOU, False), (ME, False), (ME, True))], [True, False, True])
        self.assertTrue(eth.accepts(eth.EVERYBODY + body[6:], ME))


# ---- The decoders of sigrok --------------------------------------------------------------------------

class Sigrok(Case):
    """One call of the image for all signals. Every test takes its own result out of it."""

    jobs = {}

    @classmethod
    def add(cls, name, rate, traces, until, stack, shown):
        step, data, at = 1e12 / rate, bytearray(), [0] * len(traces)
        for k in range(int(until / step)):
            ps, byte = (k + 0.5) * step, 0
            for c, trace in enumerate(traces):
                while at[c] + 1 < len(trace) and trace[at[c] + 1][0] <= ps:
                    at[c] += 1
                byte |= bool(trace[at[c]][1]) << c
            data.append(byte)
        cls.jobs[name] = (rate, bytes(data), stack, shown)

    @classmethod
    def setUpClass(cls):
        if subprocess.run(["docker", "image", "inspect", "letterpress-sigrok"], capture_output=True).returncode:
            raise unittest.SkipTest("no docker image letterpress-sigrok")
        rng = random.Random(10)
        cls.items = {}
        for form in uart.FORMS:
            name = f"uart_{form.bits}{form.parity}{form.stop}"
            for kind, items in (("good", some(rng, form, 60, 1)), ("hurt", [i for i in hurt(rng, form, 40) if i.kind != "glitch"])):
                cls.items[name + kind] = form, items
                trace = uart.wave(form, 1e6, items, 0.01 if kind == "good" else 0)
                stack = "uart:rx=0:" + ":".join(f"{k}={v}" for k, v in uart.judge(form, 1e6).items())
                for row in ("rx-data", "rx-warnings", "rx-break", "rx-parity-err"):
                    cls.add(name + kind + row, 16_000_000, [trace], trace[-1][0] + 30 * US, stack, "uart=" + row)
        cls.words, cls.flash = {}, {}
        for mode in range(4):
            for width, low in ((8, False), (8, True), (5, False), (12, True), (16, False), (32, True)):
                shape, period = Shape(mode, width, low), 200 * NS
                orders = [Order(0, [rng.randrange(1 << width) for _ in range(9)], shape, period, idle=US) for _ in range(5)]
                replies = [[rng.randrange(1 << width) for _ in range(10)] for _ in orders]
                wires = spi.play(orders)
                miso = spi.meet(Target(shape, lambda transfer, word, heard, replies=replies: replies[transfer][word]), wires)
                name = f"spi_{mode}_{width}_{low}"
                cls.words[name] = [w for order in orders for w in order.words], [w for reply in replies for w in reply[:9]]
                stack = "spi:cs=0:clk=1:mosi=2:miso=3:" + ":".join(f"{k}={v}" for k, v in spi.spi_options(shape).items())
                for row in ("mosi-data", "miso-data"):
                    cls.add(name + row, 80_000_000, [wires["ss"][0], wires["sck"], wires["mosi"], miso], wires["end"] + US, stack, "spi=" + row)
        for mode in (0, 3):
            flash = Flash(rng=rng, hurry=40)
            orders, *_ = flash_orders(rng, mode, flash, 200 * NS)
            orders += [orders[0]._replace(words=words) for words in ([0xFF, 0x95, 0x06], [0x11, 0x06, 0x04], [0xA5, 0x9F, 1, 2], [0xFF, 0x04], [0xA5, 0x11, 0xFF])]
            wires = spi.play(orders)
            miso = spi.meet(flash, wires)
            answers = [spi.words_of([bit or 0 for bit in bits], Shape(0)) for bits in spi.listen(wires, miso, orders)]
            cls.flash[mode] = spi.printed(orders, answers)
            stack = f"spi:cs=0:clk=1:mosi=2:miso=3:cpol={mode >> 1}:cpha={mode & 1},spiflash:chip=winbond_w25q80dv"
            cls.add(f"flash_{mode}", 80_000_000, [wires["ss"][0], wires["sck"], wires["mosi"], miso], wires["end"] + US, stack, "spiflash=commands:fields")
        with tempfile.TemporaryDirectory() as folder:
            script = []
            for k, (name, (rate, data, stack, shown)) in enumerate(cls.jobs.items()):
                Path(folder, name + ".bin").write_bytes(data)
                script.append(f"sigrok-cli -I binary:numchannels=8:samplerate={rate} -i {name}.bin -P {stack} -A {shown} > {name}.txt 2>&1 &")
                if k % 8 == 7:
                    script.append("wait")
            Path(folder, "run.sh").write_text("\n".join(script + ["wait"]))
            subprocess.run(["docker", "run", "--rm", "-v", f"{folder}:/w", "-w", "/w", "letterpress-sigrok", "sh", "run.sh"], check=True)
            cls.text = {name: Path(folder, name + ".txt").read_text() for name in cls.jobs}

    def lines(self, name):
        self.assertNotIn("Traceback", self.text[name])
        return [re.sub(r"^[a-z0-9_]+-\d+: ", "", line) for line in self.text[name].splitlines()]

    def test_uart(self):
        for name, (form, items) in self.items.items():
            with self.subTest(name):
                got = [self.lines(name + row) for row in ("rx-data", "rx-warnings", "rx-break", "rx-parity-err")]
                data, warnings, breaks = uart.printed(items, form)
                bad = sum(item.kind == "parity" or (item.kind == "break" and form.parity in ("odd", "mark")) for item in items)
                self.assertEqual(got, [data, warnings, breaks, ["Parity error"] * bad])

    def test_spi(self):
        for name, (mosi, miso) in self.words.items():
            with self.subTest(name):
                self.assertEqual([int(line, 16) for line in self.lines(name + "mosi-data")], mosi)
                self.assertEqual([int(line, 16) for line in self.lines(name + "miso-data")], miso)

    def test_flash(self):
        for mode, want in self.flash.items():
            self.assertEqual(spi.shown(self.lines(f"flash_{mode}")), want)
            self.assertEqual(len(want), 19 + 6)                     # 6 from the orders with unknown commands


if __name__ == "__main__":
    unittest.main()
