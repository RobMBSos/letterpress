# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The bench for tools/core/uart.py, by the author of uart_model.py. The program is of the other author and a black box
here: only its host note was read. A check prints "POINT <number> ... yes" or "no", the numbers are those of uart_scope.md.
"note" is a claim of the host note, "beyond" is a measurement outside of what the sheet asks. bench.sh runs it.

A far end (uart_model.wave or Talker) drives RXD, uart_model.read judges TXD, and the host reads the ring as the host note
says. Unless a test says otherwise both directions run at once, each with its own bytes, start and rate."""

from bisect import bisect_right
from collections import namedtuple

import cocotb
from cocotb.triggers import First, Timer

from bench_common import MS, US, WRONG, Points, Record, answer, draw, fresh, keep, long_test, ps, same, stop, until
from chip import CONTROL, DATA, MAILBOX
from core import uart as program
from standards import Wrong, need
import uart_model as model
from uart_model import FORMS, Format, Item

TX, RX, WORDS, RING = 0, 64, 512, 256                      # where the host note has them
ORDERS = 128                                               # eight places for orders, in turn. The note leaves the place to the host
MAIL = 3.4 * US                                            # one word into a mailbox over SPI
N81 = Format(8, "none", 1)
Heard = namedtuple("Heard", "trace end asked got want begin", defaults=(0,))    # TXD, when the record ended, and what was sent and heard


class Overrun(Wrong):
    pass


def name(form):
    return f"{form.bits}{form.parity[0].upper()}{form.stop}"


def some(rng, form, count):
    """Good bytes without gaps. The first ones are the hardest: no edge, all edges."""
    full = (1 << form.bits) - 1
    values = [0, full, 0x155 & full, 0xAA & full, 1, full >> 1][:count]
    return values + [rng.randrange(full + 1) for _ in range(count - len(values))]


def given(values):
    return [Item("byte", value) for value in values]


def hurt(rng, form, count):
    """Point 7 and 8: good bytes with all damages between them. After a parity or a framing error the wire is high for 2 bit
    times, after a break for 1, and never for longer than that, so that the next byte comes as early as the sheet allows."""
    items = []
    kinds = ["framing", "break", "glitch", *(["parity"] if form.parity != "none" else [])]
    order = kinds + [rng.choice(kinds) for _ in range(count - len(kinds))]
    rng.shuffle(order)
    for kind in order:
        items.append(Item("byte", rng.randrange(1 << form.bits), 1 if kind == "glitch" else 0))
        value = rng.randrange(1, 1 << form.bits)
        if kind == "parity":
            items.append(Item(kind, value, max(0, 2 - form.stop)))
        elif kind == "framing":
            items.append(Item(kind, value, 2 - (form.stop - 1)))
        elif kind == "break":
            items.append(Item(kind, model.before(form) + form.stop + rng.choice((0.1, rng.uniform(0.1, 2), rng.uniform(2, 60))), 1))
        else:
            items.append(Item(kind, rng.choice((0.25, rng.uniform(0.02, 0.25))), 1))
    return items + given(some(rng, form, 3))


class Port:
    """The chip with both programs, and the host that uses it as the host note says."""

    def __init__(self, dut, rng):
        self.dut, self.rng, self.level, self.chip, self.sick, self.slot = dut, rng, 0x1F, None, False, 0

    def drive(self, bit, level):
        self.level = self.level & ~(1 << bit) | level << bit
        self.dut.__getattr__("in").value = self.level

    def out(self, bit):
        return int(self.dut.uo_out.value) >> bit & 1

    async def open(self, form, baud, flow=False):
        self.chip, self.flow, self.level, self.sick = await fresh(self.dut), flow, 0x1F, False
        if flow:
            self.drive(1, 0)
        await self.pages(form, baud)
        self.size = [await self.chip.load(0, program.sender(9, 9) if flow else program.sender(), {"BASE": TX}),
                     await self.chip.load(1, program.receiver(8, 9) if flow else program.receiver(), {"BASE": RX, "RING": RING})]  # fmt: skip
        await self.start()

    async def pages(self, form, baud):
        self.form, self.baud, self.bit = form, baud, 1e12 / baud
        self.frame = (model.before(form) + form.stop) * self.bit
        tx, rx = program.config(baud, bits=form.bits, kind=form.parity, stops=form.stop, broken=WRONG)
        await self.chip.write(DATA, TX, tx + rx)

    async def start(self):
        """After this the far end may send at once: the host note asks for 25 us and two bit times."""
        await self.chip.run(3)
        self.consumer, self.old = 0, []
        await Timer(round(25 * US + 2 * self.bit), "ps")

    async def change(self, form, baud):
        """Point 12, without a load. After a test that went wrong everything starts again."""
        if self.sick or self.chip is None:
            return await self.open(form, baud)
        await self.drain()
        await self.chip.write(CONTROL, 0, [0])
        await self.pages(form, baud)
        await self.start()

    async def drain(self):
        """The new words of the ring, as the host note reads it."""
        count = (await self.chip.read(DATA, RX + 61))[0]
        new = count - self.consumer & 0xFFFF
        if new > 256:
            raise Overrun(f"overrun: {new} words were not read")
        words, at = [], self.consumer & 255
        for first, size in ((at, min(new, 256 - at)), (0, max(0, new - 256 + at))):
            if size:
                words += await self.chip.read(DATA, RING + first, size)
        if new and (await self.chip.read(DATA, RX + 61))[0] - self.consumer & 0xFFFF > 256:
            raise Overrun("overrun while the host was reading")
        self.consumer = self.consumer + new & 0xFFFF
        self.old += words
        return new

    async def rest(self, when, read=True):
        """Reads the ring until `when`."""
        pace = max(self.frame, 40 * US)
        while ps() < when:
            if read:
                await self.drain()
            await until(min(when, ps() + pace))

    def told(self):
        """What came since the last call, as [(kind, value), ...]."""
        words, self.old = self.old, []
        pairs = [program.received(word, self.form.bits, self.form.parity) for word in words]
        return [(error or "byte", value) for value, error in pairs]

    async def describe(self, address, count):
        """Writes an order into the data memory. Its place is what goes into the mailbox."""
        self.slot = (self.slot + 1) % 8
        await self.chip.write(DATA, ORDERS + 2 * self.slot, program.order(address, count))
        return ORDERS + 2 * self.slot

    async def empty(self):
        """The note: poll the input box empty before each word."""
        while (await self.chip.status())["in"] & 1:
            pass

    async def order(self, address, count):
        place = await self.describe(address, count)
        await self.empty()
        await self.chip.write(MAILBOX, 0, [place])

    async def ask(self, address, count, read=True):
        """Sends a block and waits for its reply."""
        await self.order(address, count)
        longest = 1.1 * max(self.frame, 17 * self.bit) * self.length + 200 * US
        end = ps() + longest
        while not (await self.chip.status())["out"] & 1:
            need(ps() < end, f"no reply to a block of {count} words after {longest / US:.0f} us")
            await self.rest(min(end, ps() + max(self.frame, 40 * US)), read)
        back = (await self.chip.read(MAILBOX, 0))[0]
        need(back == address + count, f"the reply to a block is {back}, {address + count} is the address after it")

    async def play(self, trace):
        for when, level in trace:
            await until(when)
            self.drive(0, level)

    async def duplex(self, blocks, items, error=0.0, pause=0.0, read=True, tape=None, repeat=1):
        """Sends blocks of values, or ("break", bit times), with up to `pause` bits between them, while the far end sends items.
        Gives a Heard. `read` False: the host reads nothing before the end."""
        form, bit = self.form, self.bit
        words, spots, asked = [], [], []
        for block in blocks:
            begin = len(words)
            for value in block:
                if isinstance(value, tuple):
                    words += program.send_break(value[1], form.bits, form.parity, form.stop)
                    asked.append(("break", None))
                else:
                    words.append(program.frame(value, form.bits, form.parity, form.stop))
                    asked.append(("byte", value))
            spots.append((WORDS + begin, len(words) - begin))
        need(len(words) <= 512, "the test asks for too many words")
        self.length = max([size for _, size in spots], default=0) + 20
        if words:
            await self.chip.write(DATA, WORDS, words)
        self.old, self.sick = [], True
        record = Record((self.dut.uo_out,), lambda: self.out(2))
        slow = tape and self.baud < 9000
        reel = await keep.start(self.dut) if tape and not slow else None
        begin = ps() + self.rng.randrange(round(3 * bit)) + 1
        trace = model.wave(form, self.baud, items, error, begin) if items else []
        far = cocotb.start_soon(self.play(trace))
        try:
            await Timer(self.rng.randrange(round(3 * bit)) + 1, "ps")
            for _ in range(repeat):
                for address, count in spots:
                    if pause:
                        await self.rest(ps() + self.rng.uniform(0, pause) * bit, read)
                    await self.ask(address, count, read)
            if trace:
                await self.rest(trace[-1][0], read)
            await self.rest(ps() + 2 * self.frame + 20 * US, read)
            await self.drain()
        finally:
            far.cancel()
            self.drive(0, 1)
            sent, end = record.stop(), ps()
            got = self.told()
            judges = []
            if reel:
                judges = [*self.judges(keep.sent(8), [Item(*pair) for pair in asked] * repeat), *self.judges(keep.heard(8), items)]
            await stop(self.dut, reel, f"uart {tape}", judges, max(1, int(60e6 / self.baud / 40)))
        self.sick = False
        return Heard(sent, end, asked * repeat, got, model.told(items), begin)

    def judges(self, channel, items):
        """Point 13. Good traffic is read together with all errors, so an error that is not there would be a line too many."""
        options = {"rx": channel, **model.judge(self.form, self.baud)}
        rows = dict(zip(("rx-data", "rx-warnings", "rx-break"), model.printed(items, self.form)))
        rows["rx-parity-err"] = ["Parity error"] * sum(i.kind == "parity" or i.kind == "break" and self.form.parity in ("odd", "mark") for i in items)
        if any(rows[row] for row in rows if row != "rx-data"):
            asked = [(row, lines) for row, lines in rows.items() if lines]
        else:
            asked = [("rx-data:rx-warnings:rx-break:rx-parity-err", rows["rx-data"])] if items else []
        return [{"stack": [["uart", options]], "show": f"uart={row}", "expect": lines} for row, lines in asked]

    def sent(self, heard, tight=False):
        """Points 3 and 9, and 6 if it is `tight`. Gives the frames."""
        frames = model.read(heard.trace, self.form, self.baud, heard.end)
        same([(frame.kind, frame.value) for frame in frames], heard.asked)
        if tight and len(frames) > 1:
            longest = max(model.gaps(frames, self.baud))
            need(longest < 1, f"{longest:.2f} bits of silence between two frames of a block")
        return frames


async def both(port, point, title, blocks, items, tight=False, soft=False, **options):
    """One run and its two points. If the run itself stops, for example with an overrun, both are a no."""
    try:
        heard, why = await port.duplex(blocks, items, **options), None
    except Wrong as error:
        heard, why = None, error
    if blocks:
        with point(f"{title}, sent", soft):
            if why:
                raise why
            port.sent(heard, tight)
    if items:
        with point(f"{title}, heard", soft):
            if why:
                raise why
            try:
                same(heard.got, heard.want)
            except Wrong:
                place(port, heard, items, options.get("error", 0))
                raise
    return heard


def place(port, heard, items, error):
    """Tells in the log what the far end sent around the first thing that the host got wrong, with its times."""
    wrong = next((k for k, (a, b) in enumerate(zip(heard.got, heard.want)) if a != b), min(len(heard.got), len(heard.want)))
    at, count, lines, bit = heard.begin + 2 * 1e12 / port.baud, 0, [], port.bit / (1 + error)
    for item in items:
        long = sum(length for _, length in model.steps(port.form, item))
        if wrong - 2 <= count <= wrong + 1:
            lines.append(f"{item.kind} {item.value if item.kind in ('glitch', 'break') else hex(item.value)} from {at / US:.4f} us, then high {item.gap:.3f} bits")
        at += long * bit
        count += item.kind != "glitch"
    port.dut._log.info(f"MEASURED {name(port.form)} at {port.baud:.0f} baud, far end {100 * error:+.2f} %, the first wrong is number {wrong}, "
                       f"got {heard.got[wrong : wrong + 2]}, the wire was: {' | '.join(lines)}")  # fmt: skip


async def everything(port, point, title, rng, baud, count, less, eye=5 / 16, soft=False):
    """All that has to hold at one rate, in formats of 5 to 11 bits before the stop bit."""
    forms = [N81, Format(5, "none", 1), Format(9, "odd", 1), rng.choice(FORMS)]
    if baud < 5000:
        forms = [N81, forms[3]]
    for k, form in enumerate(forms):
        many = less if k else count
        await port.change(form, baud)
        off = model.tolerance(form, eye)
        for error in (off, -off):
            text = f"{title} {name(form)}, {many} without a gap, far end {100 * error:+.2f} %"
            await both(port, point, text, [some(rng, form, many)], given(some(rng, form, many)), tight=True, soft=soft, error=error, tape=k < 2 and text)
        items = [item._replace(gap=rng.uniform(0, 6)) for item in given(some(rng, form, less))]
        values = some(rng, form, less)
        half = less // 2
        await both(port, point, f"{title} {name(form)}, {less} with gaps", [values[:half], values[half:]], items, soft=soft,
                   error=rng.uniform(-off, off), pause=6)  # fmt: skip
        if k == len(forms) - 1 or k == 0 and baud > 5000:
            rough = hurt(rng, form, 4 if baud < 5000 else 8)
            values = some(rng, form, 4)
            values[2:2] = [("break", rng.randrange(1, 40))]
            await both(port, point, f"{title} {name(form)}, damages and breaks", [values], rough, soft=soft, error=rng.uniform(-off, off))


# ---- Formats and rates -------------------------------------------------------------------------------

@cocotb.test()
@cocotb.parametrize(bits=[5, 6, 7, 8, 9])
async def uart_formats(dut, bits):
    """All 75, one after the other without a load."""
    point, rng = Points(dut), draw(f"formats {bits}")
    port = Port(dut, rng)
    for form in rng.sample([f for f in FORMS if f.bits == bits], 15):
        await port.change(form, 3e6)
        text = f"1 {name(form)} at 3 Mbaud"
        await both(port, point, text, [some(rng, form, 40)], given(some(rng, form, 40)), tight=True, tape=text)
    point.end()


@cocotb.test()
@cocotb.parametrize(baud=[9600, 115200, 1_000_000, 3_000_000])
async def uart_rates(dut, baud):
    point, rng = Points(dut), draw(f"rates {baud}")
    await everything(Port(dut, rng), point, f"2 {baud} baud", rng, baud, 256, 24 if baud < 20_000 else 60)
    point.end()


@cocotb.test()
@cocotb.parametrize(case=[0, 1, 2, 3])
async def uart_any_rate(dut, case):
    """Rates that nobody chose, from 10 000 baud up. uart_slow and uart_classic have others below."""
    point, rng = Points(dut), draw(f"any rate {case}")
    baud = round(3e6 * (10_000 / 3e6) ** rng.uniform(case / 4, (case + 1) / 4))
    await everything(Port(dut, rng), point, f"2 {baud} baud", rng, baud, 256 if baud > 100_000 else 100, 24)
    point.end()


@cocotb.test()
@cocotb.parametrize(baud=[300, 1200])
async def uart_slow(dut, baud):
    """Little content. uart_long has the 256 bytes."""
    point, rng = Points(dut), draw(f"slow {baud}")
    await everything(Port(dut, rng), point, f"2 {baud} baud", rng, baud, 6 if baud == 300 else 24, 4 if baud == 300 else 10)
    point.end()


@cocotb.test()
async def uart_classic(dut):
    """The usual rates between, some that are next to the 19200 where the host note changes its way, and random ones."""
    point, rng = Points(dut), draw("classic")
    port, shifts = Port(dut, rng), []
    rates = [2400, 4800, 14400, 19199, 19200, 19201, 31250, 38400, 57600, 74880, 230400, 250000, 460800, 921600, 1_500_000, 2_000_000,
             2_500_000, 2_999_999, *(round(3e6 * 0.001 ** rng.random()) for _ in range(12))]  # fmt: skip
    for baud in rates:
        form = rng.choice([f for f in FORMS if f.stop == 1])
        await port.change(form, baud)
        off = rng.choice((-1, 1)) * model.tolerance(form)
        count = 12 if baud > 4000 else 10
        heard = await both(port, point, f"2 {baud} baud {name(form)}, far end {100 * off:+.2f} %", [some(rng, form, count)],
                           given(some(rng, form, count)), tight=True, error=off)  # fmt: skip
        if heard and not WRONG:
            with point(f"3 the rate of the chip at {baud} baud"):
                frames = port.sent(heard)
                real = model.speed(frames, baud) or 1e12 * sum(f.bits for f in frames[:-1]) / (frames[-1].ps - frames[0].ps)
                shifts.append((100 * (real / baud - 1), baud))
                need(abs(real / baud - 1) <= 0.01, f"{100 * (real / baud - 1):+.3f} % off")
    if shifts:
        dut._log.info(f"MEASURED the rate of the chip is from {min(shifts)} to {max(shifts)}, as (% off, baud)")
    point.end()


# ---- What the far end may do -------------------------------------------------------------------------

@cocotb.test()
@cocotb.parametrize(n=[6, 7, 8, 9, 10, 11])
async def uart_tolerance(dut, n):
    """The two ends of the tolerance, with 1 stop bit, where it is hardest."""
    point, rng = Points(dut), draw(f"tolerance {n}")
    port, forms = Port(dut, rng), [f for f in FORMS if model.before(f) == n and f.stop == 1]
    for baud, count in ((3e6, 200), (2.7e6, 100), (1e6, 200), (rng.uniform(1.5e5, 2.9e6), 200), (115200, 40)):
        for form in rng.sample(forms, min(len(forms), 3)):
            await port.change(form, baud)
            for error in (model.tolerance(form), -model.tolerance(form)):
                await both(port, point, f"4 n={n} {name(form)} at {baud:.0f} baud, far end {100 * error:+.2f} %", [some(rng, form, count)],
                           given(some(rng, form, count)), error=error)  # fmt: skip
    point.end()


@cocotb.test()
@cocotb.parametrize(case=[0, 1, 2, 3, 4, 5])
async def uart_many(dut, case):
    """Point 4 with 2000 bytes without a gap for each end, added after a byte was wrong at 2 938 656 baud and +3.29 % in a run where
    the first one had been right: how the edges meet the clock of the chip decides it, and that needs many bytes."""
    point, rng = Points(dut), draw(f"many {case}")
    port = Port(dut, rng)
    rates = [3e6, 2938656, 1e6 * rng.uniform(2.7, 3), 1e6 * rng.uniform(2.7, 3), 1e6 * rng.uniform(2, 2.7), 1e6 * rng.uniform(1, 2)]
    for form in (N81, rng.choice([f for f in FORMS if f.stop == 1])):
        baud = round(rates[case])
        await port.change(form, baud)
        for error in (model.tolerance(form), -model.tolerance(form)):
            items = given(some(rng, form, 2000))
            heard = await both(port, point, f"4 {name(form)} at {baud} baud, 2000 bytes without a gap, far end {100 * error:+.2f} %", [], items, error=error)
            if heard and heard.got != heard.want:
                parts = sum(a != b for a, b in zip(heard.got, heard.want)) if len(heard.got) == len(heard.want) else "more than one, and the count is wrong"
                await port.change(form, baud)
                best = await edge(port, rng, 1 if error > 0 else -1, 2000)
                dut._log.info(f"MEASURED {name(form)} at {baud} baud: 2000 bytes are right only up to {100 * best:+.2f} %")
                dut._log.info(f"MEASURED {len(heard.got)} of 2000 came, wrong are {parts}, errors told: {sum(kind != 'byte' for kind, _ in heard.got)}")
    point.end()


@cocotb.test()
@cocotb.parametrize(part=[0, 1, 2, 3])
async def uart_map(dut, part):
    """Point 4 over the rates from 1 to 3 Mbaud, 1000 bytes of 8N1 for each end. Added after the first run, as uart_many."""
    point, rng = Points(dut), draw(f"map {part}")
    port = Port(dut, rng)
    lines = []
    for k in range(part, 41, 4):
        baud = 1_000_000 + 50_000 * k
        await port.change(N81, baud)
        for error in (model.tolerance(N81), -model.tolerance(N81)):
            with point(f"4 8N1 at {baud} baud, 1000 bytes without a gap, far end {100 * error:+.2f} %"):
                heard = await port.duplex([], given(some(rng, N81, 1000)), error)
                bad = sum(kind != "byte" for kind, _ in heard.got)
                lines.append((baud, round(100 * error, 2), len(heard.got), bad))
                same(heard.got, heard.want)
    dut._log.info(f"MEASURED as (baud, far end in %, bytes of 1000 that came, errors told): {[line for line in lines if line[2:] != (1000, 0)]}, all others are right")
    point.end()


@cocotb.test()
@cocotb.parametrize(part=[0, 1])
async def uart_rate_map(dut, part):
    """Point 3: how far the rate of the chip is off, over many rates. Added after 2.7 Mbaud was +1.05 % off in one of three runs."""
    point, rng = Points(dut), draw(f"rate map {part}")
    port, found = Port(dut, rng), []
    for baud in [*(1_000_000 + 40_000 * k + 20_000 * part for k in range(50)), *(round(1e6 * 0.02 ** rng.random()) for _ in range(12))]:
        await port.change(N81, baud)
        with point(f"3 the rate of the chip at {baud} baud"):
            heard = await port.duplex([some(rng, N81, 30)], [])
            falls, bit = [when for when, level in heard.trace[1:] if not level], 1e12 / baud
            starts = [falls[0]]                             # the start edges by themselves: the judge would stop at the first edge that is too far
            for when in falls:
                if when > starts[-1] + 9.6 * bit:
                    starts.append(when)
            off = 100 * (10 * bit * (len(starts) - 1) / (starts[-1] - starts[0]) - 1)
            found.append((round(off, 3), baud))
            port.sent(heard)
    dut._log.info(f"MEASURED the rate of the chip as (% off, baud): {sorted(found)[:6]} to {sorted(found)[-12:]}")
    point.end()


async def edge(port, rng, sign, count, step=0.0025):
    """How far the far end may be off without an error, in steps: from what the sheet asks outwards, or inwards if that is wrong."""
    async def right(k):
        items = given(some(rng, port.form, count))
        try:
            heard = await port.duplex([], items, sign * k * step)
            same(heard.got, heard.want)
            return True
        except Wrong:
            await port.change(port.form, port.baud)
            return False

    k = int(model.tolerance(port.form) / step)
    if await right(k):
        while k < 60 and await right(k + 1):
            k += 1
        return sign * k * step
    while k and not await right(k - 1):
        k -= 1
    return sign * max(0, k - 1) * step


@cocotb.test()
@cocotb.parametrize(case=[0, 1, 2, 3])
async def uart_limits(dut, case):
    """The true limits of point 4, measured in steps of 0.25 %."""
    point, rng = Points(dut), draw(f"limits {case}")
    port = Port(dut, rng)
    by_bits = [Format(5, "none", 1), Format(6, "none", 1), Format(7, "none", 1), N81, Format(8, "even", 1), Format(9, "odd", 1)]
    for form, baud, count in ([(f, 3e6, 64) for f in by_bits], [(f, 1e6, 64) for f in by_bits], [(N81, 115200, 64), (Format(9, "odd", 1), 115200, 40)],
                              [(N81, 19200, 24), (N81, 9600, 16)])[case]:  # fmt: skip
        await port.change(form, baud)
        ends = [await edge(port, rng, sign, count) for sign in (-1, 1)]
        want = model.tolerance(form)
        dut._log.info(f"MEASURED {name(form)} at {baud:.0f} baud: {count} bytes are right from {100 * ends[0]:+.2f} to {100 * ends[1]:+.2f} %, "
                      f"{100 * want:.2f} are asked")  # fmt: skip
        with point(f"4 the true limit of {name(form)} at {baud:.0f} baud"):
            need(min(-ends[0], ends[1]) >= want - 0.0025, f"right only from {100 * ends[0]:+.2f} to {100 * ends[1]:+.2f} %")
        if case == 0 and form == N81:
            with point("note: the first errors of 8N1 at 3 Mbaud are at -4.5 and +5 %"):
                need(ends[0] <= -0.04 and ends[1] >= 0.045, f"right only from {100 * ends[0]:+.2f} to {100 * ends[1]:+.2f} %")
    point.end()


@cocotb.test()
async def uart_duplex(dut):
    """Points 5 and 6 with more bytes than the ring has, while the host reads it."""
    point, rng = Points(dut), draw("duplex")
    port = Port(dut, rng)
    for form, baud in ((N81, 3e6), (Format(5, "none", 1), 3e6), (rng.choice(FORMS), 3e6), (rng.choice(FORMS), rng.uniform(5e5, 3e6))):
        await port.change(form, baud)
        for _ in range(2):
            error = rng.uniform(-1, 1) * model.tolerance(form)
            await both(port, point, f"6 {name(form)} at {baud:.0f} baud, 512 each way without a gap, far end {100 * error:+.2f} %",
                       [some(rng, form, 512)], given(some(rng, form, 700)), tight=True, error=error, tape="duplex")  # fmt: skip
    point.end()


@cocotb.test()
async def uart_gaps(dut):
    """Point 5 and the second half of 6: blocks and bytes at any moment."""
    point, rng = Points(dut), draw("gaps")
    port = Port(dut, rng)
    for baud in (3e6, 3e6, 3e6, 1e6, rng.uniform(2e5, 3e6), 115200):
        form = rng.choice(FORMS)
        await port.change(form, baud)
        count = 60 if baud < 2e5 else 200
        blocks = []
        while sum(map(len, blocks)) < count:
            blocks.append(some(rng, form, 6)[rng.randrange(6) :] + [rng.randrange(1 << form.bits) for _ in range(rng.choice((0, 0, 1, 5, 30)))])
        items = [item._replace(gap=rng.choice((0, rng.uniform(0, 1), rng.uniform(0, 3), rng.uniform(0, 40)))) for item in given(some(rng, form, count))]
        error = rng.uniform(-1, 1) * model.tolerance(form)
        await both(port, point, f"5 {name(form)} at {baud:.0f} baud, {len(blocks)} blocks and {count} bytes at any moment, far end {100 * error:+.2f} %",
                   blocks, items, error=error, pause=20, tape="gaps")  # fmt: skip
    point.end()


# ---- Damages, breaks, glitches -----------------------------------------------------------------------

@cocotb.test()
@cocotb.parametrize(bits=[5, 6, 7, 8, 9])
async def uart_damage(dut, bits):
    """Point 7 in every format, at 3 Mbaud and at another rate."""
    point, rng = Points(dut), draw(f"damage {bits}")
    port = Port(dut, rng)
    for form in [f for f in FORMS if f.bits == bits]:
        for baud in (3e6, 3e6 * 0.03 ** rng.random()):
            await port.change(form, baud)
            items = hurt(rng, form, 12)
            text = f"7 {name(form)} at {baud:.0f} baud, damages"
            await both(port, point, text, [some(rng, form, 6)], items, error=rng.uniform(-1, 1) * model.tolerance(form))
            plain = [item for item in hurt(rng, form, 6) if item.kind != "glitch"]
            await both(port, point, text + " for sigrok", [], plain, tape=text)
    point.end()


@cocotb.test()
async def uart_break_length(dut):
    """7 c: told once, however long it is. A zero with a low stop bit and nothing more is a break too, as the sheet has it."""
    point, rng = Points(dut), draw("long break")
    port = Port(dut, rng)
    for form, baud in ((N81, 3e6), (Format(9, "odd", 2), 1e6), (rng.choice(FORMS), 115200)):
        await port.change(form, baud)
        for long in (model.before(form) + 1.1, 100, 1000 if baud > 5e5 else 200, 5000 if baud > 5e5 else 300):
            items = [*given(some(rng, form, 2)), Item("break", long, 1), *given(some(rng, form, 3))]
            await both(port, point, f"7 c {name(form)} at {baud:.0f} baud, a break of {long:.1f} bits", [], items)
    await port.change(Format(8, "even", 1), 3e6)
    items = [Item("parity", rng.randrange(256)) if k & 1 else Item("byte", rng.randrange(256)) for k in range(20)]
    await both(port, point, "beyond: the next byte directly after the stop bit of a parity error", [], items, soft=True)
    point.end()


@cocotb.test()
async def uart_glitch(dut):
    """Point 8, and the widest low pulse that is no start."""
    point, rng = Points(dut), draw("glitch")
    port = Port(dut, rng)
    for baud in (3e6, 1e6, 115200, rng.uniform(2e4, 3e6), 9600):
        form = rng.choice(FORMS)
        await port.change(form, baud)
        items = given(some(rng, form, 1))
        for k in range(12 if baud < 2e4 else 60):
            items[-1] = items[-1]._replace(gap=rng.choice((0, 1, rng.uniform(0, 5))))
            items += [Item("glitch", rng.choice((0.25, 0.24, rng.uniform(0.01, 0.25))), rng.choice((1, rng.uniform(1, 12)))), *given([rng.randrange(1 << form.bits)])]
        await both(port, point, f"8 {name(form)} at {baud:.0f} baud, pulses of up to 1/4 bit", [some(rng, form, 6)], items)
    for baud in (3e6, 1e6, 115200):
        await port.change(N81, baud)
        width = 0
        for k in range(26, 100, 2):
            items = [i for v in some(rng, N81, 8) for i in (Item("byte", v, 2), Item("glitch", k / 100, 12))] + given([0x5A])
            try:
                heard = await port.duplex([], items)
                same(heard.got, heard.want)
            except Wrong:
                break
            width = k
        dut._log.info(f"MEASURED at {baud:.0f} baud a low pulse of up to {width or 25} % of a bit is no start")
        port.sick = True
    point.end()


@cocotb.test()
@cocotb.parametrize(kind=["break", "framing", "parity", "glitch"], baud=[3_000_000, 1_000_000, 115_200])
async def uart_after(dut, kind, baud):
    """7 d and 8 for each damage alone, added after the first run. The next byte comes as early as the sheet allows, 40 times
    with other phases, and at the ends of the tolerance. Then it is measured how early the byte may come."""
    point, rng = Points(dut), draw(f"after {kind} {baud}")
    port = Port(dut, rng)
    forms = [f for f in FORMS if f.stop == 1 and (f.parity != "none" or kind != "parity")]
    number, silence = ("8", 1) if kind == "glitch" else ("7 d", {"break": 1, "framing": 2, "parity": 1}[kind])

    def items(form, value, gap):
        out = []
        for _ in range(40):
            data = rng.randrange(1, 1 << form.bits) if kind in ("framing", "parity") else value
            out += [Item(kind, data, gap), Item("byte", rng.randrange(1 << form.bits), 3 + rng.random())]
        return out

    for form in [Format(8, "even", 1) if kind == "parity" else N81, *rng.sample(forms, 3)]:
        n = model.before(form)
        values = {"break": (n + 1.1, n + 1.5, n + 2, 3 * n), "glitch": (0.05, 0.25)}.get(kind, (0,))
        await port.change(form, baud)
        off = model.tolerance(form)
        for value in values:
            text = f"{kind}{f' of {value:.2f} bits' if value else ''}"
            for error in (off, 0.0, -off):
                await both(port, point, f"{number} {name(form)} at {baud} baud, {silence} bit after a {text}, far end {100 * error:+.2f} %", [],
                           items(form, value, silence), error=error)  # fmt: skip
        for error in (off, 0.0, -off) if baud > 200_000 else ():
            least = None
            for k in range(int(20 * silence) + 8, 2, -1):
                heard = await port.duplex([], items(form, values[0], k / 20), error)
                if heard.got != heard.want:
                    break
                least = k / 20
            dut._log.info(f"MEASURED {name(form)} at {baud} baud, far end {100 * error:+.2f} %: the byte after a {kind} is right if the wire was high "
                          f"for {least} bits or longer, {silence} is allowed")  # fmt: skip
    point.end()


@cocotb.test()
async def uart_break_out(dut):
    """Point 9."""
    point, rng = Points(dut), draw("break out")
    port = Port(dut, rng)
    for form, baud in ((N81, 3e6), (Format(5, "none", 1.5), 1e6), (Format(9, "odd", 2), 3e6), (rng.choice(FORMS), rng.uniform(3e4, 3e6)), (N81, 9600)):
        await port.change(form, baud)
        n, first, frames = model.before(form), some(rng, form, 3), None
        lengths = [1, n + 1, n + 2, n + 3, 33, rng.randrange(1, 100), *([300, 1000] if baud > 1e5 else [])]
        values = [*first]
        for long in lengths:
            values += [("break", long), rng.randrange(1 << form.bits)]
        heard = await both(port, point, f"9 {name(form)} at {baud:.0f} baud, breaks between bytes", [values], given(some(rng, form, 5)), tape="break")
        if heard:
            with point(f"9 {name(form)} at {baud:.0f} baud, the length of each break"):
                frames = port.sent(heard)
                real = [frame.bits for frame in frames if frame.kind == "break"]
                dut._log.info(f"MEASURED breaks at {baud:.0f} baud, as (asked, sent) in bits: {[(a, round(b, 2)) for a, b in zip(lengths, real)]}")
                for long, bits in zip(lengths, real):
                    need(bits >= 0.99 * max(long, n + 2), f"a break of {bits:.2f} bits, {long} were asked and a frame and one bit are {n + 2}")
    point.end()


@cocotb.test()
@cocotb.parametrize(bits=[5, 6, 7, 8, 9])
async def uart_values(dut, bits):
    """Point 10: every value there is, both ways."""
    point, rng = Points(dut), draw(f"values {bits}")
    port = Port(dut, rng)
    for form in rng.sample([f for f in FORMS if f.bits == bits], 3):
        await port.change(form, 3e6)
        ways = [rng.sample(range(1 << bits), 1 << bits) for _ in range(2)]
        await both(port, point, f"10 {name(form)}, all {1 << bits} values", [ways[0]], given(ways[1]), tape="values")
    point.end()


# ---- The host ----------------------------------------------------------------------------------------

@cocotb.test()
async def uart_late(dut):
    """Point 11: 256 words may wait. With more, the host finds out, and after that all goes on."""
    point, rng = Points(dut), draw("late")
    port = Port(dut, rng)
    await port.open(N81, 3e6)
    for turn in range(2):
        with point(f"11 the ring keeps 256 words, turn {turn}"):
            heard = await port.duplex([], given(some(rng, N81, 256)), read=False)
            same(heard.got, heard.want)
        for count in (257, 300, 511, 512, 513, 700):
            with point(f"11 {count} words without a read, turn {turn}"):
                try:
                    await port.duplex([], given(some(rng, N81, count)), read=False)
                except Overrun as why:
                    need(f" {count} words" in str(why), f"the count is wrong: {why}")
                else:
                    raise Wrong("the host did not find out")
            port.consumer = (await port.chip.read(DATA, RX + 61))[0]        # the host starts again at the end of the ring
            port.sick = False
            with point(f"11 the bytes after {count} words without a read, turn {turn}"):
                heard = await port.duplex([], given(some(rng, N81, 40)))
                same(heard.got, heard.want)
    point.end()


@cocotb.test()
async def uart_change(dut):
    """Point 12. The wire has to stay high while the host changes the rate, or the far end hears a start."""
    point, rng = Points(dut), draw("change")
    port = Port(dut, rng)
    await port.open(N81, 115200)
    for turn in range(16):
        form, baud = rng.choice(FORMS), rng.choice((9600, 115200, 3e6, 3e6 * 0.01 ** rng.random()))
        record = Record((dut.uo_out,), lambda: port.out(2))
        await port.change(form, baud)
        wire = record.stop()
        text = f"12 change {turn} to {name(form)} at {baud:.0f} baud"
        with point(f"{text}, the wire"):
            same([level for _, level in wire], [1])
        count = 6 if baud < 2e4 else 30
        await both(port, point, text, [some(rng, form, count)], given(some(rng, form, count)))
    point.end()


@cocotb.test()
async def uart_note(dut):
    """What the host note says in numbers."""
    point, rng = Points(dut), draw("note")
    port = Port(dut, rng)
    await port.open(N81, 3e6)
    with point("note: 58, 79 and 7 words of program"):
        same([*port.size, port.chip.top - sum(port.size)], [58, 79, 7])
    for error in (0.03289, -0.03289):
        await both(port, point, f"note: 256 frames of 8N1 both ways, far end {100 * error:+.3f} %", [some(rng, N81, 256)], given(some(rng, N81, 256)),
                   tight=True, error=error)  # fmt: skip
    zero = [*given([1, 2]), Item("break", 10, 2), *given([3])]
    with point("note: a zero with a low stop bit is told as a break"):
        trace = [(t, v) for t, v in model.wave(N81, 3e6, [*given([1, 2]), Item("break", 10.01, 2), *given([3])], 0, 0)]
        start = ps() + US
        await port.play([(start + t, v) for t, v in trace])
        await port.rest(ps() + 30 * US)
        await port.drain()
        same(port.told(), model.told(zero))
    for form in (Format(5, "none", 1), Format(9, "odd", 1)):
        await port.change(form, 4.5e6)
        for error in (model.tolerance(form, 3 / 16), -model.tolerance(form, 3 / 16)):
            # the note of e6e4e1f ends at 3 Mbaud, that of a3ada6e promised this
            await both(port, point, f"beyond: {name(form)} at 4.5 Mbaud, far end {100 * error:+.2f} %", [some(rng, form, 100)], given(some(rng, form, 100)), soft=True, error=error)
    await port.open(N81, 3e6, flow=True)
    with point("note: with flow control 108, 90 and 7 words of program"):
        same([*port.size, port.chip.top - sum(port.size)], [108, 90, 7])
    point.end()


@cocotb.test()
@cocotb.parametrize(baud=[3_250_000, 3_500_000, 4_000_000, 4_500_000, 5_000_000, 5_500_000, 6_000_000])
async def uart_ceiling(dut, baud):
    """The highest rate of point 2. Above 3 Mbaud the sheet asks for 3/16 bit. No test fails here, the numbers are told."""
    point, rng = Points(dut), draw(f"ceiling {baud}")
    await everything(Port(dut, rng), point, f"beyond: {baud} baud", rng, baud, 100, 40, eye=3 / 16, soft=True)
    point.end()


# ---- Flow control ------------------------------------------------------------------------------------

def held(frames, cts, form, baud):
    """Point 14 as the sheet has it: CTS# that went high before the middle of the last stop bit of a frame, and is high still,
    keeps the next frame back. After a longer silence a whole frame of CTS# high does it. Gives the longest time, in bits,
    that a frame began after CTS# went high."""
    bit, longest = 1e12 / baud, 0.0
    for last, frame in zip([None, *frames], frames):
        k = bisect_right(cts, (frame.ps, 9)) - 1
        if k < 0 or not cts[k][1]:
            continue
        rose = cts[k][0]
        need(last is None or rose >= last.ps + (last.bits - 0.5) * bit, f"a frame begins, and CTS# went high {(frame.ps - rose) / bit:.2f} bits "
             "before it, before the middle of the last stop bit")  # fmt: skip
        need(frame.ps - rose < frame.bits * bit, f"a frame begins {(frame.ps - rose) / bit:.2f} bits after CTS# went high")
        longest = max(longest, (frame.ps - rose) / bit)
    return longest


