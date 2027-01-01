# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The bench for tools/core/tenbase.py, by the author of tenbase_model.py. The program is of the other author and a black box here:
the host does what its host note says. A check prints "POINT <number> ... yes" or "no", the numbers are those of tenbase_scope.md.
bench.sh runs it.

The far end (tenbase_model.wave, pulse, burst) drives the pair RD, tenbase_model.read and collisions judge the pair TD. One task is the
host: it alone uses the SPI. It reads the receive ring, hands over frames, drains the completions and polls the state of the link."""

from collections import namedtuple

import cocotb
from cocotb.triggers import Timer

from bench_common import MS, NS, US, WRONG, Points, Record, draw, fresh, ps, same, until
from chip import DATA, MAILBOX
from core import tenbase as program
from standards import ethernet_frame, need
import tenbase_model as model
from tenbase_model import BIT, EVERYBODY, GAP, SHAKE, SLOT, SPOILS, STEADY, Frame, Pulse

FIRST, END, ROOM = 224, 1024, 800                          # the ring and the packets of the host share this, the host says where it is cut
DESCRIPTORS = 16                                           # as many frames may wait for the host
LATE, BAD = 65534, 65533                                   # a hit that was seen too late, and an order that is not valid
LONGEST = ((8 + 1518) * 8 + 100) * BIT + US                # no signal of the chip may last longer, jam and start of idle included
READ = 1700 * NS                                           # one word over SPI, with some room
PULSE = 16.386                                             # ms from pulse to pulse, as the host note has it
Told = namedtuple("Told", "ps data")                       # a frame that the chip told, with its check sequence, and when the host had it
Reply = namedtuple("Reply", "ps word at size")             # an answer to a frame of the host


def size_of(body):
    return (max(60, len(body)) + 4 + 1) // 2               # words in the ring


def content(rng, count, to=None, by=None):
    """A frame of `count` bytes from destination to the end of the data."""
    data = rng.choice((lambda n: rng.randbytes(n), lambda n: rng.randbytes(n), lambda n: bytes(n), lambda n: b"\xff" * n, lambda n: b"\x55" * n))
    return (bytes(to or EVERYBODY) + (by or b"\x02" + rng.randbytes(5)) + rng.choice((count - 14, 0x0800, 0x86DD)).to_bytes(2, "big") + data(1500))[:count]


class Station:
    """The chip with the four programs, its host, and the far end."""

    def __init__(self, dut, rng):
        self.dut, self.rng = dut, rng
        self.quiet = rng.choice((0, 3))                    # both levels of an equal pair are silence

    def pair(self, level):
        self.dut.__getattr__("in").value = 0x1C | {1: 1, -1: 2, 0: self.quiet}[level]

    async def open(self, group=None, filtering=True, sense=True, up=True, own=None, area=900):
        """area: the first word for packets of the host. What is below it, from 224 on, is the ring for what comes in."""
        self.chip, rng = await fresh(self.dut), self.rng
        self.pair(0)
        self.own, self.group = own or bytes([rng.randrange(256) & 0xFC | 2]) + rng.randbytes(5), group
        chip = self.chip
        self.size = [await chip.load(0, program.transmit(sense=sense)), await chip.load(1, program.receive()),
                     await chip.load(2, program.monitor(carrier=10)), await chip.load(3, program.link())]              # fmt: skip
        options = {"tx_start": area} if group is None else {"multicast": group, "tx_start": area}
        await chip.write(DATA, 0, program.config(self.own, filtering=filtering, seed=rng.randrange(1, 65536), broken=WRONG, **options))
        await chip.run(15)
        self.start = ps()
        out = self.dut.uo_out
        self.td = Record((out,), lambda: ((int(out.value) >> 2 & 1) - (int(out.value) >> 3 & 1)))
        self.sense = Record((out,), lambda: int(out.value) >> 4 & 1)
        self.said = [(self.start, 0)]                      # all that the far end put on RD
        self.head, self.seq, self.told, self.link, self.busy, self.replies = FIRST, 0, [], [], None, []
        self.queue, self.most_waiting, self.rest, self.area = [], 0, 5 * US, area
        self.hears, self.later = sense, None
        self.read_words, self.credit = 0, [(0, 0, 0)]      # (when, words, frames) that the host gave back in all
        await Timer(30, "us")
        if up:                                             # a frame brings the link up, and is not told itself
            await self.say(model.wave(content(rng, 60, self.own), ps() + US))
            await self.serve(ps() + 60 * US)
            need((await chip.read(DATA, 192))[0] == 1, "the link is not up after a good frame")
            need(not self.told, "the frame that brought the link up was told")

    # ---- The far end

    async def say(self, trace):
        """Puts a trace on RD, in its own time."""
        for when, level in trace:
            await until(when)
            self.pair(level)
            self.said.append((ps(), level))

    def talk(self, traces):
        """Many traces, beside all others. Gives the time when the last one is over."""
        whole = [step for trace in traces for step in trace]
        cocotb.start_soon(self.say(whole))
        return whole[-1][0]

    # ---- The host

    async def look(self, most=99, orders=True):
        """One turn of the host note: the ring, the state of the link, the mailbox of the sender. most: so many frames are read."""
        chip, begin = self.chip, ps()
        count = (await chip.read(DATA, 202))[0]
        self.most_waiting = max(self.most_waiting, count - self.seq & 0xFFFF)
        old = self.seq
        while self.seq != count and most:
            n = (await chip.read(DATA, 208 + (self.seq & 15)))[0]
            need(n <= 2 * ROOM, f"a length of {n} is told")
            words, left = [], (n + 1) // 2
            while left:
                some = min(left, self.area - self.head)
                words += await chip.read(DATA, self.head, some)
                self.head, left = self.head + some, left - some
                if self.head == self.area:
                    self.head = FIRST
            self.seq = self.seq + 1 & 0xFFFF
            self.told.append(Told(ps(), b"".join(word.to_bytes(2, "little") for word in words)[:n]))
            self.read_words, most = self.read_words + (n + 1) // 2, most - 1
            if self.rng.random() < 0.5:                    # after one frame or after some
                await self.give_back()
                old = self.seq
        if old != self.seq:
            await self.give_back()
        self.read_up_to = begin                            # all that was told before is read
        up = (await chip.read(DATA, 192))[0]
        if not self.link or self.link[-1][1] != bool(up):
            self.link.append((ps(), bool(up)))
        state = await chip.status()
        if state["out"] & 1:
            word = (await chip.read(MAILBOX, 0))[0]
            need(self.busy, "a completion that nobody asked for")
            at, size = self.busy.pop(0)
            self.replies.append(Reply(ps(), word, at, size))
        if self.later and self.later[0][2]:                # a packet that is written now and ordered at its time
            (at, size, words), when = self.later
            await chip.write(DATA, at, words)
            self.later = (at, size, None), when
        elif self.later and ps() >= self.later[1] - 10 * US:
            (at, size, _), when = self.later
            self.later = None
            await until(when - 3.4 * US)
            await self.fire((at, size, None))
        elif orders and self.queue and not state["in"] & 1 and len(self.busy or []) < self.ahead:
            at, size, words = self.queue.pop(0)
            if words:
                await chip.write(DATA, at, words)
            await self.fire((at, size, None))

    read_up_to = 0
    ahead = 1                                              # frames that the host has handed over at once

    def packet(self, body, at=None):
        """A frame and its place. at: the place. Else at either end of the part for packets, or anywhere in it."""
        if at is None:
            size = 1 + (len(body) + 1) // 2
            need(self.area + size <= END, f"the bench has no place for {len(body)} bytes behind {self.area}")
            at = self.rng.choice((self.area, END - size, self.rng.randrange(self.area, END - size + 1)))
        return at, len(body), program.packet(bytes(body))

    async def caught_up(self):
        """While a Host runs: until it has read all that came in up to now."""
        now = ps() + 40 * US
        while self.read_up_to < now:
            await Timer(1, "us")

    @property
    def room(self):
        return self.area - FIRST

    async def give_back(self):
        """Tells the chip which place is free again."""
        await self.chip.write(DATA, 189, program.credits(self.head, self.seq, self.area))
        self.credit.append((ps(), self.read_words, len(self.told)))

    async def drops(self):
        return (await self.chip.read(DATA, 191))[0]

    async def move(self, area, most=5 * MS):
        """Another place for the cut while everything runs, in the order of the host note. Gives (when the ring was closed at the
        latest, when it was open again at the earliest)."""
        chip = self.chip
        need(not self.busy and not self.queue, "the bench has an order open")
        await chip.write(DATA, 187, [0])
        end = ps() + most
        while (await chip.read(DATA, 188))[0]:
            need(ps() < end, f"DATA[188] is not 0 after {most / MS:g} ms")
        closed = ps()
        while True:                                        # all that is published
            await self.look(orders=False)
            if (await chip.read(DATA, 202))[0] == self.seq:
                break
        await chip.write(DATA, 201, [FIRST])
        self.head, self.area = FIRST, area
        await chip.write(DATA, 189, program.credits(FIRST, self.seq, area))
        self.credit.append((ps(), self.read_words, len(self.told)))
        opening = ps()
        await chip.write(DATA, 187, [area])
        return closed, opening

    def send(self, body, at=None):
        """The host writes and sends it as soon as it can."""
        self.queue.append(self.packet(body, at))

    async def prepare(self, body, at=None):
        """Writes the packet now. fire() or the queue sends it later, without a delay for the writing."""
        at, size, words = self.packet(body, at)
        await self.chip.write(DATA, at, words)
        return at, size, None

    async def fire(self, packet):
        """Sends a packet that is written. The mailbox has to be empty, as look() or an answered frame before it says. 3.4 us."""
        self.busy = (self.busy or []) + [packet[:2]]
        await self.chip.write(MAILBOX, 0, [packet[0]])

    async def serve(self, when):
        while ps() < when:
            await self.look()
            await until(min(when, ps() + self.rest))

    async def finish(self, most=5 * MS):
        """Until all frames of the host are answered."""
        end = ps() + most
        while self.queue or self.busy:
            need(ps() < end, f"no completion in {most / MS:g} ms")
            await self.look()
            await until(ps() + 2 * US)

    def well(self, count):
        """The last replies are those of the host note for success."""
        need(len(self.replies) >= count, f"{len(self.replies)} replies, {count} were asked")
        for reply in self.replies[-count:]:
            need(reply.word == reply.at + 1 + (reply.size + 1) // 2, f"the reply is {reply.word}, {reply.at + 1 + (reply.size + 1) // 2} is right")

    def sent(self, since=None):
        """What the chip sent, judged by the model."""
        trace = list(self.td.trace)
        return [thing for thing in model.read([(self.start, 0), *trace[1:]], None) if since is None or thing.start >= since]

    def frames(self, since=None):
        """The frames alone. test/standards.py, which is older than this round, has to read the same."""
        out = [thing for thing in self.sent(since) if isinstance(thing, Frame)]
        parts = [part for part in model.bursts(self.td.trace[1:]) if len(part) > 2 and (since is None or part[0][0] >= since)]
        old = [ethernet_frame([(when / NS, level) for when, level in part], 2 * STEADY / NS) for part in parts]
        same([bytes(body) for body in old], [thing.body for thing in out])
        return out

    async def over(self, since):
        """Waits for a frame of the chip that begins after `since`, and for its end. Gives the end of its last bit."""
        await begins(self, since)
        while self.td.trace[-1][1]:
            await Timer(20, "ns")
        part = [part for part in model.bursts(self.td.trace[1:]) if len(part) > 2][-1]
        return model.halves(part)[2]

    async def still(self):
        """Waits until the chip has ended a signal, so that a record can be judged."""
        while self.td.trace[-1][1]:
            await Timer(100, "ns")
        await Timer(1, "us")


def heard(station, bodies, of=0):
    """The told frames from number `of` on are exactly these, in this order."""
    got, want = [told.data for told in station.told[of:]], [model.filled(body) for body in bodies]
    good = 0
    while good < min(len(got), len(want)) and got[good] == want[good]:
        good += 1
    need(got == want, f"{len(got)} frames told, {len(want)} asked, the first {good} are right, then came "
         f"{got[good][:20].hex(' ') if good < len(got) else 'nothing'} ({len(got[good]) if good < len(got) else 0} bytes), "
         f"asked was {want[good][:20].hex(' ') if good < len(want) else 'nothing'} ({len(want[good]) if good < len(want) else 0})")  # fmt: skip


def outgoing(station, bodies, since=None):
    """The chip sent exactly these frames, each filled up to 60 bytes."""
    got, want = [thing.body for thing in station.frames(since)], [bytes(body) + bytes(max(0, 60 - len(body))) for body in bodies]
    good = 0
    while good < min(len(got), len(want)) and got[good] == want[good]:
        good += 1
    need(got == want, f"{len(got)} frames sent, {len(want)} asked, the first {good} are right")


def schedule(rng, bodies, start, gap=GAP, options=None, spoils=None, room=ROOM):
    """The signals of many frames, one after the other, each `gap` after the last bit of the one before. The host note asks the far end
    to leave time when the unread frames and the next one do not fit into the ring together, so there the gap is as long as the host
    needs to read. A frame with a fault needs the room only until it is refused."""
    out, at, waiting = [], start, 0
    for k, body in enumerate(bodies):
        words, spoil = size_of(body), (spoils or {}).get(k)
        if waiting + words > room - 40:
            at += waiting * READ + 120 * US
            waiting = 0
        waiting += 0 if spoil else words
        choice = {"idle": 300 * NS, **(options(k) if options else {})}
        out.append(model.wave(body, at, rng=rng, spoil=spoil, **choice))
        end = out[-1][-1][0]
        at = max(end + 1, end - (0 if spoil == "cut" else choice["idle"]) + (gap(k) if callable(gap) else gap))
    return out


def loose(rng, ppm=None, shake=SHAKE):
    """Point 5: all that a far end may do."""
    return lambda k: {"ppm": rng.choice((-100, 100)) if ppm is None else ppm, "shake": shake, "idle": rng.uniform(250, 450) * NS,
                      "missing": rng.randrange(6)}  # fmt: skip


# ---- Sending -------------------------------------------------------------------------------------------

@cocotb.test()
@cocotb.parametrize(part=[0, 1, 2])
async def tenbase_sent(dut, part):
    """Points 1 and 2: lengths, contents, filling, both last bits, rate and place of every edge."""
    point, rng = Points(dut), draw(f"sent {part}")
    station = Station(dut, rng)
    await station.open(area=264)
    sizes = [[14, 15, 59, 60, 61, 62, 63, 64, 65, 100], [1514, 1513, 1000], [rng.randrange(14, 300) for _ in range(12)]][part]
    ends = set()
    for size in sizes:
        begin = ps()
        body = content(rng, size, to=rng.randbytes(6))
        with point(f"1 a frame of {size} bytes, filled up to {max(60, size) + 4}"):
            station.send(body)
            await station.finish()
            await station.still()
            station.well(1)
            outgoing(station, [body], begin)
            ends.add(station.frames()[-1].body and model.filled(body)[-1] >> 7)
    with point("2 the end after a one and after a zero"):
        for last in {0, 1} - ends:
            body = next(body for body in (content(rng, 60) for _ in range(1000)) if model.filled(body)[-1] >> 7 == last)
            station.send(body)
            await station.finish()
            await station.still()
            station.well(1)
            same(station.frames()[-1].body, body)
    if part == 0:
        with point("note: 455 program words with the loader"):
            same(station.chip.top, 455)
    point.end()


@cocotb.test()
async def tenbase_gap(dut):
    """Point 3: the next frame is ready long before the one before ends."""
    point, rng = Points(dut), draw("gap")
    station = Station(dut, rng)
    await station.open(area=264)
    station.ahead, sizes, place, bodies = 2, [60, 60, 61, 61, 62, 100, 100, 101, 150, 151, 200, 60], 264, []
    rng.shuffle(sizes)
    for size in sizes:                                     # they lie one behind the other
        bodies.append(content(rng, size))
        station.queue.append(await station.prepare(bodies[-1], place))
        place += 1 + (size + 1) // 2
    need(place <= END, "the bench has too many bytes")
    begin = ps()
    with point("3 twelve frames, each ready while the one before is sent"):
        await station.finish(20 * MS)
        await station.still()
        station.well(12)
        outgoing(station, bodies, begin)
        frames = station.frames(begin)
        gaps = [(b.start - a.end) / US for a, b in zip(frames, frames[1:])]
        dut._log.info(f"MEASURED the gap between frames that wait is {min(gaps):.2f} to {max(gaps):.2f} us, 9.6 are the least")
        need(min(gaps) >= 9.6, f"{min(gaps):.2f} us")
    point.end()


@cocotb.test()
@cocotb.parametrize(case=["idle", "frames"])
async def tenbase_pulses(dut, case):
    """Point 4: link pulses while the host does nothing, and with frames at any moment before, at and after a pulse is due."""
    point, rng = Points(dut), draw(f"pulses {case}")
    station = Station(dut, rng)
    await station.open(area=700)
    begin = ps()
    if case == "idle":
        with point("4 link pulses for 120 ms while the host does nothing"):
            await Timer(120, "ms")
            await station.still()
            things = station.sent()
            need(all(isinstance(thing, Pulse) for thing in things if thing.start > begin), "a frame that nobody asked for")
            need(ps() - things[-1].end <= 24 * MS, "no link pulse for more than 24 ms")
            times = [b.start - a.end for a, b in zip(things, things[1:])]
            dut._log.info(f"MEASURED link pulses of {min(t.end - t.start for t in things) / NS:.0f} to {max(t.end - t.start for t in things) / NS:.0f} ns, "
                          f"{min(times) / MS:.3f} to {max(times) / MS:.3f} ms apart")  # fmt: skip
    else:
        with point("4 link pulses with frames at any moment"):
            bodies = [content(rng, rng.choice((60, 200, 600))) for _ in range(14)]
            far = ps()
            for body in bodies:
                last = max(thing.end for thing in station.sent()) if station.sent() else begin
                due = last + PULSE * MS
                when = due + rng.choice((-20, -10, -5, -2, -1, 0, 0.5, 1, 2, 5, rng.uniform(-9000, 0))) * US - 3.4 * US
                packet = await station.prepare(body)
                while ps() < when - 60 * US:               # and the link must not time out
                    if ps() > far:
                        await station.say(model.pulse(ps() + US))
                        far = ps() + 16 * MS
                    await station.serve(min(when - 60 * US, ps() + 500 * US))
                await until(when)
                await station.fire(packet)
                await station.finish()
                await station.still()
            station.well(len(bodies))
            outgoing(station, bodies, begin)
            need(len(station.sent(begin)) > len(bodies), "no link pulse at all")
    point.end()


# ---- Hearing -------------------------------------------------------------------------------------------

@cocotb.test()
@cocotb.parametrize(ppm=[-100, 100], shake=[13.5, 11.0])
async def tenbase_heard(dut, ppm, shake):
    """Point 5 at the ends of the tolerance, 24 frames. 11 ns is what a sender may do at its pins."""
    point, rng = Points(dut), draw(f"heard {ppm} {shake}")
    station = Station(dut, rng)
    await station.open(area=1024)
    bodies = [content(rng, rng.choice((60, 61, 64, 100, 200, rng.randrange(60, 400))), rng.choice((station.own, EVERYBODY))) for _ in range(24)]
    end = station.talk(schedule(rng, bodies, ps() + 5 * US, gap=30 * US, options=loose(rng, ppm, shake * NS)))
    await station.serve(end + 1500 * US)
    with point(f"5 24 frames, {ppm:+d} ppm, edges off by up to {shake:g} ns, any end, up to 5 bits missing"):
        heard(station, bodies)
    got = [told.data for told in station.told]
    dut._log.info(f"MEASURED {sum(model.filled(body) in got for body in bodies)} of 24 frames at {ppm:+d} ppm and {shake:g} ns")
    with point(f"5 nothing else is told, {ppm:+d} ppm, {shake:g} ns"):
        need(all(data in [model.filled(body) for body in bodies] for data in got), "a frame is told that nobody sent")
    point.end()


@cocotb.test()
@cocotb.parametrize(ppm=[-100, 0, 100])
async def tenbase_margin(dut, ppm):
    """Point 5: how far the edges may be off. 20 frames for each step. No test fails here, the numbers are told."""
    rng = draw(f"margin {ppm}")
    station = Station(dut, rng)
    await station.open(area=1024)
    out = []
    for shake in (0, 9, 10, 11, 12, 12.5, 13, 13.5, 14, 15, 17):
        bodies, before = [content(rng, 100, station.own) for _ in range(20)], len(station.told)
        end = station.talk(schedule(rng, bodies, ps() + 5 * US, gap=30 * US, options=loose(rng, ppm, shake * NS)))
        await station.serve(end + 300 * US)
        got = [told.data for told in station.told[before:]]
        out.append((shake, sum(model.filled(body) in got for body in bodies)))
    dut._log.info(f"MEASURED at {ppm:+d} ppm, as (ns that an edge is off at most, frames of 20 that came): {out}")
    assert out[0][1] > 0, "nothing is heard at all"


def mixed(rng):
    """A length: most are short, some are long."""
    return rng.choice((rng.randrange(60, 200), rng.randrange(60, 200), rng.randrange(60, 200), rng.randrange(200, 600), rng.randrange(200, 600), rng.randrange(600, 1515)))


async def stream(station, rng, count, ppm, shake, spoiled=0.0):
    """`count` frames of mixed length, in parts. Gives (good ones sent, good ones lost, told and never sent as good)."""
    good = lost = false = 0
    for _ in range(0, count, 50):
        bodies, before = [content(rng, mixed(rng), rng.choice((station.own, EVERYBODY))) for _ in range(50)], len(station.told)
        spoils = {k: rng.choice(SPOILS) for k in range(50) if rng.random() < spoiled}
        end = station.talk(schedule(rng, bodies, ps() + 5 * US, gap=30 * US, options=loose(rng, ppm, shake * NS), spoils=spoils))
        await station.serve(end + 1500 * US)
        want, got = [model.filled(body) for k, body in enumerate(bodies) if k not in spoils], [told.data for told in station.told[before:]]
        place = came = 0
        for data in got:                                   # in their order, and none twice
            if data in want[place:]:
                place, came = want.index(data, place) + 1, came + 1
            else:
                false += 1
        good, lost = good + len(want), lost + len(want) - came
        station.said, station.told = station.said[-1:], []
    return good, lost, false


@cocotb.test()
@cocotb.parametrize(ppm=[-100, 100], shake=[11, 12, 12.5, 13, 13.5])
async def tenbase_thousand(dut, ppm, shake):
    """Added for correction 1: 1000 frames of mixed length at one place of the tolerance. The note of
    correction 2 promises 11 ns and names losses at 12, the sheet asks for 13.5."""
    point, rng = Points(dut), draw(f"thousand {ppm} {shake}")
    station = Station(dut, rng)
    await station.open(area=1024)
    good, lost, false = await stream(station, rng, 1000, ppm, shake)
    dut._log.info(f"MEASURED at {ppm:+d} ppm and {shake} ns: {lost} of {good} frames lost, {false} told that nobody sent")
    with point(f"6 nothing false in 1000 frames at {ppm:+d} ppm and {shake} ns"):
        assert not false, f"{false} are told"
    with point(f"{'note:' if shake <= 11 else '5'} 1000 frames at {ppm:+d} ppm and {shake} ns", soft=shake in (12, 12.5, 13)):
        need(not lost, f"{lost} of {good} are lost")
    point.end()


@cocotb.test()
@cocotb.parametrize(ppm=[-280, 120])
async def tenbase_clocks(dut, ppm):
    """Added for correction 1: the simulated chip is 80 ppm slow. With these far ends the two clocks are 200 ppm apart, as far as they
    can be when both are 100 ppm off. 12 ns, 500 frames."""
    point, rng = Points(dut), draw(f"clocks {ppm}")
    station = Station(dut, rng)
    await station.open(area=1024)
    good, lost, false = await stream(station, rng, 500, ppm, 12)
    with point(f"6 nothing false at 12 ns and {ppm + 80:+d} ppm between the clocks"):
        assert not false, f"{false} are told"
    with point(f"beyond: 500 frames at 12 ns and {ppm + 80:+d} ppm between the clocks", soft=True):
        need(not lost, f"{lost} of {good} are lost")
    point.end()


@cocotb.test()
@cocotb.parametrize(ppm=[-100, 100], shake=[12, 13.5])
async def tenbase_false(dut, ppm, shake):
    """Added for correction 1: 600 frames near the end of the tolerance, half of them with a fault. None of these is ever told."""
    point, rng = Points(dut), draw(f"false {ppm} {shake}")
    station = Station(dut, rng)
    await station.open(area=1024)
    good, lost, false = await stream(station, rng, 600, ppm, shake, spoiled=0.5)
    dut._log.info(f"MEASURED at {ppm:+d} ppm and {shake} ns, with {600 - good} damaged ones between them: {lost} of {good} good frames lost, {false} false ones told")
    with point(f"6 none of {600 - good} damaged frames is told at {ppm:+d} ppm and {shake} ns"):
        assert not false, f"{false} are told"
    point.end()


@cocotb.test()
@cocotb.parametrize(part=[0, 1])
async def tenbase_sizes(dut, part):
    """Point 6: length and contents, from 64 to 1518 bytes, with steady edges."""
    point, rng = Points(dut), draw(f"sizes {part}")
    station = Station(dut, rng)
    await station.open(area=1024)
    sizes = [[60, 61, 62, 63, 64, 65, 66, 67, *(rng.randrange(60, 500) for _ in range(20))], [1514, 1513, 1512, 1511, 60, 1514, rng.randrange(700, 1500)]][part]
    bodies = [content(rng, size, station.own) for size in sizes]
    end = station.talk(schedule(rng, bodies, ps() + 5 * US, gap=GAP, options=loose(rng, shake=8 * NS)))
    await station.serve(end + 1800 * US)
    with point(f"6 {len(sizes)} frames of {min(sizes) + 4} to {max(sizes) + 4} bytes"):
        heard(station, bodies)
    dut._log.info(f"MEASURED at most {station.most_waiting} frames waited for the host")
    point.end()


@cocotb.test()
@cocotb.parametrize(spoil=list(SPOILS))
async def tenbase_damage(dut, spoil):
    """Points 6 and 7: a bad frame is never told, and the good one 9.6 us after it is."""
    point, rng = Points(dut), draw(f"damage {spoil}")
    station = Station(dut, rng)
    await station.open(area=1024)
    count = 6 if spoil == "long" else 14
    bodies = [content(rng, rng.choice((60, 100, rng.randrange(60, 250))) if k % 2 or spoil != "long" else 1514, station.own) for k in range(2 * count)]
    good = bodies[1::2]
    traces = schedule(rng, bodies, ps() + 5 * US, options=loose(rng, shake=8 * NS), spoils={k: spoil for k in range(0, 2 * count, 2)},
                      gap=lambda k: GAP if not k % 2 or spoil != "long" else 1500 * US)  # fmt: skip
    end = station.talk(traces)
    await station.serve(end + 500 * US)
    got = [told.data for told in station.told]
    with point(f"6 {count} frames with the fault '{spoil}' are not told"):
        extra = [data for data in got if data not in [model.filled(body) for body in good]]
        need(not extra, f"{len(extra)} are told, the first with {len(extra[0]) if extra else 0} bytes")
    with point(f"7 the good frame 9.6 us after each fault '{spoil}'"):
        heard(station, good)
    point.end()


@cocotb.test()
async def tenbase_noise(dut):
    """Point 7: short pieces of signal of any kind, and after each a good frame."""
    point, rng = Points(dut), draw("noise")
    station = Station(dut, rng)
    await station.open(area=1024)
    bodies, traces, at = [], [], ps() + 5 * US
    for k in range(20):
        kind = rng.choice(("bits", "steps", "level", "preamble"))
        if kind == "bits":                                 # Manchester without a start of frame
            part = model.signal([rng.randrange(2) for _ in range(rng.randrange(1, 40))], at, idle=rng.choice((0, 300 * NS)))
        elif kind == "steps":                              # edges at any moment
            part, when, level = [], at, 1
            for _ in range(rng.randrange(1, 30)):
                part.append((round(when), level))
                level, when = -level, when + rng.uniform(17, 200) * NS
            part.append((round(when), 0))
        elif kind == "level":
            part = [(round(at), rng.choice((1, -1))), (round(at + rng.uniform(0.3, 30) * US), 0)]
        else:
            part = model.signal([1, 0] * rng.randrange(4, 60), at, idle=0)
        traces.append(part)
        bodies.append(content(rng, 60 + rng.randrange(60), station.own))
        traces.append(model.wave(bodies[-1], part[-1][0] + GAP, rng=rng, shake=8 * NS, ppm=rng.choice((-100, 100))))
        at = traces[-1][-1][0] + 60 * US
    await station.serve(station.talk(traces) + 300 * US)
    with point("7 a good frame 9.6 us after each of 20 pieces of noise"):
        heard(station, bodies)
    point.end()


@cocotb.test()
async def tenbase_close(dut):
    """Point 7: the gap between good frames, 9.6 us and shorter."""
    point, rng = Points(dut), draw("close")
    station = Station(dut, rng)
    await station.open(area=1024)
    out = []
    for gap in (9.6, 9.6, 7, 4.7, 3, 2, 1, 0.8, 0.5):
        bodies, before = [content(rng, 60 + rng.randrange(40), station.own) for _ in range(10)], len(station.told)
        # the gap counts from the end of the last bit, and the start of idle is the first part of it
        end = station.talk(schedule(rng, bodies, ps() + 5 * US, gap=gap * US, options=lambda k: {"idle": 300 * NS, "shake": 8 * NS, "ppm": rng.choice((-100, 100))}))
        await station.serve(end + 700 * US)
        out.append((gap, sum(told.data in [model.filled(body) for body in bodies] for told in station.told[before:])))
        if gap == 9.6:
            with point("7 ten good frames 9.6 us apart"):
                heard(station, bodies, before)
    dut._log.info(f"MEASURED as (us from frame to frame, frames of 10 that came): {out}")
    point.end()


@cocotb.test()
@cocotb.parametrize(filtering=[True, False])
async def tenbase_filter(dut, filtering):
    """Point 8. The addresses that are not told differ in one bit, or in the order of their bytes."""
    point, rng = Points(dut), draw(f"filter {filtering}")
    for group in (None, bytes([rng.randrange(256) | 1]) + rng.randbytes(5)):
        station = Station(dut, rng)
        await station.open(group=group, filtering=filtering or group is None, area=1024)
        if not filtering and group is None:                # the note: the host may turn it off later
            await station.chip.write(DATA, 194, [0])
        own, near = station.own, lambda base, bit: bytes(b ^ (1 << bit % 8 if n == bit // 8 else 0) for n, b in enumerate(base))
        places = [own, EVERYBODY, *(near(own, bit) for bit in (0, 7, 8, 40, 47, rng.randrange(48))), near(EVERYBODY, 0),
                  near(EVERYBODY, 47), own[::-1], bytes(6), rng.randbytes(6)]
        places += [group, near(group, 0), near(group, 47), near(group, rng.randrange(48))] if group else [near(own, rng.randrange(48))]
        rng.shuffle(places)
        bodies = [content(rng, 60 + rng.randrange(30), to) for to in places + [own]]
        await station.serve(station.talk(schedule(rng, bodies, ps() + 5 * US, gap=30 * US)) + 700 * US)
        with point(f"8 filter {'on' if filtering else 'off'}, {'with' if group else 'without'} a group address"):
            heard(station, [body for body in bodies if model.accepts(body, own, not filtering) or body[:6] == group])
    point.end()


# ---- The state of the link -------------------------------------------------------------------------------

@cocotb.test()
@cocotb.parametrize(case=["up", "wrong", "refused"])
async def tenbase_link(dut, case):
    """Point 9. up: good pulses of every width and distance, then silence. wrong: pulses that are too close or too far apart."""
    point, rng = Points(dut), draw(f"link {case}")
    station = Station(dut, rng)
    await station.open(up=False)
    station.rest = 200 * US
    begin = ps()
    if case == "up":
        for turn in range(2):
            at, traces = ps() + rng.uniform(0.1, 3) * MS, []
            for k in range(11):
                traces.append(model.pulse(at, rng.choice((60, 200, 100, rng.uniform(60, 200))) * NS))
                at += rng.choice((7.1, 24.9, 16, rng.uniform(7.1, 24.9))) * MS
            end = station.talk(traces)
            await station.serve(end + 5 * MS)
            with point(f"9a the link is up after 11 good pulses, turn {turn}"):
                need(station.link[-1][1], "it is down")
            await station.serve(end + 155 * MS)
            with point(f"9b the link is down 150 ms after the last pulse, turn {turn}"):
                need(not station.link[-1][1], "it is up")
        ups = [when for when, up in station.link if up]
        dut._log.info(f"MEASURED the link was told as (ms, up): {[(round((when - begin) / MS, 1), up) for when, up in station.link]}")
        need(ups, "never up")
    elif case == "wrong":
        for title, gaps in (("1.9 ms", [1.9] * 14), ("155 ms", [155] * 3), ("0.5 ms", [0.5] * 14)):
            at, traces = ps() + MS, []
            for gap in [0, *gaps]:
                at += gap * MS
                traces.append(model.pulse(at))
            await station.serve(station.talk(traces) + 3 * MS)
            with point(f"9c pulses {title} apart alone do not bring the link up"):
                need(not any(up for _, up in station.link), "the link is up")
            await station.serve(ps() + 160 * MS if title != "0.5 ms" else ps() + MS)
    else:
        with point("9e a frame of the host is refused or waits while the link is down"):
            station.send(content(rng, 100))
            await station.serve(ps() + 30 * MS)
            await station.still()
            need(all(isinstance(thing, Pulse) for thing in station.sent()), "a frame was sent")
            need(station.sent(), "no link pulse was sent")
            need(not station.replies or station.replies[0].word == 0, f"the reply is {station.replies and station.replies[0].word}, 0 is right")
        bodies = [content(rng, 60, station.own) for _ in range(4)]
        with point("9f the frame that brings the link up is not told, the ones after it are"):
            await station.serve(station.talk(schedule(rng, bodies, ps() + US)) + 400 * US)
            heard(station, bodies[1:])
        station.busy = station.busy or []
        with point("9e a frame is sent when the link is up"):
            since, body = ps(), content(rng, 80)
            station.send(body)
            await station.finish()
            await station.still()
            station.well(1)
            outgoing(station, [body], since)
        await station.serve(ps() + 155 * MS)
        with point("9b the link is down 150 ms after the last frame"):
            need(not station.link[-1][1], "it is up")
        since, before = ps(), len(station.replies)
        with point("9e again, after the link went down"):
            station.send(content(rng, 64))
            await station.serve(ps() + 2 * MS)
            await station.still()
            need(not station.frames(since), "a frame was sent")
            need(all(reply.word == 0 for reply in station.replies[before:]), f"the replies are {station.replies[before:]}")
    with point(f"9 the state of the link at every moment, case {case}"):
        await station.still()
        model.judge_link(model.activity(station.said), station.link, ps())
    point.end()


@cocotb.test()
@cocotb.parametrize(rest=[62.5, 125.0])
async def tenbase_bursts(dut, rest):
    """Point 15: bursts of link pulses as a partner of today sends them, 16 ms apart. One burst alone is one pulse."""
    point, rng = Points(dut), draw(f"bursts {rest}")
    station = Station(dut, rng)
    await station.open(up=False)
    station.rest = 200 * US
    word = 0xFFFF if rest == 62.5 else rng.choice((0, 0x0021))
    traces, at = [], ps() + MS
    for _ in range(11):
        traces.append(model.burst(at, word))
        at += rng.uniform(14, 18) * MS
    end = station.talk(traces)
    await station.serve(traces[0][-1][0] + 3 * MS)
    with point("15 one burst does not bring the link up"):
        need(not station.link[-1][1], "the link is up")
    await station.serve(end + 5 * MS)
    with point("15 the link is up after eleven bursts"):
        need(station.link[-1][1], "the link is down")
    with point("15 a frame is heard and one is sent after bursts"):
        body, back, since = content(rng, 90, station.own), content(rng, 90), ps()
        await station.serve(station.talk([model.wave(body, ps() + US, rng=rng)]) + 200 * US)
        heard(station, [body])
        station.send(back)
        await station.finish()
        await station.still()
        outgoing(station, [back], since)
    with point("15 the state of the link at every moment"):
        model.judge_link(model.activity(station.said), station.link, ps(), fast=True)
    point.end()


@cocotb.test()
async def tenbase_swapped(dut):
    """Point 16: a pair with its wires exchanged."""
    point, rng = Points(dut), draw("swapped")
    station = Station(dut, rng)
    await station.open(up=False)
    with point("16 good pulses count as none that is reversed"):
        await station.serve(station.talk([model.pulse(ps() + (1 + 16 * k) * MS) for k in range(4)]) + 2 * MS)
        same(await station.chip.read(DATA, 193), [0])
    with point("16 four pulses the wrong way round are told"):
        await station.serve(station.talk([model.pulse(ps() + (1 + 16 * k) * MS, sign=-1) for k in range(4)]) + 2 * MS)
        count = (await station.chip.read(DATA, 193))[0]
        need(count >= 3, f"DATA[193] is {count}")
    point.end()


# ---- Both ways -------------------------------------------------------------------------------------------

@cocotb.test()
async def tenbase_turn(dut):
    """Point 10: a frame that begins 9.6 us after the end of an own one, and link pulses while frames come in."""
    point, rng = Points(dut), draw("turn")
    station = Station(dut, rng)
    await station.open()
    bodies, back, begin = [], [], ps()
    for k in range(12):
        back.append(content(rng, 60 + rng.randrange(100)))
        bodies.append(content(rng, 60 + rng.randrange(100), station.own))
        await station.fire(await station.prepare(back[-1]))
        last = await station.over(begin)
        end = station.talk([model.wave(bodies[-1], last + GAP, rng=rng, shake=8 * NS, ppm=rng.choice((-100, 100)))])
        await station.finish()
        await station.serve(end + 200 * US)
        begin = ps()
    with point("10 twelve frames that begin 9.6 us after an own one"):
        heard(station, bodies)
    with point("10 the own ones"):
        station.well(12)
        outgoing(station, back, station.start)
    since, bodies, before, states = ps(), [content(rng, rng.choice((60, 300, 600)), station.own) for _ in range(60)], len(station.told), len(station.link)
    # 50 ms with a frame every 0.7 ms or so
    end = station.talk(schedule(rng, bodies, ps() + 5 * US, gap=lambda k: rng.uniform(100, 900) * US, room=station.room))
    await station.serve(end + 1200 * US)
    with point("10 sixty frames while link pulses are sent"):
        heard(station, bodies, before)
        need(any(isinstance(thing, Pulse) for thing in station.sent(since)), "no link pulse in all this time")
        need(station.link[-1][1] and len(station.link) == states, "the link went down")
    point.end()


@cocotb.test()
@cocotb.parametrize(mix=["short", "long"])
async def tenbase_many(dut, mix):
    """Point 11: 24 frames each way without a load, one after the other as two stations on one line do it."""
    point, rng = Points(dut), draw(f"many {mix}")
    station = Station(dut, rng)
    await station.open(area=824 if mix == "short" else 1024)
    begin, bodies, back = ps(), [], []
    for _ in range(24):
        size = rng.choice((60, 61, 100, 250)) if mix == "short" else rng.choice((60, 1514, rng.randrange(60, 1514), rng.randrange(60, 1514)))
        bodies.append(content(rng, size, rng.choice((station.own, EVERYBODY))))
        end = station.talk([model.wave(bodies[-1], ps() + rng.uniform(1, 40) * US, rng=rng, shake=8 * NS, ppm=rng.choice((-100, 100)))])
        await station.serve(end + 20 * US)
        while len(station.told) < len(bodies) and ps() < end + 2 * MS:       # read before the own packet goes into the ring
            await station.look()
        if mix == "long":                                  # two of full length have no place at once, so the host moves the cut
            await station.move(264)
        back.append(content(rng, rng.choice((60, 61, 100, 250)) if mix == "short" else rng.choice((60, 1514, rng.randrange(60, 1514)))))
        station.send(back[-1])
        await station.finish()
        if mix == "long":
            await station.move(1024)
        await Timer(20, "us")
    await station.still()
    with point(f"11 24 {mix} frames are heard"):
        heard(station, bodies)
    with point(f"11 24 {mix} frames are sent"):
        station.well(24)
        outgoing(station, back, begin)
    point.end()


@cocotb.test()
async def tenbase_duplex(dut):
    """Point 14: both ways at once, without looking at the carrier."""
    point, rng = Points(dut), draw("duplex")
    station = Station(dut, rng)
    await station.open(sense=False, area=824)
    with point("note: 364 program words for full duplex"):
        same(station.chip.top, 364)
    begin = ps()
    bodies = [content(rng, rng.randrange(60, 200), station.own) for _ in range(30)]
    end = station.talk(schedule(rng, bodies, ps() + 5 * US, gap=lambda k: rng.uniform(9.6, 60) * US, options=loose(rng, shake=8 * NS), room=station.room))
    back = []
    while ps() < end:
        if not station.queue and not station.busy:
            back.append(content(rng, rng.randrange(60, 190)))
            station.send(back[-1])
        await station.look()
        await Timer(1, "us")
    await station.finish()
    await station.serve(ps() + 600 * US)
    await station.still()
    with point("14 thirty frames are heard while others are sent"):
        heard(station, bodies)
    with point("14 the frames that are sent meanwhile"):
        need(len(back) >= 10, f"only {len(back)}")
        station.well(len(back))
        outgoing(station, back, begin)
        signs = model.activity(station.said)
        both = sum(any(a < thing.end and b > thing.start for _, a, b in signs) for thing in station.frames(begin))
        need(both >= 5, f"only {both} of them met one that came in")
    dut._log.info(f"MEASURED {len(back)} frames sent while 30 came in")
    point.end()


# ---- Half duplex -----------------------------------------------------------------------------------------

@cocotb.test()
async def tenbase_defer(dut):
    """Point 12: the carrier output, and a frame of the host that is ready while somebody else sends."""
    point, rng = Points(dut), draw("defer")
    station = Station(dut, rng)
    await station.open()
    others, mine, begin = [], [], ps()
    for k in range(14):
        others.append(content(rng, rng.randrange(60, 300), station.own))
        mine.append(content(rng, 60 + rng.randrange(60)))
        packet = await station.prepare(mine[-1])
        trace = model.wave(others[-1], ps() + 2 * US, rng=rng, shake=8 * NS, ppm=rng.choice((-100, 100)))
        end = station.talk([trace])
        # ready at any moment of the other one from 1 us on, and also when only its start of idle is left or just after it
        await until(max(trace[0][0] + 1200 * NS, rng.choice((0, end - 20 * US, end - 10 * US, end - 7 * US, end - 5 * US, end - 3 * US, end - US, end + 3 * US,
                                                             rng.uniform(trace[0][0] + US, end))) - 3.4 * US))  # fmt: skip
        await station.fire(packet)
        await station.finish()
        await station.serve(ps() + 300 * US)
    await station.still()
    signs = [(a, b) for _, a, b in model.activity(station.said) if a > begin]
    with point("12 the others are heard"):
        heard(station, others)
    with point("12 the own ones are sent, never into another one, and 9.6 us after it"):
        station.well(14)
        outgoing(station, mine, begin)
        waits = []
        for thing in station.frames(begin):                # a link pulse may go out at any time
            before = [b for a, b in signs if a < thing.start - US]
            need(not before or thing.start >= max(before) + GAP - 1, f"a signal {(thing.start - max(before or [0])) / US:.2f} us after the wire was silent")
            waits.append((thing.start - max(before or [0])) / US)
        dut._log.info(f"MEASURED the chip begins {min(waits):.2f} us or later after the wire is silent")
    with point("12 the carrier output, at most 1000 ns late at both ends"):
        rises, falls = ([t for t, level in station.sense.trace[1:] if level == wanted] for wanted in (1, 0))
        late = [min((t for t in rises if t >= a - 1), default=a + MS) - a for a, b in signs]
        slow = [min((t for t in falls if t >= b - 450 * NS), default=b + MS) - b for a, b in signs]
        dut._log.info(f"MEASURED the carrier output rises at most {max(late) / NS:.0f} ns after a signal begins, "
                      f"and falls at most {max(slow) / NS:.0f} ns after it is silent")
        need(max(late) <= 1000 * NS and max(slow) <= 1000 * NS, "too late")
    point.end()


async def begins(station, since, most=80 * MS, give_up=None):
    """The next signal of the chip that is no link pulse, which is never negative. Gives its start, or None if give_up() says so."""
    end = ps() + most
    while True:
        new, k = None, len(station.td.trace) - 1
        while k >= 0 and station.td.trace[k][0] >= since:
            new, k = station.td.trace[k][0] if station.td.trace[k][1] == -1 else new, k - 1
        if new is not None:
            return new
        if give_up and give_up():
            return None
        need(ps() < end, f"no new signal in {most / MS:g} ms")
        await Timer(200, "ns")


class Host:
    """The host in a task of its own, while the test follows the wires."""

    def __init__(self, station):
        self.station, self.over, self.done = station, False, False
        cocotb.start_soon(self.run())

    async def run(self):
        while not self.over:
            await self.station.look()
            await Timer(3, "us")
        self.done = True

    async def stop(self):
        self.over = True
        while not self.done:
            await Timer(1, "us")


@cocotb.test()
@cocotb.parametrize(where=["preamble", "early", "any", "late"])
async def tenbase_collision(dut, where):
    """Point 13: somebody else begins while the chip sends, one to four times in a row. preamble: in the first 6 us, early: in the first
    51.2 us, any: up to the end, late: in the last 5 us."""
    point, rng = Points(dut), draw(f"collision {where}")
    station = Station(dut, rng)
    await station.open(area=800)
    begin, mine, tries = ps(), [], []
    host = Host(station)
    for turn in range(5):
        mine.append(content(rng, rng.randrange(120, 300)))
        length = (8 + len(mine[-1]) + 4) * 8 * BIT
        times, since = rng.randrange(1, 5), ps()
        station.send(mine[-1])
        for k in range(times):
            # a frame that is answered will not come again, so a collision that the chip did not see ends the row. The judge finds it
            start = await begins(station, since, 10 * MS, lambda: len(station.replies) > turn)       # noqa: B023
            if start is None:
                break
            tries.append(1)
            low, high = {"preamble": (0.2, 6), "early": (6.4, 51), "any": (6.4, length / US - 1.2), "late": (length / US - 5, length / US - 1.2)}[where]
            await until(start + rng.uniform(low, high) * US)
            other = model.wave(content(rng, 60), ps() + 1, rng=rng) if rng.random() < 0.5 else model.signal([1, 0] * rng.randrange(16, 60), ps() + 1, idle=0)
            await station.say(other)
            while station.td.trace[-1][1]:
                await Timer(100, "ns")
            since = ps()
        end = ps() + 10 * MS
        while len(station.replies) <= turn and ps() < end:
            await Timer(5, "us")
    await Timer(50, "us")
    await host.stop()
    await station.still()
    trace = [(station.start, 0), *station.td.trace[1:]]
    with point(f"13 the wire, somebody else begins ({where})"):
        seen = model.collisions([step for step in trace if step[0] == station.start or step[0] >= begin], station.said)
        same(len(seen), len(tries))
        dut._log.info(f"MEASURED {where}: as (try, bits after the collision began, us until the next try): "
                      f"{[(a, round(b), None if c is None else round(c / US, 1)) for a, b, c in seen]}")  # fmt: skip
    with point(f"13 every frame is complete in the end and told as sent ({where})"):
        station.well(5)
        whole = [part for part in model.bursts([step for step in trace if step[0] >= begin]) if len(part) > 2]
        met = [any(a < part[-1][0] and b > part[0][0] for _, a, b in model.activity(station.said)) for part in whole]
        same([model.read_frame(part).body for part, hit in zip(whole, met) if not hit], mine)
    point.end()


@cocotb.test()
async def tenbase_late(dut):
    """Added after the first run: how near to the end of a frame a collision may begin and is still seen. No test fails here."""
    rng, out = draw("late"), []
    station = Station(dut, rng)
    await station.open()
    host = Host(station)
    for before in (40, 30, 20, 15, 12, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1.3):
        seen = 0
        for _ in range(8):
            body, since, count = content(rng, rng.randrange(60, 130)), ps(), len(station.replies)
            station.send(body)
            start = await begins(station, since)
            await until(start + (8 + len(body) + 4) * 8 * BIT - (before - rng.random() * 0.3) * US)
            await station.say(model.wave(content(rng, 60), ps() + 1, rng=rng))
            while len(station.replies) == count:
                need(ps() < since + 20 * MS, "no completion")
                await Timer(5, "us")
            await Timer(20, "us")
            seen += sum(len(part) > 2 and part[0][0] >= since for part in model.bursts(station.td.trace[1:])) > 1
        out.append((before, seen))
    await host.stop()
    dut._log.info(f"MEASURED as (us from the start of the collision to the end of the frame, of 8 collisions the chip saw): {out}")


@cocotb.test()
@cocotb.parametrize(size=["short", "middle", "long"], region=["tail", "whole"])
async def tenbase_hits(dut, size, region):
    """Added for correction 1: one hit for each frame. tail: at every place of the last 8 us, and until 1 us after it, whole: anywhere.
    The signal that hits is a frame or the shortest piece that a station leaves after a collision, 96 bits."""
    point, rng, title = Points(dut), draw(f"hits {size} {region}"), f"{size} frames, {region}"
    station = Station(dut, rng)
    await station.open(area=264 if size == "long" else 700)
    low, high = {"short": (14, 62), "middle": (150, 400), "long": (1400, 1515)}[size]
    clock, real = 16.668 * NS, BIT * 1.00008               # the clock of the chip, and its bit
    if region == "tail":
        places = [(8 - 0.1 * k - 0.1 * rng.random()) * US for k in range(80)] + [(k + rng.random()) * clock for k in range(-60, 72)]
    else:
        places = [None] * 80
    rng.shuffle(places)
    host, seen, wrong, sent_to_us, jams = Host(station), [], [], [], []
    for place in places:
        body, since, count, said = content(rng, rng.randrange(low, high)), ps(), len(station.replies), len(station.said)
        length = (8 + max(60, len(body)) + 4) * 8 * real
        await station.caught_up()
        since, count, said = ps(), len(station.replies), len(station.said)
        station.send(body)
        start = await begins(station, since)
        await until(start + (length - place if place is not None else rng.uniform(0.2 * US, length)))
        other = content(rng, 60 + rng.randrange(20), rng.choice((station.own, EVERYBODY)))
        if rng.random() < 0.5:
            sent_to_us.append(model.filled(other))
            other = model.wave(other, ps() + 1, rng=rng)
        else:
            other = model.signal([1, 0] * 32 + [rng.randrange(2) for _ in range(32)], ps() + 1, idle=300 * NS)
        await station.say(other)
        while len(station.replies) == count:
            need(ps() < since + 30 * MS, "no completion")
            await Timer(5, "us")
        while station.td.trace[-1][1] or ps() - station.td.trace[-1][0] < US:
            await Timer(1, "us")
        reply, hit = station.replies[-1], other[0][0]
        good = reply.word == reply.at + 1 + (reply.size + 1) // 2
        parts = [part for part in model.bursts([step for step in station.td.trace[1:] if step[0] >= since]) if len(part) > 2]
        left = (model.halves(parts[0])[2] if len(parts) == 1 else start + length) - hit
        what = "again" if good and len(parts) > 1 else "success" if good else "late" if reply.word == LATE and len(parts) == 1 else f"{reply.word} after {len(parts)} tries"
        seen.append((left / US, what))
        try:
            same(model.read_frame(parts[-1]).body, bytes(body) + bytes(max(0, 60 - len(body))))      # also a late one went out whole
            if what == "again":
                jams.append((round((parts[0][-1][0] - hit) / BIT), round(left / US, 2)))
                model.collisions([(since - 1, 0)] + [step for part in parts for step in part], [(since - 1, 0), *station.said[said:]])
            need(what in ("again", "success", "late"), what)
        except AssertionError as why:
            wrong.append(f"{left / US:+.3f} us left, {what}: {str(why)[:100]}")
        station.td.trace = station.td.trace[-1:]           # the host has nothing to send, so the wire is silent here but for a link pulse
        await Timer(20, "us")
    await host.stop()
    await station.serve(ps() + 300 * US)
    groups = {what: [left for left, this in seen if this == what] for what in ("again", "late", "success")}
    dut._log.info(f"MEASURED {title}: " + ", ".join(f"{len(all_of)} {what} with {min(all_of):+.3f} to {max(all_of):+.3f} us left" for what, all_of in groups.items() if all_of))
    if jams:
        dut._log.info(f"MEASURED {title}: the chip stopped {min(jams)[0]} to {max(jams)[0]} bits after the hit, {sum(jam > 80 for jam, _ in jams)} of {len(jams)} after more than 80. The longest as (bits, us left): {sorted(jams)[:-6:-1]}")
    for text in wrong:
        dut._log.info(f"WRONG {text}")
    with point(f"13 {title}: the wire and the answer of every hit"):
        need(not wrong, f"{len(wrong)} of {len(seen)} are wrong: {wrong[:3]}")
    with point(f"13 {title}: no success for a frame that was hit"):
        silent = sorted(left for left in groups["success"] if left > 0)
        need(not silent, f"{len(silent)}, with {[round(left, 3) for left in silent[:8]]} us left")
    with point(f"13 {title}: no late collision for a frame that was over, with its start of idle"):
        early = sorted(left for left in groups["late"] if left < -0.301)
        need(not early, f"{len(early)}, with {[round(left, 3) for left in early[:8]]} us left")
    with point(f"13 {title}: a new try after every hit, as the sheet asks"):
        told = sorted(left for left in groups["late"] if left > 0)
        need(not told, f"{len(told)} hits were told and not repeated, with {told[0] if told else 0:.3f} to {told[-1] if told else 0:.3f} us left")
    with point(f"6 {title}: only whole frames of somebody are told"):
        need(all(told.data in sent_to_us for told in station.told), "a frame is told that nobody sent")
    point.end()


@cocotb.test()
async def tenbase_sixteen(dut):
    """Point 13: a collision at every try. After 16 the host is told, and the next frame goes out."""
    point, rng = Points(dut), draw("sixteen")
    station = Station(dut, rng)
    await station.open(area=800)
    begin = since = ps()
    host = Host(station)
    station.send(content(rng, 200))
    with point("13 sixteen collisions, and the host is told"):
        for _ in range(16):
            start = await begins(station, since)
            await until(start + rng.uniform(1, 50) * US)
            await station.say(model.wave(content(rng, 60), ps() + 1, rng=rng))
            since = ps()
        await Timer(200, "us")
        need(station.replies and station.replies[0].word == 65535, f"the reply is {station.replies and station.replies[0].word}, 65535 is right")
    with point("13 no try after the sixteenth"):
        await Timer(60, "ms")
        seen = model.collisions([(station.start, 0), *[step for step in station.td.trace if step[0] >= begin]], station.said)
        same(len(seen), 16)
        waits = [round(c / SLOT, 2) for _, _, c in seen if c is not None]
        dut._log.info(f"MEASURED the waits between the tries, in slots of 51.2 us: {waits}")
        need(len({round(wait) for wait in waits[4:]}) > 6, "the waits are not random")
    with point("13 the next frame goes out"):
        await Timer(1, "us")
        await station.say(model.wave(content(rng, 60, station.own), ps() + US))      # the link may be down by now
        since, body = ps(), content(rng, 100)
        station.send(body)
        while len(station.replies) < 2 and ps() < since + 5 * MS:
            await Timer(5, "us")
        await host.stop()
        await station.still()
        station.well(1)
        outgoing_after = [part for part in model.bursts([step for step in station.td.trace if step[0] >= since]) if len(part) > 2]
        same([model.read_frame(part).body for part in outgoing_after], [body])
    point.end()


# ---- The ring and the packets of the host beside each other ------------------------------------------------

Arrival = namedtuple("Arrival", "start end data ours kind")         # a signal of the far end. data: as it is told if it is good


def traffic(station, rng, kinds, start, sizes=None, gap=GAP, ppm=True):
    """Signals one after the other. ours: a good frame for us, foreign: for somebody else, broken: one of the faults, long: a good check
    sequence, but more than 1518 bytes. Gives (traces, arrivals)."""
    traces, arrivals, at = [], [], start
    for k, kind in enumerate(kinds):
        size = sizes[k] if sizes else rng.choice((1514, mixed(rng), mixed(rng), rng.randrange(60, 75)))
        to = {"ours": rng.choice((station.own, EVERYBODY)), "foreign": b"\x02" + rng.randbytes(5)}.get(kind) or rng.choice((station.own, EVERYBODY, rng.randbytes(6)))
        body, spoil = content(rng, size, to), rng.choice(SPOILS) if kind == "broken" else None
        if kind == "long":
            body = content(rng, 1514, to) + rng.randbytes(rng.choice((1, 2, 40, 1000, rng.randrange(1, 1500))))
        traces.append(model.wave(body, at, rng=rng, spoil=spoil, shake=8 * NS, ppm=rng.choice((-100, 100)) if ppm else 0))
        arrivals.append(Arrival(at, traces[-1][-1][0], model.filled(body), kind == "ours", spoil or kind))
        at = arrivals[-1].end + 1 if spoil == "cut" else arrivals[-1].end - 300 * NS
        at += gap(k) if callable(gap) else gap
    return traces, arrivals


def judge_ring(station, arrivals, drops, since=0):
    """What is told from number `since` on are good frames for us, whole, in their order, and none twice. One that is missing had no
    room when it came, and the chip counted it. arrivals: all signals in their order. drops: what the chip counted."""
    told, place, kept, missing = [told.data for told in station.told[since:]], 0, [], []
    for data in told:
        k = next((k for k in range(place, len(arrivals)) if arrivals[k].ours and arrivals[k].data == data), None)
        need(k is not None, f"a frame of {len(data)} bytes is told that is not one of the next ones for us: {data[:16].hex(' ')}")
        kept.append(k)
        place = k + 1
    base = station.credit[0] if not since else max(pair for pair in station.credit if pair[2] <= since)
    first = (sum((len(told.data) + 1) // 2 for told in station.told[:since]), since)
    need(base is not None, "no credit")
    for k, one in enumerate(arrivals):
        if not one.ours:
            continue
        before, size = [(len(arrivals[j].data) + 1) // 2 for j in kept if j < k], (len(one.data) + 1) // 2
        early, late = (max((words, frames) for when, words, frames in station.credit if when <= limit) for limit in (one.start - 5 * US, one.end + 50 * US))
        most, least = ((first[0] + sum(before) - words, first[1] + len(before) - frames) for words, frames in (early, late))
        if k in kept:
            need(least[0] + size <= station.room and least[1] < DESCRIPTORS, f"a frame of {size} words is told, but {least} (words, frames) were unread in {station.room}")
        else:
            missing.append(k)
            need(most[0] + size >= station.room or most[1] >= DESCRIPTORS, f"a frame of {len(one.data)} bytes at {one.start / US:.1f} us is lost, and only {most} (words, frames) were unread in {station.room}")
    need(drops == len(missing), f"DATA[191] counted {drops}, and {len(missing)} good frames for us are missing")
    return len(kept), len(missing)


def whole_ones(station, since):
    """The signals of the chip that nobody hit, as frames. And none of all is longer than a frame may be."""
    parts = [part for part in model.bursts([step for step in station.td.trace[1:] if step[0] >= since]) if len(part) > 2]
    longest = max((part[-1][0] - part[0][0] for part in parts), default=0)
    need(longest <= LONGEST, f"a signal of {longest / US:.0f} us")
    if station.hears:
        signs = model.activity(station.said)
        parts = [part for part in parts if not any(a < part[-1][0] and b > part[0][0] for _, a, b in signs)]
    return [model.read_frame(part).body for part in parts]


def padded(body):
    return bytes(body) + bytes(max(0, 60 - len(body)))


@cocotb.test()
@cocotb.parametrize(sizes=[(78, 1514), (400, 1190), (1000, 590), (1514, 76), (100, 1514), (400, 1514), (1000, 1000), (1514, 1514)])
async def tenbase_shared(dut, sizes):
    """Point 12 on a shared wire: a packet waits while a frame for somebody else goes by. With correction 1 it was destroyed when both
    did not fit into the ring. The ring ends where the packet begins."""
    point, (own, foreign) = Points(dut), sizes
    rng, area = draw(f"shared {own} {foreign}"), END - 1 - (own + 1) // 2
    station = Station(dut, rng)
    await station.open(area=min(area, 984))
    with point(f"12 {own} bytes wait while {foreign} bytes for somebody else go by"):
        for _ in range(2):
            body, since, count = content(rng, own), ps(), len(station.replies)
            packet = await station.prepare(body, area)
            end = station.talk([model.wave(content(rng, foreign, b"\x02" + rng.randbytes(5)), ps() + 2 * US, rng=rng)])
            await Timer(5, "us")
            await station.fire(packet)
            while len(station.replies) == count and ps() < end + 70 * MS:
                await station.look()
                await Timer(20, "us")
            await station.still()
            need(len(station.replies) > count, "no answer")
            station.well(1)
            same(whole_ones(station, since), [padded(body)])
            need(min(step[0] for step in station.td.trace if step[0] >= since) >= end, "it does not wait")
    with point(f"6 nothing is told, {own} and {foreign} bytes"):
        need(not station.told, "something was told")
        same(await station.drops(), 0)
    point.end()


@cocotb.test()
@cocotb.parametrize(when=["waits", "backoff", "sends"], area=[264, 984, 224, 0])
async def tenbase_guard(dut, when, area):
    """Correction 2: a packet of any length that fits, and frames for somebody else, for us, broken and too long ones go by while it
    waits for the wire, while it waits after a collision, and while it is sent (full duplex). area 0: a random one for the cut. With 224 there is no ring, and all that is for us is counted."""
    point, rng = Points(dut), draw(f"guard {when} {area}")
    area = area or rng.randrange(300, 940)
    station, begin = Station(dut, rng), ps()
    await station.open(area=area, sense=when != "sends")
    most, arrivals, mine, title = min(1514, 2 * (END - 1 - area)), [], [], f"{when}, cut at {area}"
    host, begin = Host(station), ps()
    for turn in range(12):
        body = content(rng, rng.choice((most, most - 1, rng.randrange(14, most + 1), rng.randrange(14, most + 1))))
        kinds = [rng.choice(("foreign", "ours", "broken", "long")) for _ in range(rng.randrange(1, 4))]
        if turn < 4:
            kinds[0] = ("foreign", "ours", "broken", "long")[turn]
        count, since = len(station.replies), ps()
        mine.append(body)
        if when == "backoff":
            station.send(body)
            for _ in range(rng.randrange(1, 4)):           # a piece hits, and what follows comes in the time of the backoff
                start = await begins(station, since, 20 * MS, lambda: len(station.replies) > count)        # noqa: B023
                if start is None:
                    break
                await until(start + rng.uniform(1, min(51, (8 + max(60, len(body)) + 4) * 0.8 - 2)) * US)
                await station.say(model.signal([1, 0] * 48, ps() + 1, idle=0))
                while station.td.trace[-1][1]:
                    await Timer(100, "ns")
                since = ps()
                silent = max(since, station.said[-1][0])
                traces, more = traffic(station, rng, kinds, silent + GAP)
                arrivals += more
                await until(station.talk(traces) + 1)
        else:
            packet = await station.caught_up() or station.packet(body)
            traces, more = traffic(station, rng, kinds, ps() + (5 + 1.7 * len(packet[2])) * US)
            arrivals += more
            if when == "waits":                            # written before, ordered at any moment of the first one
                station.later = packet, more[0].start + rng.uniform(1.3, (more[0].end - more[0].start) / US + 2) * US
            else:
                station.queue.append(packet)
            await until(station.talk(traces) + 1)
        stop = ps() + 40 * MS
        while len(station.replies) == count and ps() < stop:
            await Timer(5, "us")
        need(len(station.replies) > count, f"no answer to {len(body)} bytes, {kinds}")
        await station.caught_up()
        await Timer(20, "us")
    await host.stop()
    await station.still()
    with point(f"12, 13 and 14 every packet goes out whole, {title}"):
        same(whole_ones(station, begin), [padded(body) for body in mine])
    with point(f"13 the answers of the host, {title}"):
        station.well(len(mine))
    with point(f"6 what comes in is told or counted, {title}"):
        kept, gone = judge_ring(station, arrivals, await station.drops())
        dut._log.info(f"MEASURED {title}: {len(mine)} packets of {min(map(len, mine))} to {max(map(len, mine))} bytes, {len(arrivals)} signals came in, {kept} frames for us told, {gone} without room")
    if when != "sends":
        with point(f"13 the wire with {title}"):
            model.collisions([(begin - 1, 0), *[step for step in station.td.trace[1:] if step[0] >= begin]], station.said)
    point.end()


@cocotb.test()
@cocotb.parametrize(area=[1024, 984, 264, 0])
async def tenbase_full(dut, area):
    """Correction 2: the host reads late, one frame at a time or all. No unread frame is written over, and each good one for us that has
    no room is counted. Broken, foreign and too long ones are not counted, whether they had room or not."""
    point, rng = Points(dut), draw(f"full {area}")
    area = area or rng.randrange(300, 940)
    station = Station(dut, rng)
    await station.open(area=area)
    arrivals, room, high = [], area - FIRST, min(1514, 2 * (area - FIRST) - 4)

    def fill(words):
        """Sizes of frames that take so many words together, 16 frames at the most."""
        sizes = []
        while words >= 32:
            some = min(759, words) if words - min(759, words) in (0, *range(32, words)) else words - 32
            some = some if words < 64 or some == words and rng.random() < 0.5 or len(sizes) > 8 else rng.randrange(32, min(727, words - 32) + 1)
            sizes.append(2 * some - 4)
            words -= some
        return sizes

    exact = [fill(room - 1) + [60], fill(room + 1) + [60], [60] * 20, [rng.randrange(60, 64) for _ in range(18)], [high, 60, high, 60]]
    for turn in range(15):
        if turn < len(exact):                              # to the last word and the last descriptor, and nothing is read before the end
            sizes, kinds = exact[turn], ["ours"] * len(exact[turn])
        else:
            count = rng.randrange(3, 24) if turn % 2 else rng.randrange(1, 8)
            sizes = [rng.choice((60, rng.randrange(60, 130))) if turn % 2 else rng.choice((high, rng.randrange(60, high + 1), mixed(rng))) for _ in range(count)]
            kinds = [rng.choice(("ours", "ours", "ours", "foreign", "broken", "broken" if turn % 2 else "long")) for _ in range(count)]
        traces, more = traffic(station, rng, kinds, ps() + 5 * US, sizes, gap=lambda k: rng.choice((GAP, GAP, rng.uniform(10, 200) * US)))
        arrivals, end = arrivals + more, station.talk(traces)
        while turn >= len(exact) and rng.random() < 0.6:   # some are read in between, at any moment
            await until(rng.uniform(ps(), max(ps() + 1, end)))
            await station.look(most=1)
        await until(end + 60 * US)
        await station.look()
        await station.look()
    with point(f"6 and 11 nothing unread is lost, and the rest is counted, cut at {area}"):
        kept, gone = judge_ring(station, arrivals, await station.drops())
        dut._log.info(f"MEASURED cut at {area}: {len(arrivals)} signals, {kept} frames for us told, {gone} without room and counted, at most {station.most_waiting} unread")
        need(gone >= 5, "the bench made too few without room")
    with point(f"1 and 6 a frame each way after that, cut at {area}"):
        before, since = len(station.told), ps()
        body = content(rng, 60, station.own)
        await station.serve(station.talk([model.wave(body, ps() + US, rng=rng)]) + 100 * US)
        heard(station, [body], before)
        if area < 984:
            back = content(rng, 64)
            station.send(back)
            await station.finish()
            await station.still()
            station.well(1)
            same(whole_ones(station, since), [back])
    point.end()


@cocotb.test()
@cocotb.parametrize(sense=[True, False], area=[264, 900, 1024])
async def tenbase_nonsense(dut, sense, area):
    """Correction 2: orders that are not valid, by their place, their length or their end, and good ones between them. The host is told
    65533 and nothing is sent. With the cut at 1024 no order is valid."""
    point, rng = Points(dut), draw(f"nonsense {sense} {area}")
    station = Station(dut, rng)
    await station.open(area=area, sense=sense)
    begin, mine, high = ps(), [], min(1514, 2 * (END - 1 - area))
    orders = [(at, 60) for at in (0, 1, 187, 223, FIRST, area - 32, area - 1, END, END + 1, 2048 + min(area, 980), 4096 + min(area, 980), 32768 + min(area, 980), 65533, 65535)]
    orders += [(at, 60) for at in (END + area, rng.randrange(FIRST, area), rng.randrange(END, 65536))]
    if area < END:
        orders += [(area, count) for count in (0, 1, 13, 1515, 1516, 1518, 2047, 2048, 4096 + 60, 0x7FFF, 0x8000, 0x8000 + 60, 65535, rng.randrange(1515, 65536))]
        orders += [(END - 1, 60), (END - 1, 1), (END - 1, 65535), (END - 30, 60), (END - 31, 62), (END - 7, 14)]     # the end is one word too far, or more
        fits = END - 1 - area                              # words of data behind the count
        if 2 * fits < 1514:
            orders += [(area, 2 * fits + 1), (area, 1514)]
        orders += [(END - 8, 14), (END - 31, 60), (area, high), (area, 14)] * 2
    rng.shuffle(orders)
    wrong = []
    for at, count in orders:
        words, since = (count + 1) // 2, ps()
        fine = area <= at < END and 14 <= count <= 1514 and at + 1 + words <= END
        body = content(rng, count) if fine else b""
        if at < END and (at >= FIRST or at == 223):
            old = await station.chip.read(DATA, at)
            await station.chip.write(DATA, at, program.packet(body) if fine else [count])
        await station.fire((at, count, None))
        await station.finish(20 * MS)
        await station.still()
        if at == 223:                                      # a word of the chip itself
            await station.chip.write(DATA, at, old)
        reply, sent = station.replies[-1].word, [step for step in station.td.trace if step[0] >= since]
        sent = [part for part in model.bursts(sent) if len(part) > 2]
        if fine:
            mine.append(body)
        if reply != (at + 1 + words if fine else BAD) or len(sent) != fine:
            wrong.append(f"place {at}, {count} bytes: the answer is {reply}, {len(sent)} signals, the first of {(sent[0][-1][0] - sent[0][0][0]) / US if sent else 0:.0f} us")
    for text in wrong:
        dut._log.info(f"WRONG {text}")
    title = f"{'half' if sense else 'full'} duplex, cut at {area}"
    with point(f"note: {len(orders) - len(mine)} orders that are not valid, {title}"):
        need(not wrong, f"{len(wrong)} of {len(orders)} are wrong: {wrong[:3]}")
    with point(f"1 the good ones between them, {title}"):
        same(whole_ones(station, begin), [padded(body) for body in mine])
    point.end()


@cocotb.test()
@cocotb.parametrize(moment=["backoff", "sends"])
async def tenbase_changed(dut, moment):
    """Correction 2: the host, or anything else, writes nonsense over the count of a packet. backoff: between two tries, so the next try
    has to find it. sends: at any moment of the frame. No signal may be longer than a frame."""
    point, rng, wrong, seen = Points(dut), draw(f"changed {moment}"), [], {}
    station = Station(dut, rng)
    await station.open(area=600)
    for turn in range(24):
        body, since, count = content(rng, rng.choice((60, 200, rng.randrange(60, 800)))), ps(), len(station.replies)
        new = rng.choice((0, 1, 13, 1515, 0x8000, 65535, rng.randrange(1515, 65536), rng.randrange(1515, 65536)))
        packet = await station.prepare(body)
        await station.fire(packet)
        start = await begins(station, since)
        if moment == "backoff":
            await until(start + rng.uniform(1, 50) * US)
            await station.say(model.signal([1, 0] * 48, ps() + 1, idle=0))
            while station.td.trace[-1][1]:
                await Timer(100, "ns")
            await station.chip.write(DATA, packet[0], [new])       # done 3.3 us after the chip stopped. The next try is 9.6 away at least
        else:
            await until(start + rng.uniform(-3, (8 + len(body)) * 0.8) * US)
            await station.chip.write(DATA, packet[0], [new])
        stop = ps() + 70 * MS
        while len(station.replies) == count and ps() < stop:
            await station.look()
            await Timer(10, "us")
        await station.still()
        parts = [part for part in model.bursts([step for step in station.td.trace[1:] if step[0] >= since]) if len(part) > 2]
        word = station.replies[-1].word if len(station.replies) > count else None
        longest = max(part[-1][0] - part[0][0] for part in parts)
        what = "success" if word == packet[0] + 1 + (len(body) + 1) // 2 else word
        seen[what] = seen.get(what, 0) + 1
        if longest > LONGEST or word is None or moment == "backoff" and (len(parts) != 1 or word != BAD):
            wrong.append(f"{len(body)} bytes became {new}: the answer is {word}, {len(parts)} signals, the longest of {longest / US:.0f} us")
        if what == "success":                              # then it has to be true
            try:
                same(model.read_frame(parts[-1]).body, padded(body))
            except AssertionError as why:
                wrong.append(f"{len(body)} bytes became {new}: success, but {str(why)[:80]}")
        if word is None or longest > LONGEST:
            break
    for text in wrong:
        dut._log.info(f"WRONG {text}")
    dut._log.info(f"MEASURED the count is changed, {moment}: the answers are {seen}")
    with point(f"note: nonsense in the count, {moment}"):
        need(not wrong, f"{len(wrong)} of {turn + 1} are wrong: {wrong[:3]}")
    with point(f"1 a good packet after that, {moment}"):
        since, body = ps(), content(rng, 300)
        station.send(body)
        await station.finish(20 * MS)
        await station.still()
        station.well(1)
        same(whole_ones(station, since), [body])
    point.end()


@cocotb.test()
@cocotb.parametrize(kind=["ours", "foreign", "broken", "long"], part=[0, 1])
async def tenbase_move(dut, kind, part):
    """Correction 2: the host moves the cut at any phase of a frame that comes in: part 0 near its start and its end, part 1 anywhere.
    Nothing wrong is told, what was over before the ring was closed is told, and after the move a frame each way is right."""
    point, rng = Points(dut), draw(f"move {kind} {part}")
    station = Station(dut, rng)
    await station.open(area=700)
    wrong, slow, fate, mine, begin = [], 0, {"told": 0, "counted": 0, "neither": 0}, [], ps()
    during = 0
    for turn in range(20 if kind == "long" else 45):
        area, counted, before = rng.choice((264, 984, 1024, rng.randrange(300, 980))), await station.drops(), len(station.told)
        size = rng.choice((60, 76, rng.randrange(60, min(300, 2 * (station.area - FIRST) - 4) + 1))) if station.area > 300 else rng.choice((60, 68, 74))
        if turn % 5 == 0 and station.area > 500:           # as long as the ring takes, and then the packets get most of its place
            size, area = min(1514, 2 * (station.area - FIRST) - 6), rng.choice((264, 300))
        traces, (one,) = traffic(station, rng, [kind], ps() + 90 * US, [size])
        place = rng.choice((one.start + rng.uniform(-8, 4) * US, one.end + rng.uniform(-6, 12) * US)) if not part else rng.uniform(one.start - 60 * US, one.end + 40 * US)
        station.talk(traces)
        await until(place)
        closing = ps()
        closed, opening = await station.move(area)
        slow, asked = max(slow, closed - closing), None
        if area < 1024:
            high = min(1514, 2 * (END - 1 - area))
            mine.append(content(rng, high if turn % 5 == 1 or high < 200 else rng.randrange(14, 200)))
            if one.start + 2 * US < ps() < one.end - 2 * US:    # the old frame is still there. What it may write must not hit this one
                asked = len(mine[-1])
                station.send(mine[-1])
                await station.look()
        await until(one.end + 30 * US)
        await station.look()
        if asked:
            during += 1
            await station.finish()
            await station.still()
        # one more that fits for certain, and a packet of the host at the edge of its part
        after, since = content(rng, rng.choice((60, 64, 70)), station.own), ps()
        end = station.talk([model.wave(after, ps() + US, rng=rng, shake=8 * NS)])
        await station.serve(end + 40 * US)
        await station.look()
        got = [told.data for told in station.told[before:]]
        gone = await station.drops() - counted & 0xFFFF
        text = f"{one.kind}, {len(one.data)} bytes, closed from {(closing - one.start) / US:+.2f} us after its start, {(closing - one.end) / US:+.2f} after its end, until {(opening - one.start) / US:+.2f}, cut to {area}"
        if got[-1:] != [model.filled(after)]:
            wrong.append(f"{text}: the next frame is not told, but {len(got)} others")
        rest = got[:-1]
        if rest and rest != [one.data] or rest and not one.ours:
            wrong.append(f"{text}: told is {[data[:12].hex(' ') for data in rest]}")
        elif one.ours and not rest and one.end + 20 * US < closing:
            wrong.append(f"{text}: it was over before, and is not told")
        if gone > (one.ours and not rest):
            wrong.append(f"{text}: {gone} are counted without room")
        if one.ours:
            fate["told" if rest else "counted" if gone else "neither"] += 1
        if area < 1024:
            if not asked:
                station.send(mine[-1], area)
                await station.finish()
                await station.still()
            if station.replies[-1].word != station.replies[-1].at + 1 + (len(mine[-1]) + 1) // 2:
                wrong.append(f"{text}: the answer to {len(mine[-1])} bytes is {station.replies[-1].word}")
    for text in wrong:
        dut._log.info(f"WRONG {text}")
    dut._log.info(f"MEASURED the cut is moved, {kind}, part {part}: the ring is closed at most {slow / US:.0f} us after the order, {during} packets were handed over while the frame was still there" + (f", and the frame was {fate}" if kind == "ours" else ""))
    with point(f"note: the cut is moved {turn + 1} times, {kind}, part {part}"):
        need(not wrong, f"{len(wrong)} are wrong: {wrong[:2]}")
    if kind == "ours":
        with point(f"note: a good frame that is lost while the cut is moved is counted, part {part}"):
            need(not fate["neither"], f"{fate['neither']} of {turn + 1} are not told and not counted")
    with point(f"1 the packets after each move, {kind}, part {part}"):
        same(whole_ones(station, begin), [padded(body) for body in mine])
    point.end()


# ---- A short version for the gates -----------------------------------------------------------------------

@cocotb.test()
async def tenbase_gates(dut):
    """A few frames each way, a wrong one, the filter, deferral and one collision, in 2 ms."""
    point, rng = Points(dut), draw("gates")
    station = Station(dut, rng)
    await station.open()
    begin = ps()
    bodies = [content(rng, size, to) for size, to in ((60, station.own), (60, station.own), (75, EVERYBODY), (60, b"\x02" + bytes(5)), (90, station.own))]
    end = station.talk(schedule(rng, bodies, ps() + 5 * US, options=lambda k: {"ppm": (-100, 100)[k % 2], "shake": 8 * NS, "missing": k}, spoils={1: "check"}))
    with point("6, 7 and 8 good frames, one with a wrong check sequence, one for somebody else"):
        await station.serve(end + 250 * US)
        heard(station, [bodies[0], bodies[2], bodies[4]])
    mine = [content(rng, 14), content(rng, 101)]
    with point("1 to 3 two frames are sent, the second one waits for somebody else"):
        station.send(mine[0])
        await station.finish()
        packet = await station.prepare(mine[1])
        end = station.talk([model.wave(content(rng, 60, station.own), ps() + US, rng=rng)])
        await Timer(3, "us")
        await station.fire(packet)
        await station.finish()
        await station.still()
        station.well(2)
        outgoing(station, mine, begin)
        need(station.frames(begin)[1].start >= end - 300 * NS + GAP, "too early after the other one")
    with point("13 one collision"):
        since, body = ps(), content(rng, 60)
        host = Host(station)
        station.send(body)
        start = await begins(station, since)
        await until(start + 20 * US)
        await station.say(model.signal([1, 0] * 40, ps() + 1, idle=0))
        while len(station.replies) < 3 and ps() < since + 2 * MS:
            await Timer(5, "us")
        await host.stop()
        await station.still()
        station.well(1)
        seen = model.collisions([(station.start, 0), *[step for step in station.td.trace if step[0] >= since]], station.said)
        same(len(seen), 1)
    point.end()


@cocotb.test()
async def tenbase_gates_ring(dut):
    """Correction 2 in 2 ms: a packet waits while a longer foreign frame goes by, a frame fits, the next one does not and is counted, an
    order is not valid, and the cut is moved."""
    point, rng = Points(dut), draw("gates ring")
    station = Station(dut, rng)
    await station.open(area=264)
    begin, mine = ps(), [content(rng, 150), content(rng, 78)]
    with point("12 a packet waits while a frame for somebody else goes by that is longer than the ring"):
        packet = await station.prepare(mine[0], 264)
        end = station.talk([model.wave(content(rng, 200, b"\x02" + bytes(5)), ps() + US, rng=rng)])
        await Timer(5, "us")
        await station.fire(packet)
        await station.finish()
        await station.still()
        station.well(1)
        same(whole_ones(station, begin), [mine[0]])
        need(min(step[0] for step in station.td.trace if step[0] >= begin) >= end, "it does not wait")
    with point("6 and 11 one frame fits, the next one is counted"):
        traces, arrivals = traffic(station, rng, ["ours", "ours"], ps() + 10 * US, [60, 61], ppm=False)
        await until(station.talk(traces) + 30 * US)
        await station.look()
        same(judge_ring(station, arrivals, await station.drops()), (1, 1))
    with point("note: an order that is not valid"):
        await station.fire((263, 60, None))
        await station.finish()
        same(station.replies[-1].word, BAD)
    with point("note: the cut is moved, and a frame goes each way"):
        since, before, after = ps(), len(station.told), content(rng, 60, station.own)
        await station.move(984)
        await station.serve(station.talk([model.wave(after, ps() + US, rng=rng)]) + 60 * US)
        heard(station, [after], before)
        station.send(mine[1], 984)
        await station.finish()
        await station.still()
        station.well(1)
        same(whole_ones(station, since), [mine[1]])
    point.end()
