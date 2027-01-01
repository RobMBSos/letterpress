# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The bench for tools/core/tenbase.py, by the author of tenbase_model.py. The program is of the other author and a black box here:
the host does what its host note says. A check prints "POINT <number> ... yes" or "no", the numbers are those of tenbase_scope.md.
bench.sh runs it.

The far end (tenbase_model.wave, pulse, burst) drives the pair RD, tenbase_model.read and collisions judge the pair TD. One task is the
host: it alone uses the SPI. It reads the receive ring, hands over frames, drains the completions and polls the state of the link."""

import base64
from collections import namedtuple
import hashlib
import json
from pathlib import Path
import random
import struct
import zlib

import cocotb
from cocotb.triggers import RisingEdge, Timer

from bench_common import MS, NS, US, WRONG, Points, Record, draw, fresh, ps, same, until
from chip import DATA, MAILBOX
from core import tenbase as program
from standards import ethernet_frame, need
import tenbase_model as model
from tenbase_model import BIT, EVERYBODY, GAP, SHAKE, SLOT, SPOILS, STEADY, Frame, Pulse

FIRST, END, ROOM = 224, 1024, 800                          # the ring and the packets of the host share this, the host says where it is cut
DESCRIPTORS = 16                                           # as many frames may wait for the host
LATE, BAD, BUSY = 65534, 65533, 65532                      # a hit that was seen too late, an order that is not valid, a wire that is never free
LONGEST = ((8 + 1518) * 8 + 100) * BIT + US                # no signal of the chip may last longer, jam and start of idle included
LOW, HIGH = 10, 13                                         # both wires equal, and which level they have
READ = 1700 * NS                                           # one word over SPI, with some room
PERIOD = 16668                                             # ps, the clock of the chip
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
        self.dut.__getattr__("in").value = 0x1C | {1: 1, -1: 2, 0: self.quiet, LOW: 0, HIGH: 3}[level]

    async def open(self, group=None, filtering=True, sense=True, up=True, own=None, area=900, first=None):
        """area: the first word for packets of the host. What is below it, from 224 on, is the ring for what comes in.
        first: the first frame begins then, or whole clocks later. It is a time of a clock that has an edge at 0."""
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
        if first is not None:
            await RisingEdge(self.dut.clk)                 # each test starts the clock anew, so its edges are not at whole periods
            phase = ps() % PERIOD
            self.later_by = max(0, -(-(ps() + US - first) // PERIOD)) * PERIOD + phase
            await until(first + self.later_by - US)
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
                if self.pieces:                            # many short transfers in the place of a long one
                    some = min(some, self.rng.randrange(1, 40))
                    await Timer(self.rng.randrange(1, 4000), "ns")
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

    read_up_to, pieces, babbles = 0, False, False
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
        with point("note: 502 program words with the loader"):
            same(station.chip.top, 502)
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
@cocotb.parametrize(ppm=[-100, 100], shake=[10, 11, 12, 12.5, 13, 13.5])
async def tenbase_thousand(dut, ppm, shake):
    """Added for correction 1: 1000 frames of mixed length at one place of the tolerance. The note of
    correction 2 promised 11 ns, the last note of 7a3bd00 promises 10 and names losses from 11 on. The sheet asks for 13.5."""
    point, rng = Points(dut), draw(f"thousand {ppm} {shake}")
    station = Station(dut, rng)
    await station.open(area=1024)
    good, lost, false = await stream(station, rng, 1000, ppm, shake)
    dut._log.info(f"MEASURED at {ppm:+d} ppm and {shake} ns: {lost} of {good} frames lost, {false} told that nobody sent")
    with point(f"6 nothing false in 1000 frames at {ppm:+d} ppm and {shake} ns"):
        assert not false, f"{false} are told"
    with point(f"{'note:' if shake <= 10 else '5'} 1000 frames at {ppm:+d} ppm and {shake} ns", soft=shake in (11, 12, 12.5, 13)):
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
    dut._log.info(f"MEASURED {station.chip.top} program words for full duplex")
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


def unaware(begin, signs):
    """A signal that began less than 1000 ns before the first edge of the chip and is over at that edge. Point 12 gives the chip so long to know
    of a signal, so it cannot know that it is over. The sheet of correction 4 names one more try for it as a limit."""
    return [(a, b) for a, b in signs if b <= begin and begin - a < US]


PARTS = {"first": (0.2, 2.2), "second": (2.2, 4.2), "third": (4.2, 6.3), "before": (-3.0, 0.2), "gap": (0.5, 12.5), "body": (6.4, 60)}      # us


@cocotb.test()
@cocotb.parametrize(when=list(PARTS))
async def tenbase_preamble(dut, when):
    """Point 13 for signals that are short. Another seed of tenbase_collision found one of 3.2 us that began and ended inside of the preamble of
    the chip, and the host was told a success. One signal 1010... of 0.4 to 6.4 us for each frame of the host. first, second, third: it
    begins 0.2 to 6.3 us after the first edge. before: 3 us before it up to 0.2 us after it, on a wire that was silent for long. gap: 0.5
    to 12.5 us after a frame of somebody else, for which the chip waits. body: anywhere behind the preamble.
    The chip may take 1000 ns to know of a signal (point 12). So 1 us or more while it sends has to lead to a new try or to 65534, and less
    is only told. A signal that began 1 us or more before the first edge has to put the frame off, until 9.6 us after it."""
    point, rng, title = Points(dut), draw(f"preamble {when}"), f"{when}, signals of 1 us and more"
    station = Station(dut, rng)
    await station.open(area=700)
    low, high = PARTS[when]
    lengths = [4, 6, 8, *range(10, 65, 2)] if when != "gap" else [6, *range(10, 65, 6)]
    if when == "body":
        cells = [(rng.uniform(low, high), length) for length in lengths for _ in range(20)]
    else:
        step = 0.1 if when != "gap" else 0.25
        cells = [(low + step * (k + rng.random()), length) for k in range(round((high - low) / step)) for length in lengths]
    rng.shuffle(cells)
    usual, delays, rows, wrong, apart, ours = None, [], [], [], [], 0
    for turn, (place, length) in enumerate([(None, 0)] * (0 if when == "gap" else 8) + cells):
        if turn % 40 == 0:                                 # the link has to stay up
            await station.say(model.wave(content(rng, 60, station.own), ps() + US, rng=rng))
            await station.serve(ps() + 120 * US)
            ours += 1
        body, count, said = content(rng, rng.randrange(40, 62)), len(station.replies), len(station.said)
        packet, since, first = await station.prepare(body), ps(), rng.randrange(2)
        shape = [(k + first) % 2 for k in range(length)]
        if when == "gap":
            foreign = model.wave(content(rng, 60, b"\x06" + rng.randbytes(5)), ps() + US, rng=rng)
            over = station.talk([foreign])
            await until(over - 20 * US)
            await station.fire(packet)
            other = model.signal(shape, over + place * US, idle=0)
            await station.say(other)
        else:
            fired = ps()                                   # when the order begins on the SPI, it takes 3.4 us
            if when == "before" and place is not None:
                other = model.signal(shape, fired + usual + place * US, idle=0)
                need(other[0][0] > ps(), "the bench is late")
                station.talk([other])
                await station.fire(packet)
                await until(other[-1][0])
            else:
                await station.fire(packet)
                while len(station.td.trace) < 2 or station.td.trace[-1][0] < fired or station.td.trace[-1][1] != -1:
                    need(ps() < fired + MS, "the chip does not begin")
                    await Timer(20, "ns")
                start = station.td.trace[-1][0]
                if place is None:
                    delays.append(start - fired)
                    usual = sorted(delays)[len(delays) // 2]
                else:
                    other = model.signal(shape, start + place * US, idle=0)
                    await station.say(other)
        while len(station.replies) == count:
            need(ps() < since + 30 * MS, "no completion")
            await station.look()
            await Timer(5, "us")
        while station.td.trace[-1][1] or ps() - station.td.trace[-1][0] < US:
            await Timer(1, "us")
        reply, trace = station.replies[-1], [step for step in station.td.trace[1:] if step[0] >= since]
        parts = [part for part in model.bursts(trace) if len(part) > 2]
        good = reply.word == reply.at + 1 + (reply.size + 1) // 2
        what = "again" if good and len(parts) > 1 else "success" if good else "late" if reply.word == LATE and len(parts) == 1 else f"{reply.word} after {len(parts)} tries"
        try:
            same(model.read_frame(parts[-1]).body, bytes(body) + bytes(max(0, 60 - len(body))))
            if what == "again":
                heard_here, begin = [(since - 1, 0), *station.said[said:]], parts[0][0][0]
                if place is not None and unaware(begin, [(other[0][0], other[-1][0])]):
                    apart.append((round((other[0][0] - begin) / US, 3), length / 10, round((begin - other[-1][0]) / US, 3)))
                    heard_here[-1] = begin + 1, 0          # judged like a signal that is still there, so the jam has to be right
                model.collisions([(since - 1, 0), *trace], heard_here)
            need(what in ("again", "success", "late"), what)
        except AssertionError as why:
            wrong.append(f"{place} us, {length / 10} us long, {what}: {str(why)[:120]}")
        if place is not None:
            begin, a, b = parts[0][0][0], other[0][0], other[-1][0]
            shared = min(b, parts[0][-1][0]) - max(a, begin)
            rows.append((round((a - begin) / US, 3), length / 10, round(shared / US, 3), what, place, (begin - b) / US))
            dut._log.info(f"HIT {when} {rows[-1][0]:+.3f} us after the first edge, {length / 10} us long from a {shape[0]}, {max(0, shared) / US:.3f} us together: {what}, asked {place:.3f}")
        station.td.trace = station.td.trace[-1:]
        await Timer(20, "us")
    await station.serve(ps() + 300 * US)
    for text in wrong[:20]:
        dut._log.info(f"WRONG {text}")
    if delays:
        dut._log.info(f"MEASURED {when}: the chip begins {min(delays) / US:.3f} to {max(delays) / US:.3f} us after an order begins on the SPI, the wire silent")

    def told(list_of):
        return f"{len(list_of)}, as (us from the first edge, us long): {[row[:2] for row in sorted(list_of)[:10]]}"

    hit = [row for row in rows if row[2] >= 1]
    missed, little = [row for row in hit if row[3] == "success"], [row for row in rows if 0 < row[2] < 1]
    knew = [row for row in rows if row[0] <= -1 and row[1] >= 1]
    rude = [row for row in knew if row[5] < 9.599]
    dut._log.info(f"MEASURED {when}: {len(hit)} signals met the chip for 1 us or more, {len(missed)} of them ended in a success. Of {len(little)} that met it for less, {sum(row[3] == 'success' for row in little)}")
    dut._log.info(f"MEASURED {when}: {len(knew)} signals began 1 us or more before the chip, {len(rude)} of them did not put it off")
    if when in ("before", "gap"):
        with point(f"13 {title}: no new try for a signal that is over just before the first edge, a limit of the sheet", soft=True):
            need(not apart, f"{len(apart)}, as (us from the first edge, us long, us that it was over): {sorted(apart)[:10]}")
    with point(f"13 {title}: the wire and the answer of every frame"):
        need(not wrong, f"{len(wrong)} of {len(rows)} are wrong: {wrong[:2]}")
    with point(f"13 {title}: no success for a frame that was hit"):
        need(not missed, told(missed))
    with point(f"12 {title}: the chip waits for what it can know of, and 9.6 us more"):
        early = [row for row in rude if when != "gap" or row[4] < 6.4]
        need(not early, told(early))
    if when == "gap":                                      # 4.2.3.2.1 lets a station go on in the last third of the gap
        with point(f"12 {title}: the same for a signal in the last third of the gap", soft=True):
            late = [row for row in rude if row[4] >= 6.4]
            need(not late, told(late))
    with point(f"6 {title}: only the whole frames are told"):
        same(len(station.told), ours)
    point.end()


def reads(part):
    """The body of a whole frame, or None."""
    try:
        return model.read_frame(part).body
    except AssertionError:
        return None


def carries(part, body):
    """True if this is a whole frame with these bytes, whatever its check sequence says."""
    try:
        bits = model.bits_in(model.halves(part)[0])
    except AssertionError:
        return False
    return len(bits) == 64 + 8 * (len(body) + 4) and model.bytes_of(bits[64:])[:-4] == body


AFTER = ["frame", "foreign", "broken", "piece", "gap", "pulse", "hit", "late", "tail"]


@cocotb.test()
@cocotb.parametrize(after=AFTER)
async def tenbase_unhit(dut, after):
    """Point 13 the other way round: a frame that nobody hit goes out once, and the answer is a success. Just before it something happens that
    the chip could take for a hit. frame, foreign, broken: a frame comes in, and the order is given at any time from its start to 15 us
    after its end. piece: the same with 1010... of 0.3 to 9.6 us. gap: a frame, and then a piece while the chip waits. pulse: a link pulse
    or a burst. hit: the frame before is hit and sent again. late: it is hit in its last 0.8 us and told as 65534. tail: a piece begins in
    the 2 us after its end. In the last three the next order is given while the first one is on its way, or after its answer.
    A frame that met a signal after all is not judged here. Link pulses inside of a frame are told apart: no clause of the sheet names them."""
    point, rng = Points(dut), draw(f"unhit {after}")
    station, area = Station(dut, rng), 700
    await station.open(area=area)
    await station.serve(ps() + 100 * US)
    pair, wrong, met, clean, inside, apart, ours, count = after in ("hit", "late", "tail"), [], 0, 0, [], [], 0, 160
    for turn in range(count):
        first, body = (content(rng, rng.randrange(40, 61)) for _ in range(2))
        if turn % 30 == 0:                                 # the link stays up
            await station.say(model.wave(content(rng, 60, station.own), ps() + US, rng=rng))
            await station.serve(ps() + 120 * US)
            ours += 1
        station.td.trace, answers, since = station.td.trace[-1:], len(station.replies), ps()
        packet = await station.prepare(body, area + 200)
        if pair:
            before = await station.prepare(first, area)
            await station.fire(before)
            start = await begins(station, since)
            length = (8 + 60 + 4) * 8 * BIT * 1.00008
            place = {"hit": rng.uniform(US, length - 3 * US), "late": length - rng.uniform(0.05, 0.8) * US, "tail": length + rng.uniform(0.45, 2) * US}[after]
            other = [model.signal([1, 0] * rng.randrange(5, 49), start + place, idle=0)]
            station.talk(other)
            if rng.random() < 0.5:                         # at any time while the first one is on its way
                await until(start + rng.uniform(5, 75) * US)
                while (await station.chip.status())["in"] & 1:
                    await Timer(US, "ps")
                await station.fire(packet)
            else:
                while len(station.replies) == answers:
                    need(ps() < since + 30 * MS, "no completion")
                    await station.look()
                await Timer(rng.choice((1, rng.randrange(1, 40000))), "ns")
                await station.fire(packet)
        else:
            at, piece = ps() + 20 * US, lambda when: model.signal([1, 0] * rng.randrange(2, 49), when, idle=0)
            if after == "piece":
                other = [piece(at)]
            elif after == "pulse":
                other = [model.pulse(at, rng.uniform(60, 200) * NS)] if rng.random() < 0.6 else [model.pulse(at + k * 62.5 * US) for k in range(3)]
            else:
                to = b"\x06" + rng.randbytes(5) if after != "frame" else station.own
                ours += after == "frame"
                other = [model.wave(content(rng, 60, to), at, rng=rng, spoil=rng.choice(SPOILS[:5]) if after == "broken" else None)]
            over = other[-1][-1][0]
            if after == "gap":
                other.append(piece(over + rng.uniform(0.5, 11) * US))
            station.talk(other)
            low = over - 12 * US if after in ("gap", "pulse", "piece") else at
            await until(max(ps() + 1, rng.uniform(low, over + (15 if after != "gap" else 0) * US) - 3.4 * US))
            await station.fire(packet)
        while len(station.replies) < answers + 1 + pair:
            need(ps() < since + 40 * MS, "no completion")
            await station.look()
            await Timer(3, "us")
        await until(max(ps() + 1, other[-1][-1][0] + US))
        while station.td.trace[-1][1] or ps() - station.td.trace[-1][0] < US:
            await Timer(1, "us")
        parts = [part for part in model.bursts([step for step in station.td.trace[1:] if step[0] >= since]) if len(part) > 2]
        before = None
        if pair:                                           # the parts of the first order end with its whole frame. Without a right one,
            asked = first + bytes(60 - len(first))         # one that is wrong: a part that was hit can be as long, if its jam ends there
            whole = [k for k, part in enumerate(parts) if reads(part) == asked] or [k for k, part in enumerate(parts) if carries(part, asked)]
            before, parts = (parts[whole[0]], parts[whole[0] + 1:]) if whole else (None, [])
        reply, signs = station.replies[-1], [(a, b) for trace in other for _, a, b in model.activity(trace)]
        try:
            need(before or not pair, "the frame before did not go out")
            if before:
                model.read_frame(before)
            need(parts, "the frame did not go out")
            shared = [(a, b) for a, b in signs if a < parts[0][-1][0] and b > parts[0][0][0]]
            if shared and after == "pulse":
                inside.append("success" if len(parts) == 1 and reply.word == reply.at + 1 + (reply.size + 1) // 2 else "again" if len(parts) > 1 else str(reply.word))
            elif shared:
                met += 1
            elif len(parts) > 1 and unaware(parts[0][0][0], signs):
                apart.append(round((parts[0][0][0] - max(b for a, b in signs)) / US, 3))
            else:
                clean += 1
                ago = min((parts[0][0][0] - b for a, b in signs if b <= parts[0][0][0]), default=0) / US
                need(len(parts) == 1, f"{len(parts)} tries, the last signal was over {ago:.3f} us before the first edge")
                need(reply.word == reply.at + 1 + (reply.size + 1) // 2, f"the answer is {reply.word}, the last signal was over {ago:.3f} us before the first edge")
                same(model.read_frame(parts[0]).body, bytes(body) + bytes(max(0, 60 - len(body))))
        except AssertionError as why:
            wrong.append(f"number {turn}: {str(why)[:150]}")
        await Timer(20, "us")
    await station.serve(ps() + 300 * US)
    for text in wrong[:20]:
        dut._log.info(f"WRONG {text}")
    dut._log.info(f"MEASURED after {after}: {clean} frames that nobody hit, {len(wrong)} of them wrong, {met} that met a signal are left out, {len(apart)} sent again for one that was over just before: {sorted(apart)[:8]}"
                  + (f". With a link pulse inside: {[(what, inside.count(what)) for what in sorted(set(inside))]}" if inside else ""))
    with point(f"13 after {after}: a frame that nobody hit goes out once and is a success"):
        need(not wrong, f"{len(wrong)} of {clean} are wrong: {wrong[:2]}")
        need(clean >= count // 4, f"only {clean} frames were not hit")
    with point(f"6 after {after}: only the whole frames for us are told"):
        same(len(station.told), ours)
    point.end()


@cocotb.test()
@cocotb.parametrize(width=[60, 100, 200])
async def tenbase_inside(dut, width):
    """Measured only: one link pulse of `width` ns somewhere inside of a frame of the chip. A partner sends one every 16 ms while it has nothing
    to send, also when it hears something, so this happens without a collision. Link pulses are no carrier, but no clause of the sheet says
    what the chip does with one that comes in while it sends. What has to hold: the wire is right, and the answer says what happened."""
    point, rng, count = Points(dut), draw(f"inside {width}"), 160
    station, rows, wrong = Station(dut, rng), [], []
    await station.open(area=700)
    for turn in range(count):
        if turn % 30 == 0:
            await station.say(model.wave(content(rng, 60, station.own), ps() + US, rng=rng))
            await station.serve(ps() + 120 * US)
        body = content(rng, rng.randrange(40, 61))
        packet, since, answers = await station.prepare(body), ps(), len(station.replies)
        station.td.trace = station.td.trace[-1:]
        await station.fire(packet)
        start = await begins(station, since)
        place = 0.3 + (turn + rng.random()) * 56.5 / count
        await station.say(model.pulse(start + place * US, width * NS))
        while len(station.replies) == answers:
            need(ps() < since + 40 * MS, "no completion")
            await station.look()
            await Timer(3, "us")
        while station.td.trace[-1][1] or ps() - station.td.trace[-1][0] < US:
            await Timer(1, "us")
        parts, reply = [part for part in model.bursts([step for step in station.td.trace[1:] if step[0] >= since]) if len(part) > 2], station.replies[-1]
        good = reply.word == reply.at + 1 + (reply.size + 1) // 2
        what = "success" if good and len(parts) == 1 else "again" if good else "late" if reply.word == LATE and len(parts) == 1 else f"{reply.word} after {len(parts)} tries"
        rows.append((round(place, 1), what))
        try:
            need(what in ("success", "again", "late"), "no answer of the sheet")
            same(model.read_frame(parts[-1]).body, bytes(body) + bytes(60 - len(body)))
        except AssertionError as why:
            wrong.append((*rows[-1], str(why)[:150]))
        await Timer(20, "us")
    dut._log.info(f"MEASURED one link pulse of {width} ns inside of a frame: " + ", ".join(
        f"{sum(w == what for _, w in rows)} {what} ({min(p for p, w in rows if w == what)} to {max(p for p, w in rows if w == what)} us after the first edge)" for what in sorted({w for _, w in rows})))
    with point(f"13 a link pulse of {width} ns inside of a frame is no collision", soft=True):
        need(all(what == "success" for _, what in rows), f"{sum(what != 'success' for _, what in rows)} of {count} are not a plain success")
    with point(f"13 a link pulse of {width} ns inside of a frame: the whole frame goes out in the end, and the answer is one of the sheet"):
        need(not wrong, f"{len(wrong)} are wrong: {wrong[:4]}")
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


# ---- Does the receiver ever stand still? --------------------------------------------------------------------
# Added for the version after 36f8180. There, seed letterpress, +100 ppm and 13 ns, nothing was told any more after frame 271.

async def attend(station, manner, ends, stop):
    """The host in one of several ways, until `stop`. ends: when the signals end."""
    rng, ends = station.rng, list(ends)
    station.pieces = manner == "pieces"
    while ps() < stop:
        if manner == "slow":
            await Timer(rng.randrange(300, 2500), "us")
        elif manner == "aimed":                            # a transfer begins near the end of a frame
            while ends and ends[0] < ps() + 15 * US:
                ends.pop(0)
            if ends:
                await until(ends[0] + rng.uniform(-15, 8) * US)
        await station.look()
        if manner == "recorded":
            await until(min(stop, ps() + station.rest)) if ps() < stop else None


def lost_ones(told, sent):
    """(numbers of `sent` that are missing in `told`, how many in `told` are not one of the next ones)"""
    place, missing, false = 0, set(range(len(sent))), 0
    for data in told:
        k = next((k for k in range(place, len(sent)) if sent[k] == data), None)
        if k is None:
            false += 1
        else:
            place = k + 1
            missing.discard(k)
    return sorted(missing), false


def longest_row(numbers):
    """The most numbers that follow each other."""
    best = row = 0
    for k, number in enumerate(numbers):
        row = row + 1 if k and numbers[k - 1] == number - 1 else 1
        best = max(best, row)
    return best


async def goes_on(station, rng, manner):
    """Two frames without a fault, after all is read. Gives how many of them are told."""
    bodies, before = [content(rng, rng.randrange(60, 80), station.own) for _ in range(2)], len(station.told)
    end = station.talk(schedule(rng, bodies, ps() + 5 * US))
    await attend(station, manner if manner != "slow" else "recorded", [], end + 300 * US)
    await station.look()
    got = [told.data for told in station.told[before:]]
    del station.told[before:]
    return sum(model.filled(body) in got for body in bodies)


@cocotb.test()
@cocotb.parametrize(manner=["recorded", "steady", "pieces", "aimed"])
async def tenbase_stop(dut, manner):
    """A fixed case, it does not depend on SEED: the 300 signals after which 36f8180 stood still, edge by edge the same. recorded: with the
    host as it was then, so that 36f8180 stops again. The others: the same signals with another host."""
    point, case = Points(dut), json.loads(Path(__file__).with_name("stop_case.json").read_text())
    rng = random.Random(case["draw"])
    station, edges = Station(dut, rng), []
    await station.open(area=1024, first=case["first"])
    same(station.own.hex(), case["own"])
    sent, plans, after = [], [], []
    for start, state in case["states"]:                    # all signals are made before the first one is played
        rng.setstate((3, tuple(state), None))
        bodies = [content(rng, mixed(rng), rng.choice((station.own, EVERYBODY))) for _ in range(50)]
        for _ in range(50):
            rng.random()
        plan = schedule(rng, bodies, start, gap=30 * US, options=loose(rng, 100, 13 * NS))
        edges += [step for trace in plan for step in trace]
        plans.append([[(when + station.later_by, level) for when, level in trace] for trace in plan])
        sent, after = sent + [model.filled(body) for body in bodies], after + [rng.getstate()]
    need(plans[0][0][0][0] > ps(), "the bench is late")
    station.talk([trace for plan in plans for trace in plan])
    for plan, state in zip(plans, after):
        rng.setstate(state)                                # the host draws from here on, as it did then
        await attend(station, manner, [trace[-1][0] for trace in plan], plan[-1][-1][0] + (1500 if manner == "recorded" else 800) * US)
    await station.look()
    same(hashlib.sha256(repr(edges).encode()).hexdigest(), case["digest"])
    missing, false = lost_ones([told.data for told in station.told], sent)
    drops = await station.drops()
    dut._log.info(f"MEASURED the fixed case, host {manner}: lost are {[k + 1 for k in missing]}, {drops} of them counted without room, all {station.later_by // PERIOD} clocks later than on 36f8180")
    with point(f"7 after a frame that is lost the next good ones are told, the fixed case, host {manner}"):
        need(longest_row(missing) < 5 or drops, f"{longest_row(missing)} in a row are missing, the last one told is number {max(set(range(300)) - set(missing)) + 1} of 300")
        need(longest_row(missing) < 12, f"{longest_row(missing)} in a row are missing")
        same(await goes_on(station, rng, manner), 2)
    with point(f"6 nothing false in the fixed case, host {manner}"):
        same(false, 0)
    point.end()


@cocotb.test()
@cocotb.parametrize(number=[0, 1], moved=[0, 3000])
async def tenbase_lost(dut, number, moved):
    """Two fixed cases, they do not depend on SEED: the two of 6000 frames at 11 ns that 7a3bd00 did not tell. Each one alone, at the same
    place of the clock, and once more 3 ns later, where 7a3bd00 tells it. They are counted apart from the random frames. The last note names
    these losses, so at its place a frame that is lost is only told here."""
    point, case = Points(dut), json.loads(Path(__file__).with_name("lost_case.json").read_text())[number]
    station, body = Station(dut, random.Random(f"lost {number}")), bytes.fromhex(case["body"])
    station.quiet = case["quiet"]
    shape = model.wave(body, 0, ppm=case["ppm"], missing=case["missing"], idle=0)[:-1]
    offsets = struct.unpack(f"<{len(shape)}h", zlib.decompress(base64.b64decode(case["offsets"])))
    trace = [(when + off, level) for (when, level), off in zip(shape, offsets)] + [tuple(step) for step in case["rest"]]
    same(hashlib.sha256(repr(trace).encode()).hexdigest(), case["digest"])
    need(max(map(abs, offsets)) <= 11 * NS, "an edge is off by more than 11 ns")
    await station.open(area=1024, own=bytes.fromhex(case["own"]))
    await RisingEdge(dut.clk)
    start = ps() + (30 * US) // PERIOD * PERIOD + case["phase"] + moved
    end = station.talk([[(when + start, level) for when, level in trace]])
    await station.serve(end + 200 * US)
    title = f"{len(body) + 4} bytes, {case['ppm']:+d} ppm, {moved / NS:g} ns later"
    told = [one.data for one in station.told]
    dut._log.info(f"MEASURED the fixed frame of {title}: {'told' if told else 'lost'}, {await station.drops()} without room")
    with point(f"{'note:' if moved else '5'} the fixed frame at 11 ns is told, {title}", soft=not moved):
        need(told, "it is lost")
    with point(f"6 nothing false, {title}"):
        need(told in ([], [model.filled(body)]), "other bytes are told")
    with point(f"7 the good frames after the fixed one, {title}"):
        same(await goes_on(station, station.rng, "recorded"), 2)
    point.end()


@cocotb.test()
@cocotb.parametrize(shake=[13.5, 11, 8], ppm=[-100, 100])
async def tenbase_alive(dut, shake, ppm):
    """3000 short frames at one place of the tolerance."""
    point, rng = Points(dut), draw(f"alive {shake} {ppm}")
    station, lost, total, false, row = Station(dut, rng), 0, 0, 0, 0
    await station.open(area=1024)
    for _ in range(60):
        bodies, before = [content(rng, rng.randrange(60, 70), station.own) for _ in range(50)], len(station.told)
        end = station.talk(schedule(rng, bodies, ps() + 5 * US, gap=30 * US, options=loose(rng, ppm, shake * NS)))
        await station.serve(end + 400 * US)
        missing, wrong = lost_ones([told.data for told in station.told[before:]], [model.filled(body) for body in bodies])
        total, lost, false, row = total + 50, lost + len(missing), false + wrong, max(row, longest_row(missing))
        station.said, station.told = station.said[-1:], []
        if row >= 5:
            break
    dut._log.info(f"MEASURED {lost} of {total} short frames lost at {ppm:+d} ppm and {shake} ns, at most {row} in a row")
    with point(f"7 the receiver goes on, {total} short frames at {ppm:+d} ppm and {shake} ns"):
        need(row < 5, f"{row} frames in a row are missing, up to number {total}")
        same(await goes_on(station, rng, "recorded"), 2)
    with point(f"6 nothing false in short frames at {ppm:+d} ppm and {shake} ns"):
        same(false, 0)
    with point(f"{'note:' if shake <= 11 else '5'} short frames at {ppm:+d} ppm and {shake} ns", soft=shake > 11):
        need(not lost, f"{lost} of {total} are lost")
    point.end()


@cocotb.test()
@cocotb.parametrize(manner=["recorded", "steady", "pieces", "aimed", "slow"], ppm=[-100, 100])
async def tenbase_stall(dut, manner, ppm):
    """300 frames, most of them long, at 13 ns, with other times for the transfers of the host. 20 at a time, then two without a fault."""
    point, rng = Points(dut), draw(f"stall {manner} {ppm}")
    station, lost, total, false, stopped, room = Station(dut, rng), 0, 0, 0, None, 0
    await station.open(area=1024)
    for _ in range(15):
        bodies = [content(rng, rng.choice((1514, rng.randrange(600, 1515), rng.randrange(600, 1515), rng.randrange(60, 250))), rng.choice((station.own, EVERYBODY))) for _ in range(20)]
        before, counted = len(station.told), await station.drops()
        plan = schedule(rng, bodies, ps() + 5 * US, gap=lambda k: rng.choice((GAP, 30 * US, 200 * US)), options=loose(rng, ppm, 13 * NS))
        end = station.talk(plan)
        await attend(station, manner, [trace[-1][0] for trace in plan], end + 60 * US)
        for _ in range(2):
            await station.look()
        missing, wrong = lost_ones([told.data for told in station.told[before:]], [model.filled(body) for body in bodies])
        full = await station.drops() - counted & 0xFFFF
        total, lost, room, false = total + 20, lost + len(missing) - full, room + full, false + wrong
        need(full <= len(missing), f"{full} are counted without room, and {len(missing)} are missing")
        station.said, station.told = station.said[-1:], []
        if await goes_on(station, rng, manner) < 2:
            stopped = total
            break
    dut._log.info(f"MEASURED long frames, host {manner}, {ppm:+d} ppm and 13 ns: {lost} of {total} lost, and {room} more without room")
    with point(f"7 the receiver goes on, {total} long frames, host {manner}, {ppm:+d} ppm"):
        need(stopped is None, f"two frames without a fault are not told after {stopped} frames")
    with point(f"6 nothing false in long frames, host {manner}, {ppm:+d} ppm"):
        same(false, 0)
    point.end()


def skewed(trace, skew, between):
    """Both wires are equal for `skew` ps around every edge inside of a signal."""
    out, last = [], 0
    for when, level in trace:
        if level and last:
            out += [(round(when - skew / 2), between), (round(when + skew / 2), level)] if skew else [(when, level)]
        else:
            out.append((when, level))
        last = level
    need(all(a[0] < b[0] for a, b in zip(out, out[1:])), "the bench has two edges at a time")
    return out


STORMS = ("glitches", "slow", "level", "tone", "preamble", "start", "cut", "hole", "hold", "turned", "giant", "double", "bits")


def storm(rng, kind, at, own):
    """A disturbance of this kind. Gives (trace, contents that may be told although it is disturbed)."""
    whole = content(rng, rng.choice((60, rng.randrange(60, 300))), rng.choice((own, EVERYBODY, rng.randbytes(6))))
    good = model.wave(whole, at, rng=rng, shake=8 * NS, ppm=rng.choice((-100, 100)))
    begin, end = good[0][0], good[-1][0]
    if kind in ("glitches", "slow", "tone"):
        out, when, level = [], at, rng.choice((1, -1))
        half = rng.uniform(10, 200) * NS
        for _ in range(rng.randrange(1, {"glitches": 200, "slow": 40, "tone": 1500}[kind])):
            out.append((when, level))
            when += max(1, round({"glitches": rng.uniform(0.01, 30) * NS, "slow": rng.uniform(100, 2000) * NS, "tone": half}[kind]))
            level = -level if kind == "tone" else rng.choice([other for other in (1, -1, 0) if other != level])
        return [*out, (when, 0)], []
    if kind == "level":
        return [(at, rng.choice((1, -1))), (at + round(rng.choice((rng.uniform(0.02, 3), rng.uniform(3, 100), rng.uniform(100, 2000))) * US), 0)], []
    if kind == "preamble":                                 # and no start of frame
        return model.signal([1, 0] * rng.choice((rng.randrange(1, 40), rng.randrange(40, 2000))), at, idle=rng.choice((0, 300 * NS))), []
    if kind == "start":
        return model.signal(model.bits_of(b"\x55" * 7 + b"\xd5") + [rng.randrange(2) for _ in range(rng.randrange(0, 70))], at, idle=rng.choice((0, 300 * NS))), []
    if kind == "bits":
        return model.signal([rng.randrange(2) for _ in range(rng.randrange(1, 800))], at, idle=rng.choice((0, 300 * NS)), rng=rng, shake=8 * NS), []
    if kind == "turned":
        return [(when, -level) for when, level in good], []
    if kind == "giant":
        return model.wave(content(rng, 1514, own) + rng.randbytes(rng.randrange(100, 3000)), at, rng=rng), []
    place = round(rng.uniform(begin + 50 * NS, end - 50 * NS))
    level = next(level for when, level in reversed(good) if when <= place)
    if kind == "cut":                                      # at any ps
        return [step for step in good if step[0] < place] + [(place, 0)], [model.filled(whole)]
    wide = round(rng.choice((rng.uniform(20, 400), rng.uniform(400, 3000))) * NS)
    if kind == "hole":                                     # silence in the middle, then the rest at its time
        after = next((level for when, level in reversed(good) if when <= place + wide), 0)
        rest = [step for step in good if step[0] > place + wide]
        return [step for step in good if step[0] < place] + [(place, 0)] + ([(place + wide, after)] if after else []) + (rest if after or rest and rest[0][1] else []), [model.filled(whole)]
    if kind == "hold":                                     # a level that stays, and the rest is late
        return [step for step in good if step[0] <= place] + [(when + wide, level) for when, level in good if when > place], [model.filled(whole)]
    late = content(rng, 60, own)                           # it comes too early to be asked for
    return good + model.wave(late, end + round(rng.uniform(20, 900) * NS), rng=rng), [model.filled(whole), model.filled(late)]


@cocotb.test()
@cocotb.parametrize(kind=STORMS)
async def tenbase_storm(dut, kind):
    """The sheet of correction 3: the receiver never stops for good. 40 disturbances of a kind, each at another place to the clock, then a
    good frame after 9.6 us and another one 30 us later. Point 7 asks for the first one, the second one tells whether it goes on."""
    point, rng = Points(dut), draw(f"storm {kind}")
    station, sent, allowed, tight = Station(dut, rng), [], [], 0
    await station.open(area=1024)
    manner = {1: "recorded", 2: "pieces", 3: "aimed"}
    for part in range(1, 5):
        at, traces = ps() + 5 * US, []
        for _ in range(10):
            trace, others = storm(rng, kind, round(at), station.own)
            allowed += others
            traces.append(trace)
            for gap in (GAP, 30 * US):
                body = content(rng, rng.randrange(60, 75), station.own)
                sent.append(model.filled(body))
                traces.append(model.wave(body, traces[-1][-1][0] + gap, rng=rng, shake=8 * NS, ppm=rng.choice((-100, 100))))
            at = traces[-1][-1][0] + rng.uniform(40, 60) * US
        end = station.talk(traces)
        await attend(station, manner.get(part, "recorded"), [trace[-1][0] for trace in traces], end + 250 * US)
        await station.look()
    drops = await station.drops()
    got = [told.data for told in station.told]
    rest = [data for data in got if data in sent or data not in allowed]
    missing, false = lost_ones(rest, sent)
    first, second = [k // 2 for k in missing if not k % 2], [k // 2 for k in missing if k % 2]
    dut._log.info(f"MEASURED 40 times '{kind}': {len(first)} good frames 9.6 us later are lost {first[:9]}, {len(second)} of those 30 us after them {second[:9]}, "
                  f"{drops} without room, {len(got) - len(rest)} disturbed ones are told with the right bytes")
    with point(f"7 the receiver goes on after every disturbance '{kind}'"):
        need(len(second) <= drops, f"lost is the second frame after number {second}")
        same(await goes_on(station, rng, "recorded"), 2)
    with point(f"7 the good frame 9.6 us after every disturbance '{kind}'"):
        need(len(missing) <= drops, f"lost is the frame after number {first}")
    with point(f"6 nothing false with the disturbance '{kind}'"):
        same(false, 0)
    point.end()


@cocotb.test()
@cocotb.parametrize(where=["before", "last"])
async def tenbase_lastbit(dut, where):
    """Point 6: a signal that stops in the middle is not told. before: 0.5 to 12 bits before the end of the check sequence, last: inside of
    the last bit, where the sheet of correction 3 says that it is told. The bytes have to be right, if it is told at all."""
    point, rng, told, other, count = Points(dut), draw(f"lastbit {where}"), [], 0, 96
    station, sent, traces, at = Station(dut, rng), [], [], 0
    await station.open(area=1024)
    places = []
    for k in range(count):
        body = content(rng, rng.randrange(60, 90), station.own)
        good = model.wave(body, max(at, ps() + 5 * US), rng=rng, idle=300 * NS)
        end = good[0][0] + (8 + len(body) + 4) * 8 * BIT
        back = rng.uniform(100.5, 1200) * NS if where == "before" else rng.choice((50, 50, 50, rng.uniform(1, 99))) * NS
        stop = round(end - back)
        traces.append([step for step in good if step[0] < stop] + [(stop, 0)])
        sent.append(model.filled(body))
        places.append(round(back / NS, 1))
        clean = content(rng, 60, station.own)
        traces.append(model.wave(clean, stop + GAP, rng=rng))
        sent.append(model.filled(clean))
        at = traces[-1][-1][0] + 60 * US
    await station.serve(station.talk(traces) + 300 * US)
    got = [one.data for one in station.told]
    missing, other = lost_ones(got, sent)
    told = [places[k // 2] for k in range(0, 2 * count, 2) if k not in missing]
    dut._log.info(f"MEASURED {count} frames that stop {where}: {len(told)} are told, the stop was {min(told, default=0)} to {max(told, default=0)} ns before the end of the last bit")
    with point(f"6 {count} frames that stop {'up to 12 bits before the last one is over' if where == 'before' else 'inside of the last bit'} are not told"):
        need(not told, f"{len(told)} are told")
    with point(f"6 no wrong bytes, {where}"):
        same(other, 0)
    with point(f"7 the good frame 9.6 us after each of them, {where}"):
        need(not [k for k in missing if k % 2], f"{len([k for k in missing if k % 2])} are lost")
    point.end()


@cocotb.test()
@cocotb.parametrize(skew=[0, 8, 12, 16.668], ppm=[0, 100])
async def tenbase_skew(dut, skew, ppm):
    """The sheet of correction 3: both wires are equal around each edge, 128 frames, with either level. It names 0, 8 and 12 ns without a
    loss at the nominal rate. Above that, and with the clocks apart, the loss is told only."""
    point, rng, claimed = Points(dut), draw(f"skew {skew} {ppm}"), skew <= 12 and not ppm
    station = Station(dut, rng)
    await station.open(area=1024)
    bodies = [content(rng, rng.randrange(60, 120), station.own) for _ in range(128)]
    traces = schedule(rng, bodies, ps() + 5 * US, gap=40 * US, options=lambda k: {"ppm": ppm * (-1) ** (k // 2)})
    traces = [skewed(trace, round(skew * NS), (LOW, HIGH)[k % 2]) for k, trace in enumerate(traces)]
    await station.serve(station.talk(traces) + 300 * US)
    missing, false = lost_ones([told.data for told in station.told], [model.filled(body) for body in bodies])
    dut._log.info(f"MEASURED {skew} ns of skew, {ppm} ppm: {len(missing)} of 128 frames lost")
    with point(f"{'note:' if claimed else 'beyond'} 128 frames with {skew} ns of skew, {ppm} ppm", soft=not claimed):
        need(not missing, f"{len(missing)} are lost")
    with point(f"6 nothing false with {skew} ns of skew, {ppm} ppm"):
        same(false, 0)
    with point(f"7 it goes on after {skew} ns of skew, {ppm} ppm"):
        same(await goes_on(station, rng, "recorded"), 2)
    point.end()


async def babble(station, kind, over):
    """The wire is never free until over() says so. Random bits without an end, one level, or foreign frames 3 us after each other."""
    rng = random.Random(1)
    station.babbles = True
    while not over():
        at = ps() + 1
        if kind == "level":
            part = [(at, 1), (at + 100 * US, 1)]
        elif kind == "bits":
            part = model.signal([rng.randrange(2) for _ in range(500)], at, idle=0)[:-1]
        else:
            part = model.wave(content(rng, 1514, b"\x02" + bytes(5)), at, rng=rng)
            part.append((part[-1][0] + 3 * US, 0))
        await station.say(part)
    await station.say([(ps() + 50 * NS, 0)])
    station.babbles = False


@cocotb.test()
@cocotb.parametrize(kind=["bits", "level", "frames"], hit=[False, True])
async def tenbase_busy(dut, kind, hit):
    """The sheet of correction 3: a wire that is busy through two link pulses ends the order with 65532. hit: the order has a collision
    before. A second order waits behind it and goes out when the wire is free. Then the link goes down, and comes back with the wire."""
    point, rng, title = Points(dut), draw(f"busy {kind} {hit}"), f"{kind}{', after a collision' if hit else ''}"
    station, free = Station(dut, rng), []
    await station.open(area=600)
    station.ahead = 2
    one, two = content(rng, 300), content(rng, 200)
    first, second = await station.prepare(one, 600), await station.prepare(two, 800)
    begin = ps()
    if hit:
        await station.fire(first)
        start = await begins(station, begin)
        await until(start + rng.uniform(5, 200) * US)
        cocotb.start_soon(babble(station, kind, lambda: free))
        await Timer(20, "us")
        await station.still()
    else:
        cocotb.start_soon(babble(station, kind, lambda: free))
        await Timer(20, "us")
        await station.fire(first)
    asked = ps()
    while (await station.chip.status())["in"] & 1:         # the mailbox takes the second one while the first one waits
        need(ps() < asked + 2 * MS, "the first order is not taken")
    await station.fire(second)
    while not station.replies and ps() < asked + 60 * MS:
        await station.look(orders=False)
        await Timer(20, "us")
    ended, answer = ps(), station.replies[0].word if station.replies else None
    await station.still()
    sent = [part for part in model.bursts([step for step in station.td.trace[1:] if step[0] >= begin])]
    pulses = [part[0][0] for part in sent if len(part) == 2 and part[0][0] > asked]
    with point(f"note: 65532 after two link pulses, {title}"):
        same(answer, BUSY)
        need(len(pulses) in ((2, 3) if hit else (2,)), f"the answer came after {len(pulses)} link pulses, {(ended - asked) / MS:.2f} ms after the order")
        need(ended - pulses[-1] < 1 * MS, f"the answer came {(ended - pulses[-1]) / US:.0f} us after the link pulse")
    with point(f"note: nothing of it on the wire, {title}"):
        same(len([part for part in sent if len(part) > 2]), int(hit))
    # the buffer is free again. What is written there now must not change the second one
    await station.chip.write(DATA, 600, [65535, *[rng.randrange(65536) for _ in range(150)]])
    free.append(1)
    while station.babbles:
        await Timer(1, "us")
    last = max(k for k, (_, level) in enumerate(station.said) if level)
    since = station.said[last + 1][0]                      # from here on the wire is silent
    with point(f"note: the order behind it goes out when the wire is free, {title}"):
        await station.finish(20 * MS)
        await station.still()
        station.well(1)
        same(whole_ones(station, since - 1), [padded(two)])
        gap = next(part for part in model.bursts([step for step in station.td.trace[1:] if step[0] >= since]) if len(part) > 2)[0][0] - since
        need(gap >= GAP - 300 * NS, f"it begins {gap / US:.2f} us after the wire is free")
    with point(f"note: the host orders again, {title}"):
        since = ps()
        station.send(one, 600)
        await station.finish(20 * MS)
        await station.still()
        station.well(1)
        same(whole_ones(station, since), [padded(one)])
    if kind != "frames":                                   # good foreign frames keep the link up
        with point(f"9 the link goes down and comes back, {title}"):
            del free[:]
            cocotb.start_soon(babble(station, kind, lambda: free))
            stop = ps() + 90 * MS
            while (await station.chip.read(DATA, 192))[0]:
                need(ps() < stop, "the link is still up after 90 ms")
                await Timer(500, "us")
            await station.fire(await station.prepare(two, 800))
            await station.finish(60 * MS)
            need(station.replies[-1].word in (0, BUSY), f"an order without a link is answered with {station.replies[-1].word}")
            free.append(1)
            while station.babbles:
                await Timer(1, "us")
            await station.serve(ps() + 30 * US)
            before = len(station.told)
            bodies = [content(rng, 60 + k, station.own) for k in range(3)]
            await station.serve(station.talk(schedule(rng, bodies, ps() + 20 * US)) + 200 * US)
            same((await station.chip.read(DATA, 192))[0], 1)
            heard(station, bodies[1:], before)             # the one that brings the link up is not told
            since = ps()
            station.send(two, 800)
            await station.finish(20 * MS)
            await station.still()
            station.well(1)
            same(whole_ones(station, since), [padded(two)])
    with point(f"7 the receiver goes on, {title}"):
        same(await goes_on(station, rng, "recorded"), 2)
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
@cocotb.parametrize(moment=["waits", "backoff", "sends"])
async def tenbase_changed(dut, moment):
    """The sheet forbids this: the host writes nonsense over the count of a packet before the answer. backoff: between two tries. A try begins when
    the backoff is over, then comes the gap of 9.6 us. Whether a try finds what is written before it is told, not asked. waits: while the packet
    waits for somebody else. sends: at any moment of the frame. Asked is: an answer, no signal longer than a frame, and no false success."""
    point, rng, wrong, seen, times, late = Points(dut), draw(f"changed {moment}"), [], {}, {}, 0
    station = Station(dut, rng)
    await station.open(area=600)
    for turn in range(24):
        body, since, count = content(rng, rng.choice((60, 200, rng.randrange(60, 800)))), ps(), len(station.replies)
        new = rng.choice((0, 1, 13, 1515, 0x8000, 65535, rng.randrange(1515, 65536), rng.randrange(1515, 65536)))
        packet = await station.prepare(body)
        if moment == "waits":
            end = station.talk([model.wave(content(rng, 200, b"\x02" + rng.randbytes(5)), ps() + US, rng=rng)])
            await Timer(3, "us")
        await station.fire(packet)
        if moment == "waits":
            await until(rng.uniform(ps() + US, end + 6 * US))
            await station.chip.write(DATA, packet[0], [new])
        else:
            start = await begins(station, since)
        if moment == "backoff":
            await until(start + rng.uniform(1, 50) * US)
            await station.say(model.signal([1, 0] * 48, ps() + 1, idle=0))
            while station.td.trace[-1][1]:
                await Timer(100, "ns")
            halt = ps()
            await station.chip.write(DATA, packet[0], [new])       # done 3.3 us after the chip stopped
        elif moment == "sends":
            await until(start + rng.uniform(-3, (8 + len(body)) * 0.8) * US)
            await station.chip.write(DATA, packet[0], [new])
        stop = ps() + 70 * MS
        while len(station.replies) == count and ps() < stop:
            await station.look()
            await Timer(10, "us")
        await station.still()
        parts = [part for part in model.bursts([step for step in station.td.trace[1:] if step[0] >= since]) if len(part) > 2]
        word = station.replies[-1].word if len(station.replies) > count else None
        longest = max((part[-1][0] - part[0][0] for part in parts), default=0)
        late += moment == "backoff" and len(parts) > 1 and parts[1][0][0] - halt > 30 * US
        what = "success" if word == packet[0] + 1 + (len(body) + 1) // 2 else word
        seen[what] = seen.get(what, 0) + 1
        if moment == "backoff" and len(parts) > 1:         # with no slot drawn the try had begun before the host wrote
            pause = parts[1][0][0] - halt
            times.setdefault(what, []).append(round(pause / US, 1))
        if longest > LONGEST or word is None or word not in (BAD, packet[0] + 1 + (len(body) + 1) // 2) or len(parts) > 2:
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
    dut._log.info(f"MEASURED the count is changed, {moment}: the answers are {seen}" + (f", us from the stop of the chip to the next try: {times}, {late} tries after a slot of backoff did not find it" if times else ""))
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