@cocotb.test()
@cocotb.parametrize(baud=[115_200, 1_000_000, 3_000_000])
async def uart_cts(dut, baud):
    point, rng = Points(dut), draw(f"cts {baud}")
    port = Port(dut, rng)
    for form in (N81, rng.choice(FORMS)):
        await port.open(form, baud, flow=True)
        bit, cts, count = port.bit, [(ps(), 0)], 40 if baud < 2e5 else 200

        def turn(level):
            port.drive(1, level)
            cts.append((ps(), level))

        async def far():
            turn(1)
            await Timer(round(100 * bit), "ps")
            turn(0)
            while True:
                for level in (1, 0):
                    await Timer(round(rng.choice((rng.uniform(0.1, 3), rng.uniform(1, 30), rng.uniform(1, 90))) * bit), "ps")
                    turn(level)

        hand = cocotb.start_soon(far())
        await Timer(1, "us")
        with point(f"14 {name(form)} at {baud} baud, {count} bytes while CTS# goes up and down"):
            try:
                heard = await cts_run(port, some(rng, form, count), given(some(rng, form, count)))
            finally:
                hand.cancel()
                turn(0)
            frames = port.sent(heard)
            longest = held(frames, cts, form, baud)
            lows = [(a, b) for (a, level), (b, _) in zip(cts, cts[1:]) if not level]
            waits = [next((f.ps - a for f in frames if a < f.ps < b), 0) for a, b in lows]
            dut._log.info(f"MEASURED at {baud} baud a frame began at most {longest:.2f} bits after CTS# went high, and at most {max(waits) / bit:.2f} bits after it went low")
            same(heard.got, heard.want)
    point.end()


