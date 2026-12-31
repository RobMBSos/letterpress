# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The far ends of SPI and a flash of the W25Q family. Times are in ps, a trace is [(ps, level), ...]. The points are those of
spi_scope.md. `MISO` is None when nobody drives it.

Shape(mode, width, low)               0 to 3, bits in a word, True: low bit first
Order(select, words, shape, period, lead, trail, idle)        one transfer that a controller is asked for, times at least in ps
watch(sck, mosi, selects, orders)     what the chip sent as controller: [Transfer, ...], or Wrong. Checks points 2 and 6 to 8
Target(shape, answers, late)          a target: step(ps, ss, sck, mosi), `miso`, `due`. It sends answers(transfer, word, heard)
Flash(...)                            a W25Q80DV as a Target. `errors` are broken times, `ignored` what it refused
play(orders)                          a controller as traces: {"ss": ..., "sck": ..., "mosi": ...}
listen(wires, miso, orders)           what that controller gets from the chip as target: a list of bits for each order, or Wrong

Sources: [BG] Motorola SPI Block Guide V02.07, 4.4. [WB] Winbond W25Q80DV, revision H."""

import math
import random
import re
import sys
from bisect import bisect_left
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import need  # noqa: E402

NS, US, MS = 1000, 1_000_000, 1_000_000_000
CLOCK = 1e12 / 60e6

Shape = namedtuple("Shape", "mode width low", defaults=(0, 8, False))
Order = namedtuple("Order", "select words shape period lead trail idle", defaults=(0, 0, 0))
Transfer = namedtuple("Transfer", "select words bits period lead trail idle start end")


def bits_of(words, shape):
    order = range(shape.width) if shape.low else range(shape.width - 1, -1, -1)
    return [word >> k & 1 for word in words for k in order]


def words_of(bits, shape):
    """Whole words only. What is left over is dropped."""
    out = []
    for k in range(0, len(bits) // shape.width * shape.width, shape.width):
        part = bits[k : k + shape.width]
        out.append(sum(b << (j if shape.low else shape.width - 1 - j) for j, b in enumerate(part)))
    return out


def at_or_after(trace, ps):
    """The number of the first change at this moment or later."""
    return bisect_left(trace, (ps,))


def after(trace, ps):
    """The number of the first change later than this moment."""
    return bisect_left(trace, (math.nextafter(ps, math.inf),))


def level(trace, ps):
    """The level at this moment, a change at the moment itself is already done."""
    return trace[max(0, after(trace, ps) - 1)][1]


def level_before(trace, ps):
    return trace[max(0, at_or_after(trace, ps) - 1)][1]


def squeeze(trace):
    out = []
    for ps, value in trace:
        if out and out[-1][0] == round(ps):
            out.pop()
        if not out or out[-1][1] != value:
            out.append((round(ps), value))
    return out


# ---- The chip as controller --------------------------------------------------------------------------

def watch(sck, mosi, selects, orders, until=None):
    """Compares the wires with what was asked, one order after the other. Edges may be one clock of the chip off."""
    lows = []
    for number, trace in enumerate(selects):
        need(trace[0][1] == 1, f"select {number} is low at the start")
        falls, rises = [ps for ps, up in trace[1:] if not up], [ps for ps, up in trace[1:] if up]
        need(len(falls) == len(rises), f"select {number} stays low")
        lows += [(a, b, number) for a, b in zip(falls, rises)]
    lows.sort()
    for a, b in zip(lows, lows[1:]):
        need(b[0] >= a[1], f"select {a[2]} and select {b[2]} are low at once")
    need([low[2] for low in lows] == [order.select for order in orders],
         f"selects {[low[2] for low in lows][:20]}, asked were {[order.select for order in orders][:20]}")  # fmt: skip
    out, last = [], None
    for (start, end, number), order in zip(lows, orders):
        shape, period = order.shape, order.period
        cpol, cpha = shape.mode >> 1, shape.mode & 1
        inside = [step for step in sck if start <= step[0] <= end]
        need(level_before(sck, start) == cpol and level(sck, end) == cpol, f"SCK is not {cpol} when select {number} begins and ends")
        need(inside and inside[0][0] > start and inside[-1][0] < end, "an edge of SCK at the same moment as an edge of select")
        need(len(inside) % 2 == 0, "an odd number of edges of SCK in a select")
        if last is not None:
            between = [step for step in sck if last < step[0] < start]
            need(len(between) <= 1, f"{len(between)} edges of SCK while nobody is selected")
        half, count = period / 2, len(inside) // 2
        lead, trail, idle = inside[0][0] - start, end - inside[-1][0], None if last is None else start - last
        for name, is_, asked in (("tL", lead, order.lead), ("tT", trail, order.trail), ("tI", idle, order.idle)):
            need(is_ is None or is_ >= max(half, asked) - 1, f"{name} is {(is_ or 0) / NS:.1f} ns, {max(half, asked) / NS:.1f} are the least")
        times = [ps for ps, _ in inside]
        for k, (a, b) in enumerate(zip(times, times[1:])):
            pause = k % 2 and (k + 1) // 2 % shape.width == 0      # the clock may rest between two words
            need(b - a >= 0.4 * period - 1, f"SCK stays for {(b - a) / NS:.1f} ns, the period is {period / NS:.1f}")
            need(pause or b - a <= 0.6 * period + 1, f"SCK stays for {(b - a) / NS:.1f} ns inside a word, the period is {period / NS:.1f}")
        for a, b in zip(times[::2], times[2::2]):
            need(b - a >= period - CLOCK - 1, f"a period of {(b - a) / NS:.1f} ns, {period / NS:.1f} were asked")
        takes, bits = times[cpha::2], []
        for ps in takes:
            quiet = period / 4 - 1                          # times are whole ps
            k = after(mosi, ps - quiet)
            need(k == len(mosi) or mosi[k][0] >= ps + quiet, f"MOSI changes {(mosi[min(k, len(mosi) - 1)][0] - ps) / NS:.1f} ns after it is taken, "
                 f"at {ps / US:.3f} us, bit {len(bits)} of transfer {len(out)} in mode {shape.mode}, words of {shape.width}, the period is {period / NS:.1f} ns")
            bits.append(level(mosi, ps))
        need(count == len(order.words) * shape.width, f"{count} bits, asked were {len(order.words)} words of {shape.width}")
        real = (times[-2] - times[0]) / (count - 1) if count > 1 else None
        out.append(Transfer(number, words_of(bits, shape), count, real, lead, trail, idle, start, end))
        need(out[-1].words == list(order.words), f"wrong words sent, the first is number {next(k for k, (a, b) in enumerate(zip(out[-1].words, order.words)) if a != b)}"
             if out[-1].words != list(order.words) else "")  # fmt: skip
        last = end
    return out


class Target:
    """A target after [BG] 4.4.2 and 4.4.3. Its output shows rubbish from the edge on until it is right, `late` ps later. `late` is a
    number, or (least, most) for a new one at every edge. answers(transfer, word, heard) gives the next word to send."""

    def __init__(self, shape, answers=None, late=0, rng=None, off=7 * NS):
        self.shape, self.late, self.rng, self.off = shape, late, rng or random.Random(1), off
        self.answers = answers or (lambda transfer, word, heard: 0)
        self.miso, self.due, self.plan = None, None, []
        self.ss, self.sck = 1, None
        self.heard, self.sent = [], []                     # bits of all transfers, words that were given
        self.errors = []

    def fail(self, ps, why):
        self.errors.append(f"{ps / 1e6:.4f} us: {why}")

    def put(self, ps, value):
        """The output goes to this value, after some time that is not certain."""
        late = self.rng.uniform(*self.late) if isinstance(self.late, tuple) else self.late
        if late and value is not None:
            self.miso = self.rng.randrange(2)
            self.plan = [(round(ps + late), value)]
        elif value is None and self.miso is not None and self.off:
            self.plan = [(ps + self.off, None)]
        else:
            self.miso, self.plan = value, []
        self.due = self.plan[0][0] if self.plan else None

    def bit(self, k):
        """The k-th bit of this transfer."""
        width = self.shape.width
        if k % width == 0:
            self.sent[-1].append(self.answers(len(self.heard) - 1, k // width, words_of(self.heard[-1], self.shape)))
        return bits_of([self.sent[-1][-1]], self.shape)[k % width]

    def select(self, ps):
        self.heard.append([])
        self.sent.append([])
        self.shifts = 0
        if self.sck != self.shape.mode >> 1:
            self.fail(ps, f"SCK is {self.sck} when the select begins")
        if not self.shape.mode & 1:
            self.shift(ps)

    def shift(self, ps):
        if self.shifts == len(self.heard[-1]):             # after the last bit there is one edge more when CPHA = 0
            self.put(ps, self.bit(self.shifts))
            self.shifts += 1

    def release(self, ps):
        self.put(ps, None)

    def step(self, ps, ss, sck, mosi):
        if self.plan and ps >= self.plan[0][0]:
            self.miso, self.plan, self.due = self.plan[0][1], [], None
        if self.sck is None:
            self.sck = sck
        if ss != self.ss:
            self.ss = ss
            if ss:
                self.release(ps)
            else:
                self.sck = sck
                self.select(ps)
        if sck != self.sck:
            self.sck = sck
            if not self.ss:
                self.edge(ps, sck, mosi)
        return self.miso

    def edge(self, ps, sck, mosi):
        leading = sck != self.shape.mode >> 1
        if leading != bool(self.shape.mode & 1):
            self.heard[-1].append(mosi)
        else:
            self.shift(ps)


class Flash(Target):
    """W25Q80DV, or a smaller one with the same commands. It takes bits at rising edges and gives them at falling ones, so mode 0
    and mode 3 are both right, [WB] 6.1. `hurry` divides the times of program and erase. `pace`: they last until `finish` is called."""

    PROGRAM, SECTOR, BLOCK32, BLOCK64, CHIP = 800 * US, 45 * MS, 120 * MS, 150 * MS, 2000 * MS        # typical, 9.6
    SLOWEST = {"program": 3 * MS, "sector": 300 * MS}      # the most that a controller has to wait for
    ADDRESS = (0x03, 0x0B, 0x02, 0x20, 0x52, 0xD8, 0x90, 0xAB)

    def __init__(self, size=1 << 20, identity=(0xEF, 0x40, 0x14, 0x13), late=(0, 6 * NS), rng=None, hurry=1, pace=False, strict=True):
        super().__init__(Shape(0), late=late, rng=rng)
        self.size, self.identity, self.hurry, self.pace, self.strict = size, identity, hurry, pace, strict
        self.memory = {}                                   # only what is not FFh
        self.wel, self.busy, self.log, self.ignored = 0, 0, [], []
        self.moved = {"ss": -US, "rise": -US, "fall": -US, "mosi": -US, "up": -US}
        self.mosi = None

    # ---- what the test may look at or change

    def peek(self, address, count):
        return [self.memory.get((address + k) % self.size, 0xFF) for k in range(count)]

    def poke(self, address, values):
        for k, value in enumerate(values):
            self.memory[(address + k) % self.size] = value

    def finish(self):
        """Program or erase is done, 8.5.13 and 8.5.15."""
        self.busy = self.wel = 0

    # ---- times, 9.6

    def step(self, ps, ss, sck, mosi):
        if self.busy and not self.pace and ps >= self.busy:
            self.finish()
        old, at = (self.ss, self.sck, self.mosi), self.moved
        if self.strict and old[1] is not None:
            def least(since, time, name):
                if ps - at[since] < time - 1:
                    self.fail(ps, f"{name} is {(ps - at[since]) / NS:.1f} ns, {time / NS:.0f} are needed")
            if ss != old[0]:
                if not ss:
                    least("ss", 50 * NS, "tSHSL")
                    least("rise", 5 * NS, "tCHSL")
                else:
                    least("rise", 3 * NS, "tCHSH")
            if mosi != old[2] and not ss:
                least("rise", 3 * NS, "tCHDX")
            if sck != old[1] and not (ss and old[0]):
                short = (6 if self.command == 0x03 else 4) * NS if not ss else 0
                if sck:
                    least("fall", short, "SCK low")
                    least("ss", 5 * NS, "tSLCH")
                    if len(self.heard[-1]) > 1:
                        least("rise", 20 * NS if self.command == 0x03 else 1e12 / 104e6, "the period of SCK")
                    if mosi != old[2] or ps - at["mosi"] < 2 * NS - 1:
                        self.fail(ps, "MOSI changes less than 2 ns before SCK rises")
                else:
                    least("rise", short, "SCK high")
            if sck and not old[1] and ss:
                least("up", 3 * NS, "tSHCH")
        if ss != old[0]:
            at["ss"] = ps
            if ss:
                at["up"] = ps
        if sck != old[1]:
            at["rise" if sck else "fall"] = ps
        if mosi != old[2]:
            at["mosi"] = ps
        self.mosi = mosi
        return super().step(ps, ss, sck, mosi)

    # ---- bits

    def select(self, ps):
        self.heard.append([])
        self.sent.append([])
        self.dead = False                                  # the rest of this transfer is not looked at

    @property
    def command(self):
        bits = self.heard[-1] if self.heard else []
        return words_of(bits[:8], self.shape)[0] if len(bits) >= 8 else None

    def edge(self, ps, sck, mosi):
        bits = self.heard[-1]
        if sck:
            bits.append(mosi)
            if len(bits) == 8:
                self.begin(ps)
            return
        k = len(bits) - self.first()
        if self.command is None or self.dead or k < 0:
            return
        if k % 8 == 0:
            self.sent[-1].append(self.byte(k // 8))
        value = self.sent[-1][-1] if self.sent[-1] else None
        self.put(ps, None if value is None else value >> 7 - k % 8 & 1)

    def first(self):
        """The number of bits before the first one of the answer."""
        return {0x05: 8, 0x35: 8, 0x9F: 8, 0x0B: 40, 0x03: 32, 0x90: 32, 0xAB: 32}.get(self.command, 1 << 60)

    def address(self):
        return sum(b << 23 - k for k, b in enumerate(self.heard[-1][8:32]))

    def begin(self, ps):
        known = (0x06, 0x04, 0x05, 0x35, 0x9F, 0xC7, 0x60, *self.ADDRESS)
        if self.busy and self.command not in (0x05, 0x35):
            self.dead = True
            self.ignored.append((ps, self.command, "busy"))
        elif self.command not in known:
            self.dead = True
            self.ignored.append((ps, self.command, "unknown"))

    def byte(self, k):
        if self.command == 0x05:
            return bool(self.busy) | self.wel << 1
        if self.command == 0x35:
            return 0
        if self.command == 0x9F:
            return self.identity[k] if k < 3 else None
        if self.command in (0x90, 0xAB):
            pair = (self.identity[0], self.identity[3])
            return pair[(k + self.address()) % 2] if self.command == 0x90 else pair[1]
        return self.memory.get((self.address() + k) % self.size, 0xFF)

    def release(self, ps):
        super().release(ps)
        bits, command = self.heard[-1], self.command
        if command is None:
            if bits:
                self.ignored.append((ps, None, f"{len(bits)} bits"))
            return
        if self.dead:
            return
        self.log.append((ps, command, self.address() if command in self.ADDRESS and len(bits) >= 32 else None, max(0, len(bits) - 32) // 8))
        if command in (0x06, 0x04) and len(bits) == 8:
            self.wel = int(command == 0x06)
        if command not in (0x02, 0x20, 0x52, 0xD8, 0xC7, 0x60):
            return
        wrong = "bits" if len(bits) % 8 or (len(bits) < 40 if command == 0x02 else len(bits) != (8 if command in (0xC7, 0x60) else 32)) else None
        if wrong or not self.wel:
            self.ignored.append((ps, command, wrong or "no write enable"))
            return
        if command == 0x02:
            page = self.address() & ~0xFF
            data = words_of(bits[32:], self.shape)
            last = {}                                      # more than 256: the last ones count, 8.5.13
            for k, value in enumerate(data):
                last[(self.address() + k & 0xFF) + page] = value
            for place, value in last.items():
                self.memory[place % self.size] = self.memory.get(place % self.size, 0xFF) & value
            time = self.PROGRAM
        else:
            size, time = {0x20: (4096, self.SECTOR), 0x52: (32768, self.BLOCK32), 0xD8: (65536, self.BLOCK64)}.get(command, (self.size, self.CHIP))
            size = min(size, self.size)
            begin = self.address() % self.size // size * size if command in self.ADDRESS else 0
            for place in [p for p in self.memory if begin <= p < begin + size]:
                del self.memory[place]
        self.busy = round(ps + time / self.hurry)


# ---- The chip as target ------------------------------------------------------------------------------

def play(orders, start=0, count=None, late=0, rng=None, duty=0.5, rest=US):
    """All wires of a controller. An order to the select None only moves SCK and MOSI. With a width of 1 the words are bits, so
    a transfer can end anywhere. late: MOSI changes up to this time after its edge. count: how many selects there are."""
    rng = rng or random.Random(2)
    count = count or 1 + max([o.select for o in orders if o.select is not None], default=0)
    sck, mosi = [(start, orders[0].shape.mode >> 1)], [(start, 0)]
    ss, now = [[(start, 1)] for _ in range(count)], start + rest
    for order in orders:
        shape, half = order.shape, order.period / 2
        cpol, cpha, bits = shape.mode >> 1, shape.mode & 1, bits_of(order.words, shape)
        now += max(order.idle, half)
        if sck[-1][1] != cpol:
            sck.append((now - max(order.idle, half) / 2, cpol))
        if order.select is not None:
            ss[order.select].append((now, 0))
        if not cpha and bits:
            mosi.append((now, bits[0]))
        first = now + max(order.lead, half)
        for k, bit in enumerate(bits):
            a = first + k * order.period
            b = a + order.period * duty
            sck += [(a, 1 - cpol), (b, cpol)]
            if cpha:
                mosi.append((a + rng.uniform(0, late), bit))
            elif k + 1 < len(bits):
                mosi.append((b + rng.uniform(0, late), bits[k + 1]))
        now = first + (len(bits) - 1 + duty) * order.period + max(order.trail, half)
        if order.select is not None:
            ss[order.select].append((now, 1))
        mosi.append((now + half / 2, rng.randrange(2)))
    return {"sck": squeeze(sck), "mosi": squeeze(mosi), "ss": [squeeze(trace) for trace in ss], "end": round(now)}


SETUP, OFF = 5 * NS, 200 * NS                              # point 11


def listen(wires, miso, orders, select=0):
    """The bits that the controller takes, for each order to this target. None: nobody drove the wire."""
    sck, ss, out = wires["sck"], wires["ss"][select], []
    falls, rises = [ps for ps, up in ss[1:] if not up], [ps for ps, up in ss[1:] if up]
    mine = [order for order in orders if order.select == select]
    need(len(falls) == len(rises) == len(mine), "the record does not fit to the orders")
    for start, end, following, order in zip(falls, rises, [*falls[1:], None], mine):
        need(level_before(miso, start) is None, f"MISO is driven before the select begins, at {start / US:.3f} us")
        edges = [ps for ps, _ in sck if start <= ps <= end]
        got = []
        for ps in edges[order.shape.mode & 1 :: 2]:
            value = level_before(miso, ps)
            need(level(miso, ps - SETUP) == value and (k := after(miso, ps - SETUP)) == at_or_after(miso, ps),
                 f"MISO changes {(ps - miso[min(k, len(miso) - 1)][0]) / NS:.1f} ns before bit {len(got)} is taken, 5 are needed")  # fmt: skip
            got.append(value)
        out.append(got)
        if following is None or following > end + OFF:
            need(level(miso, end + OFF) is None, f"MISO is still driven 200 ns after the end of select, at {end / US:.3f} us")
        k = after(miso, end + OFF)
        need(k == len(miso) or (following is not None and miso[k][0] >= following), "MISO is driven while the target is not selected")
    return out


def off_after(wires, miso, select=0):
    """The longest time that MISO was driven after an end of select, in ps."""
    ends, worst = [ps for ps, up in wires["ss"][select][1:] if up], 0
    for end in ends:
        k = after(miso, end)
        while k < len(miso) and miso[k - 1][1] is not None:
            worst = max(worst, miso[k][0] - end)
            k += 1
    return worst


def meet(target, wires, select=0):
    """Runs a target of this file on the wires of `play`. Gives what it does to MISO."""
    steps = sorted({ps for trace in (wires["sck"], wires["mosi"], wires["ss"][select]) for ps, _ in trace})
    miso, k, end = [(steps[0], None)], 0, steps[-1] + US
    now = steps[0]
    while now <= end:
        value = target.step(now, level(wires["ss"][select], now), level(wires["sck"], now), level(wires["mosi"], now))
        if value != miso[-1][1]:
            miso.append((now, value))
        while k < len(steps) and steps[k] <= now:
            k += 1
        soon = [steps[k]] if k < len(steps) else []
        if target.due is not None:
            soon.append(max(target.due, now + 1))
        if not soon:
            break
        now = min(soon)
    return miso


# ---- The decoders of sigrok --------------------------------------------------------------------------

def spi_options(shape):
    return {"cpol": shape.mode >> 1, "cpha": shape.mode & 1, "bitorder": "lsb-first" if shape.low else "msb-first", "wordsize": shape.width}



KNOWN = bytes.fromhex("01 02 03 04 05 06 0b 20 2b 2f 35 60 70 80 82 85 90 9f ab ad b1 b9 bb c1 c7 d7 d8 ef")     # of the decoder `spiflash`


def printed(orders, answers):
    """What the decoder `spiflash` prints for 8 bit words, without the lines that only name a byte. answers: the words on MISO.
    It names the maker but not the device after 9Fh, and shows a zero where nobody drives. After a command that it does not know it takes
    the next byte for a command, inside of the same select, which a memory does not. And it tells 06h and 04h again for each byte after them."""
    out = []
    for order, back in zip(orders, answers):
        first = next((k for k, word in enumerate(order.words) if word in KNOWN), None)
        if first is None:
            continue
        words, back = order.words[first:], [word or 0 for word in back[first:]]
        name, address = words[0], sum(w << 16 - 8 * k for k, w in enumerate(words[1:4]))
        if name in (0x06, 0x04):
            out += ["Command: Write enable (WREN)" if name == 6 else "Command: Write disable (WRDI)"] * len(words)
        elif name == 0x9F and len(words) < 4:
            out += [f"{what}: 0x{word:02x}" for what, word in zip(("Manufacturer ID", "Memory type"), back[1 : len(words)])]
        elif name in (0x9F, 0x90) and len(words) >= (4 if name == 0x9F else 6):
            out.append(f"Manufacturer ID: 0x{back[1 if name == 0x9F else 4]:02x}")
            out += [f"Memory type: 0x{back[2]:02x}"] * (name == 0x9F) + [f"Device ID: 0x{back[3 if name == 0x9F else 5]:02x}"]
            if name == 0x90 and address & 1:               # then the device comes first
                out[-2:] = [f"Device ID: 0x{back[4]:02x}", f"Manufacturer ID: 0x{back[5]:02x}"]
        elif name == 0x20 and len(words) == 4:
            out.append(f"Erase sector {address} (0x{address:06x})")
        elif name in (0x02, 0x03, 0x0B):
            data = {0x02: words[4:], 0x03: back[4:], 0x0B: back[5:]}[name]
            title = {0x02: "Page program", 0x03: "Read data", 0x0B: "Fast read data"}[name]
            if data:
                out.append(f"{title} (addr 0x{address:06x}, {len(data)} bytes): " + " ".join(f"{b:02x}" for b in data))
    return out


def shown(lines):
    """The lines of the decoder that `printed` knows."""
    return [line for line in lines if re.match(r"Command: Write (en|dis)able|Manufacturer ID: |Memory type: |Device ID: |Erase sector |.*\(addr 0x", line)]