async def cts_run(port, values, items):
    """A block may take much longer here."""
    port.length = 0
    ask = port.ask

    async def patient(address, count, read=True):
        port.length = 20 * count
        await ask(address, count, read)

    port.ask = patient
    try:
        return await port.duplex([values], items, tape=None)
    finally:
        port.ask = ask


class Far:
    """A far end that obeys RTS# of the chip. `extra` frames follow the one that has begun."""

    def __init__(self, port, items, error, extra):
        self.port, self.dut = port, port.dut
        self.talker = model.Talker(port.form, port.baud, items, error, ps() + round(3 * port.bit), extra)
        self.rts = Record((self.dut.uo_out,), lambda: port.out(3))
        self.over, self.begun = False, []                  # begun: when each frame began
        cocotb.start_soon(self.run())

    async def run(self):
        while not (self.talker.done or self.over):
            self.port.drive(0, self.talker.step(ps(), self.port.out(3)))
            if self.talker.sent > len(self.begun):
                self.begun.append(ps())
            due = self.talker.due
            if due is None:
                if self.talker.done:
                    return
                await self.dut.uo_out.value_change
            elif due > ps():
                await First(self.dut.uo_out.value_change, Timer(due - ps(), "ps"))

    def stop(self):
        self.over = True
        self.port.drive(0, 1)
        return self.rts.stop()


async def credit(port):
    """Tells the chip that the host has read, as the host note asks. send() waits until the mailbox is empty."""
    await port.chip.write(DATA, RX + 63, [port.consumer + 254 & 0xFFFF])
    await port.chip.send(0, 0xFFFF)


@cocotb.test()
@cocotb.parametrize(baud=[115_200, 1_000_000, 3_000_000], extra=[0, 1])
async def uart_rts(dut, baud, extra):
    """The host does not read for any time, up to several rings. Between that it sends blocks, when the sender is idle."""
    point, rng = Points(dut), draw(f"rts {baud} {extra}")
    port = Port(dut, rng)
    form = N81 if baud == 3e6 else rng.choice(FORMS)
    await port.open(form, baud, flow=True)
    count = 600 if baud < 2e5 else 1200
    with point(f"15 RTS# is low when the chip can take bytes, {baud} baud"):
        same(port.out(3), 0)
    items = given(some(rng, form, count))
    far = Far(port, items, rng.uniform(-1, 1) * model.tolerance(form), extra)
    record, asked, stops = Record((dut.uo_out,), lambda: port.out(2)), [], 0
    with point(f"15 {name(form)} at {baud} baud, {count} bytes to a host that stops, {extra} more after RTS#"):
        try:
            end = ps() + 6 * (count + 600) * port.frame
            while len(port.old) < count:
                need(ps() < end, f"{len(port.old)} of {count} bytes came, RTS# is {port.out(3)}")
                if rng.random() < 0.4:
                    await Timer(round(rng.uniform(0, 600) * port.frame), "ps")
                    stops += 1
                else:
                    await Timer(round(port.frame), "ps")
                if await port.drain():
                    await credit(port)
                if rng.random() < 0.3:
                    values = some(rng, form, 6)
                    port.length = 30
                    await port.chip.write(DATA, WORDS, [program.frame(v, form.bits, form.parity, form.stop) for v in values])
                    await port.ask(WORDS, 6, read=False)
                    asked += [("byte", v) for v in values]
            await Timer(round(3 * port.frame + 20 * US), "ps")
            await port.drain()
        finally:
            rts, wire, end = far.stop(), record.stop(), ps()
        ups = sum(level for _, level in rts)
        dut._log.info(f"MEASURED the host stopped {stops} times and RTS# went high {ups} times")
        same(port.told(), model.told(items))
        need(ups, "RTS# never went high")
        same(rts[-1][1], 0)
        port.sent(Heard(wire, end, asked, None, None))
    point.end()


@cocotb.test()
async def uart_rts_full(dut):
    """RTS# in single steps: it goes high in time, stays high while nobody reads, and goes low when there is room, also while
    CTS# holds a block of the sender."""
    point, rng = Points(dut), draw("rts full")
    port = Port(dut, rng)
    await port.open(N81, 3e6, flow=True)
    items = given(some(rng, N81, 700))
    far, waiting, more = Far(port, items, 0.0, 1), 0, 0
    with point("15 RTS# goes high while the host does not read, and stays high"):
        await Timer(round(400 * port.frame), "ps")
        up = [t for t, level in far.rts.trace if level]
        same(len(up), 1)
        same(port.out(3), 1)
    with point("15 what came until then is not lost"):
        waiting = await port.drain()
        dut._log.info(f"MEASURED {waiting} bytes were in the ring when the far end had stopped")
        same(port.told(), model.told(items[:waiting]))
    with point("15 RTS# goes low again when there is room"):
        await credit(port)
        await Timer(20, "us")
        same(port.out(3), 0)
    with point("15 RTS# goes low again when there is room, while CTS# holds the sender"):
        port.drive(1, 1)
        await Timer(10, "us")
        await port.chip.write(DATA, WORDS, [program.frame(v, 8, "none", 1) for v in range(8)])
        await port.order(WORDS, 8)
        await Timer(round(400 * port.frame), "ps")
        same(port.out(3), 1)
        more = await port.drain()
        same(port.told(), model.told(items[waiting : waiting + more]))
        await credit(port)                                 # the note of a3ada6e allows it now, that of 7230bad did not
        end = ps() + 2 * MS
        while ps() < end and port.out(3):
            await Timer(20, "us")
        need(not port.out(3), "2 ms after the host read all, RTS# is still high")
    with point("15 nothing is lost after CTS# goes low again"):
        port.drive(1, 0)
        same(await answer(port.chip, 0, 2 * MS), WORDS + 8)
        got = waiting + more
        end = ps() + 10 * MS
        while got < len(items) and ps() < end:
            if port.out(3):
                await credit(port)
            got += await port.drain()
        same(port.told(), model.told(items[waiting + more :]))
    far.stop()
    point.end()


@cocotb.test()
async def uart_held(dut):
    """Points 14 and 15 together, added for correction 1: CTS# holds two blocks, and meanwhile the host reads and tells it, several
    times. RTS# follows each time, no frame is sent, and then both blocks come in their order."""
    point, rng = Points(dut), draw("held")
    port = Port(dut, rng)
    for form, baud in ((N81, 3e6), (rng.choice(FORMS), 1e6)):
        title = f"{name(form)} at {baud:.0f} baud"
        await port.open(form, baud, flow=True)
        items = given(some(rng, form, 1100))
        far = Far(port, items, rng.uniform(-1, 1) * model.tolerance(form), 1)
        got = 0
        for turn in range(2):
            port.drive(1, 1)
            await Timer(5, "us")
            record, blocks = Record((dut.uo_out,), lambda: port.out(2)), [some(rng, form, rng.randrange(1, 9)) for _ in range(2)]
            for k, values in enumerate(blocks):
                await port.chip.write(DATA, WORDS + 16 * k, [program.frame(v, form.bits, form.parity, form.stop) for v in values])
                await port.order(WORDS + 16 * k, len(values))
            for step in range(2):
                with point(f"15 {title}: RTS# goes high and low again while CTS# holds two blocks, turn {turn}.{step}"):
                    end = ps() + round(400 * port.frame)
                    while not port.out(3) and ps() < end:
                        await Timer(5, "us")
                    same(port.out(3), 1)
                    await Timer(round(4 * port.frame), "ps")
                    got += await port.drain()
                    await credit(port)
                    end = ps() + 50 * US
                    while port.out(3) and ps() < end:
                        await Timer(1, "us")
                    same(port.out(3), 0)
            with point(f"14 {title}: both blocks come when CTS# is low again, and not before, turn {turn}"):
                low = ps()
                port.drive(1, 0)
                same([await answer(port.chip, 0, MS) for _ in range(2)], [WORDS + 16 * k + len(v) for k, v in enumerate(blocks)])
                await Timer(round(2 * port.frame), "ps")
                frames = port.sent(Heard(record.stop(), ps(), [("byte", v) for values in blocks for v in values], None, None))
                need(frames[0].ps > low, "a frame was sent while CTS# was high")
        with point(f"15 {title}: all {len(items)} bytes came"):
            end = ps() + round(3000 * port.frame)
            while got < len(items) and ps() < end:
                new = await port.drain()
                got += new
                if new:
                    await credit(port)
                await Timer(round(2 * port.frame), "ps")
            same(port.told(), model.told(items))
        far.stop()
    point.end()


# ---- Orders at any moment, added for correction 2 -----------------------------------------------------

@cocotb.test()
@cocotb.parametrize(flow=[False, True])
async def uart_starts(dut, flow):
    """Point 6 with a number: from start to start at 3 Mbaud, inside of a block, and from block to block when the order for the
    next one is there in time."""
    point, rng = Points(dut), draw(f"starts {flow}")
    port, title = Port(dut, rng), "with flow control" if flow else "plain"
    await port.open(N81, 3e6, flow=flow)
    count = 250 if flow else 400                           # with RTS# this far end would have to stop at 254
    heard = await both(port, point, f"6 {title}, 400 bytes sent while {count} come", [some(rng, N81, 400)], given(some(rng, N81, count)), tight=True, tape=f"starts {flow}")
    if heard and not WRONG:
        apart = [frame.bits + gap for frame, gap in zip(port.sent(heard), model.gaps(port.sent(heard), port.baud))]
        dut._log.info(f"MEASURED {title}, 3 Mbaud 8N1, bits from start to start in a block: {min(apart):.3f} to {max(apart):.3f}, the mean is {sum(apart) / len(apart):.3f}")
    blocks, back = [some(rng, N81, 40)[::-1] for _ in range(6)], []
    record = Record((dut.uo_out,), lambda: port.out(2))
    with point(f"6 {title}, six blocks, each ordered while the one before is sent"):
        for k, values in enumerate(blocks):
            await port.chip.write(DATA, WORDS + 40 * k, [program.frame(v, 8, "none", 1) for v in values])
        for k in range(6):
            await port.order(WORDS + 40 * k, 40)
            if k:
                back.append(await answer(port.chip, 0, MS))
        back.append(await answer(port.chip, 0, MS))
        await Timer(round(2 * port.frame), "ps")
        same(back, [WORDS + 40 * k + 40 for k in range(6)])
        frames = port.sent(Heard(record.stop(), ps(), [("byte", v) for values in blocks for v in values], None, None))
        apart = [frame.bits + gap for frame, gap in zip(frames, model.gaps(frames, port.baud))][39::40]
        dut._log.info(f"MEASURED {title}, 3 Mbaud 8N1, bits from start to start between two blocks: {min(apart):.3f} to {max(apart):.3f}")
    record.stop()
    point.end()


@cocotb.test()
@cocotb.parametrize(flow=[False, True], form=[N81, Format(5, "none", 1), Format(9, "odd", 1)])
async def uart_pace(dut, flow, form):
    """Added after the first run with correction 2: the silence between the frames of a block at many rates. No limit for it here."""
    point, rng, out = Points(dut), draw(f"pace {flow} {name(form)}"), []
    port, title = Port(dut, rng), f"{'with flow control' if flow else 'plain'}, {name(form)}"
    count = 240 if form.bits == 5 else 60                  # with 60 short frames the judge can not tell silence from slow bits
    for baud in (115_200, 250_000, 500_000, 750_000, *range(1_000_000, 2_000_000, 50_000), 2_000_000, 2_250_000, 2_500_000, 2_750_000, 3_000_000):
        await port.open(form, baud, flow=flow)
        with point(f"3 {title} at {baud} baud, {count} bytes, sent"):
            heard = await port.duplex([some(rng, form, count)], [])
            out.append((baud, round(max(model.gaps(port.sent(heard), baud)), 2)))
    if not out:
        point.end()
    dut._log.info(f"MEASURED {title}: a silence of one bit or more at {[baud for baud, silence in out if silence >= 1] or 'no rate'}")
    dut._log.info(f"MEASURED {title}, the longest silence between two frames of a block as (baud, bits): {out}")
    point.end()


@cocotb.test()
@cocotb.parametrize(part=[0, 1, 2])
async def uart_quiet(dut, part):
    """Point 6 with flow control up to the limit that uart_pace found, 1.3 Mbaud: less than one bit of silence in all formats, there,
    at 1.25 Mbaud and at two random rates below."""
    point, rng, most = Points(dut), draw(f"quiet {part}"), (0, "", 0)
    port = Port(dut, rng)
    for form in FORMS[part::3]:
        for baud in (1_300_000, 1_250_000, rng.randrange(900_000, 1_300_000), rng.randrange(900_000, 1_300_000)):
            await port.open(form, baud, flow=True)
            values = some(rng, form, 24)
            asked = form.stop != 1.5                       # point 6 is for 1 stop bit. 2 hold as well, 1.5 are measured in uart_half
            frames = None
            with point(f"3 with flow control, {name(form)} at {baud} baud, 24 bytes, sent"):
                frames = port.sent(await port.duplex([values], []))
                need(len(frames) == len(values), f"{len(frames)} frames came")
            with point(f"{'6' if asked else 'beyond:'} with flow control, {name(form)} at {baud} baud", soft=not asked):
                need(frames, "the wire could not be read")
                silence = max(model.gaps(frames, baud))
                most = max(most, (round(silence, 3), name(form), baud))
                need(silence < 1, f"{silence:.2f} bits of silence between two frames of a block")
    dut._log.info(f"MEASURED with flow control, part {part}: the longest silence is {most[0]} bits, {most[1]} at {most[2]} baud")
    point.end()


@cocotb.test()
@cocotb.parametrize(flow=[False, True], part=[0, 1])
async def uart_half(dut, flow, part):
    """Added after the first run of uart_quiet: the silence with 1.5 stop bits at 60 random rates. The sheet has no limit for it."""
    point, rng, out = Points(dut), draw(f"half {flow} {part}"), []
    port, forms = Port(dut, rng), [form for form in FORMS if form.stop == 1.5]
    for k in range(60):
        form, baud = rng.choice(forms), round([300_000, 1_000_000][part] * [10 / 3, 3][part] ** ((k + rng.random()) / 60))
        await port.open(form, baud, flow=flow)
        with point(f"3 {'with flow control' if flow else 'plain'}, {name(form)} at {baud} baud, 240 bytes, sent"):      # fewer do not tell
            frames = port.sent(await port.duplex([some(rng, form, 240)], []))      # silence from slow bits
            out.append((baud, round(max(model.gaps(frames, baud)), 2)))
    if not out:
        point.end()
    title = f"{'with flow control' if flow else 'plain'}, 1.5 stop bits, {out[0][0]} to {out[-1][0]} baud"
    dut._log.info(f"MEASURED {title}: a silence of one bit or more at {[pair for pair in out if pair[1] >= 1] or 'no rate'}")
    dut._log.info(f"MEASURED {title}: the longest silence is {max(pair[::-1] for pair in out)[0]} bits, all as (baud, bits): {out}")
    point.end()


async def step_of_orders(port, kind, phase, lag):
    """One block, and at a certain phase of its last frame the next word for the sender. Gives (refused, bits from the last start of the
    first block to the first start of the second). phase: when the word is in the mailbox, in frames after the end of the block.
    lag: from the word in the mailbox to the first start, or None to measure it."""
    chip, rng, form = port.chip, port.rng, port.form
    blocks = [some(rng, form, 12)[::-1][: rng.randrange(*size)] for size in ((6, 8), (1, 4), (1, 3))]
    if kind != "third":
        blocks.pop()
    for k, values in enumerate(blocks):
        await chip.write(DATA, WORDS + 16 * k, [program.frame(v, form.bits, form.parity, form.stop) for v in values])
    places = [await port.describe(WORDS + 16 * k, len(values)) for k, values in enumerate(blocks)]
    await port.empty()
    record = Record((port.dut.uo_out,), lambda: port.out(2))
    await chip.write(MAILBOX, 0, [places[0]])
    begin, back, refused = ps(), [], False
    if lag is None:
        await Timer(round(3 * port.frame), "ps")
        lag = next((t for t, level in record.trace if not level), begin) - begin
        phase = -3
    due = begin + lag + (len(blocks[0]) + phase) * port.frame - MAIL
    await port.empty()
    await until(due)
    if kind == "wake":
        await chip.write(MAILBOX, 0, [0xFFFF])
        await port.empty()
    await chip.write(MAILBOX, 0, [places[1]])
    if kind == "third":                                    # against the note, which promises that the host finds out
        await Timer(1 + round(rng.choice((0, rng.uniform(0, 1.5))) * port.frame), "ps")
        await chip.write(MAILBOX, 0, [places[2]])

    async def collect(until_empty=False, most=round(20 * port.frame + 200 * US)):
        end = ps() + most
        while True:
            state = await chip.status()
            if state["out"] & 1:
                back.append((await chip.read(MAILBOX, 0))[0])
            elif until_empty and not state["in"] & 1 or len(back) >= len(blocks) - refused and not until_empty:
                return
            need(ps() < end, f"{len(back)} replies to {len(blocks) - refused} orders" + (", and the mailbox stays full" if until_empty else ""))

    if kind == "third":
        full = (await chip.read(CONTROL, 3))[0] >> 1 & 1
        if port.flow and not full:
            await collect(until_empty=True)
            await Timer(1500, "ns")
            word = (await chip.read(DATA, TX + 62))[0]
            need(word in (0, places[2] + 1), f"BASE+62 is {word}, the third order is at {places[2]}")
            full = word > 0
        refused = bool(full)
    await collect()
    want = [WORDS + 16 * k + len(values) for k, values in enumerate(blocks)][: len(blocks) - refused]
    if refused:                                            # the note: clear it and send the same place again
        await chip.write(CONTROL, 3, [2])
        await chip.write(DATA, TX + 62, [0])
        await port.empty()
        await chip.write(MAILBOX, 0, [places[2]])
        refused = 0
        want.append(WORDS + 32 + len(blocks[2]))
        await collect()
        refused = True
    await Timer(round(3 * port.frame), "ps")
    wire, end = record.stop(), ps()
    same([(await chip.status())["out"] & 1, (await chip.read(CONTROL, 3))[0] >> 1 & 1], [0, 0])
    if port.flow:
        same((await chip.read(DATA, TX + 62))[0], 0)
    same(back, want)
    frames = port.sent(Heard(wire, end, [("byte", v) for values in blocks for v in values], None, None))
    first = len(blocks[0])
    return refused, (frames[first].ps - frames[first - 1].ps) / port.bit, lag


@cocotb.test()
@cocotb.parametrize(case=["second", "third", "second_flow", "third_flow", "wake_flow"], baud=[1_000_000, 3_000_000])
async def uart_orders(dut, case, baud):
    """An order, two orders at once, or a wake with an order behind it, at every phase from two frames before the end of a block to
    one after it. What the host was not told as refused comes once, in its order, and all replies are right."""
    point, rng, kind, flow = Points(dut), draw(f"orders {case} {baud}"), case.split("_")[0], case.endswith("flow")
    port, form = Port(dut, rng), N81 if baud == 3_000_000 else rng.choice(FORMS)
    await port.open(form, baud, flow=flow)
    count, bad, refused, apart = 640, [], 0, []
    with point(f"6 and 14 {kind}, {'flow control' if flow else 'plain'}, {name(form)} at {baud} baud, {count} phases"):
        phases = [-2.2 + 3.4 * (k + rng.random()) / count for k in range(count)]
        rng.shuffle(phases)
        *_, lag = await step_of_orders(port, kind, 0, None)
        for phase in phases:
            try:
                no, bits, _ = await step_of_orders(port, kind, phase, lag)
                refused += no
                apart.append((phase, bits))
            except (AssertionError, Wrong) as why:
                bad.append((phase, (str(why).splitlines() or ["?"])[0][:150]))
                if len(bad) >= 12:
                    break
                await port.open(form, baud, flow=flow)
        early, late = ([bits for phase, bits in apart if low <= phase < low + 0.8] for low in (-2.2, 0.4))
        if early and late:
            dut._log.info(f"MEASURED {kind}, {'flow control' if flow else 'plain'}, {baud} baud: {refused} of {len(apart)} third orders were refused, from start to start over the "
                          f"end of the block {min(early):.2f} to {max(early):.2f} bits with an early order, {min(late):.2f} to {max(late):.2f} with a late one")  # fmt: skip
        need(not bad, f"{len(bad)} of {len(apart) + len(bad)} phases are wrong, the first ones are {[(round(phase, 3), why) for phase, why in bad[:3]]}")
        if kind == "third":
            need(refused, "no third order was refused, so this test did not meet its case")
    point.end()


@cocotb.test()
@cocotb.parametrize(busy=[False, True], baud=[1_000_000, 3_000_000])
async def uart_credit(dut, busy, baud):
    """The host writes the limit at once and FFFFh much later, at every phase around the moment when the ring is full again. RTS# has
    to stay high then, and nothing is lost. busy: a block is sent all the time."""
    point, rng = Points(dut), draw(f"credit {busy} {baud}")
    port, form = Port(dut, rng), N81 if baud == 3_000_000 else rng.choice(FORMS)
    await port.open(form, baud, flow=True)
    items, count = given(some(rng, form, 700)), 144 if baud == 3_000_000 else 72
    far, seen, bad = Far(port, list(items), rng.uniform(-1, 1) * model.tolerance(form), 1), 0, []
    frame = (model.before(form) + form.stop) * far.talker.bit
    phases = [-3 + 6 * (k + rng.random()) / count for k in range(count)]
    rng.shuffle(phases)
    with point(f"15 {name(form)} at {baud} baud, the limit, and FFFFh at {count} phases around the full ring, {'while a block is sent' if busy else 'the sender is idle'}"):
        for phase in phases:
            title, record = f"phase {phase:+.3f} frames", None
            if busy:
                values = some(rng, form, 200)[::-1]
                await port.chip.write(DATA, WORDS, [program.frame(v, form.bits, form.parity, form.stop) for v in values])
            await port.drain()
            await port.chip.write(DATA, RX + 63, [port.consumer + 254 & 0xFFFF])
            told, limit = ps(), seen + len(port.old) + 254  # the ring is full after so many frames of the far end
            more = given(some(rng, form, max(0, 700 - len(far.talker.items))))
            items += more
            far.talker.add(*more)                          # it never runs out of them
            need(port.out(3) == 0 and len(far.begun) < limit, f"{title}: the bench came too late, {len(far.begun)} frames and the limit is {limit}")
            full = far.begun[-1] + (limit - len(far.begun) + 1) * frame
            if busy:                                       # it begins long before the ring is full and ends long after it
                place = await port.describe(WORDS, 200)
                record = Record((dut.uo_out,), lambda: port.out(2))
                await until(full - 100 * frame)
                await port.empty()
                await port.chip.write(MAILBOX, 0, [place])
                await port.empty()
            await until(full + phase * frame - MAIL)
            await port.empty()
            await port.chip.write(MAILBOX, 0, [0xFFFF])
            await until(full + 14 * frame)
            falls = [t for t, level in far.rts.trace if t > told and not level]
            if falls or not port.out(3):
                bad.append(f"{title}: RTS# is low {(falls[0] - full) / frame if falls else 0:+.2f} frames after the ring was full")
            try:
                new = await port.drain()
            except Overrun as why:
                bad.append(f"{title}: {why}")
                break
            need(new >= 254, f"{title}: only {new} words are there. {bad[-1:]}")
            got = port.told()
            same(got, model.told(items[seen : seen + len(got)]))
            seen += len(got)
            await credit(port)
            end = ps() + 100 * US
            while port.out(3):
                need(ps() < end, f"{title}: RTS# stays high after the host read all")
                await Timer(1, "us")
            if busy:
                same(await answer(port.chip, 0, 40 * MS), WORDS + 200)
                await Timer(round(2 * port.frame), "ps")
                port.sent(Heard(record.stop(), ps(), [("byte", v) for v in values], None, None))
        need(not bad, f"{len(bad)} of {count} are wrong: {'; '.join(bad[:3])}")
    far.stop()
    point.end()


# ---- Long and short ----------------------------------------------------------------------------------

@long_test()
@cocotb.parametrize(baud=[1200, 300])
async def uart_long(dut, baud):
    """Point 6 at the slowest rates: 300 baud are 9 s of the wire."""
    point, rng = Points(dut), draw(f"long {baud}")
    port = Port(dut, rng)
    await port.open(N81, baud)
    error = rng.choice((-1, 1)) * model.tolerance(N81)
    await both(port, point, f"6 {baud} baud, 256 bytes without a gap, far end {100 * error:+.2f} %", [some(rng, N81, 256)], given(some(rng, N81, 256)),
               tight=True, error=error)  # fmt: skip
    point.end()


@long_test()
async def uart_long_count(dut):
    """More than 65536 bytes each way: the count of the ring goes over its end."""
    point, rng = Points(dut), draw("long count")
    port = Port(dut, rng)
    await port.open(N81, 3e6)
    await both(port, point, "6 66 000 bytes each way", [some(rng, N81, 512)], given(some(rng, N81, 66_000)), error=0.02, repeat=129)
    point.end()


@cocotb.test()
async def uart_gates(dut):
    """The short version for the gates: a little of all points without flow control."""
    point, rng = Points(dut), draw("gates")
    port = Port(dut, rng)
    for form, baud, count in ((N81, 3e6, 24), (rng.choice([f for f in FORMS if f.parity in ("even", "odd") and f.stop > 1]), 3e6, 10),
                              (Format(9, "none", 1), 1e6, 6), (Format(5, "mark", 1), 115200, 3)):  # fmt: skip
        await port.change(form, baud)
        off = rng.choice((-1, 1)) * model.tolerance(form)
        await both(port, point, f"2 {name(form)} at {baud:.0f} baud, far end {100 * off:+.2f} %", [some(rng, form, count)], given(some(rng, form, count)),
                   tight=True, error=off, tape="gates")  # fmt: skip
        if baud == 3e6:
            values = some(rng, form, 4)
            values[2:2] = [("break", 15)]
            await both(port, point, f"7 {name(form)} at {baud:.0f} baud, damages and breaks", [values], hurt(rng, form, 5))
    for baud, items in ((3e6, [Item(kind, v, gap) for _ in range(6) for kind, v, gap in (("break", 10.1, 1), ("byte", rng.randrange(256), 3.3))]), (2938656, given(some(rng, N81, 60)))):
        await port.change(N81, baud)                       # the first program failed here
        await both(port, point, f"{'7 d breaks of 10.1 bits, 1 bit high, bytes' if baud == 3e6 else '4 60 bytes'} at {baud:.0f} baud, far end +3.29 %",
                   [], items, error=model.tolerance(N81))  # fmt: skip
    point.end()


@cocotb.test()
async def uart_gates_flow(dut):
    """The short version for the gates with CTS# and RTS#."""
    point, rng = Points(dut), draw("gates flow")
    port = Port(dut, rng)
    await port.open(N81, 3e6, flow=True)
    items = given(some(rng, N81, 300))
    far = Far(port, items, -0.03, 1)
    record, cts = Record((dut.uo_out,), lambda: port.out(2)), [(ps(), 0)]
    values = some(rng, N81, 24)
    await port.chip.write(DATA, WORDS, [program.frame(v, 8, "none", 1) for v in values])
    await port.order(WORDS, 24)
    for level in (1, 0, 1, 0):
        await Timer(rng.randrange(5 * US, 30 * US), "ps")
        port.drive(1, level)
        cts.append((ps(), level))
    with point("14 24 bytes while CTS# goes up and down"):
        same(await answer(port.chip, 0, MS), WORDS + 24)
        await Timer(10, "us")
        end = ps()
        held(port.sent(Heard(record.stop(), end, [("byte", v) for v in values], None, None)), cts, N81, 3e6)
    with point("15 300 bytes to a host that begins to read when RTS# is high"):
        end = ps() + 2 * MS
        while not port.out(3):
            need(ps() < end, "RTS# does not go high")
            await Timer(5, "us")
        await Timer(20, "us")
        await port.drain()
        await credit(port)
        await Timer(20, "us")
        same(port.out(3), 0)
        while len(port.old) < 300 and ps() < end + MS:
            await port.drain()
        same(port.told(), model.told(items))
    far.stop()
    with point("6 orders and wakes at a few phases of the last frame of a block"):
        *_, lag = await step_of_orders(port, "second", 0, None)
        for kind, phase in (("second", -0.4), ("third", -1.1), ("wake", -0.3), ("second", 0.02), ("third", -0.05)):
            await step_of_orders(port, kind, phase + rng.uniform(-0.1, 0.1), lag)
    point.end()
