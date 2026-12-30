# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The LPC bus: LCLK, LFRAME# and LAD[3:0]. Times are in ps, a trace is [(ps, level), ...], LAD is one word of 4 bits.

Cycle(kind, address, data, waits, sync, idsel)     kind: a name in KINDS. waits: a string of "5" or "6". sync: 0 ready, 10 error
wave(cycles, period)              a right signal of host and peripheral together: {"lclk", "lframe", "lad": trace}
read(wires, period)               the cycles on the bus, or Wrong. Checks the clock, all set-up and hold times and every field
Peripheral(memory)                the other side of a host: step(ps, lclk, lframe, lad) gives what it drives on LAD. heard, errors
Host(cycles)                      the other side of a peripheral: step(ps, lclk, lad) gives (lframe, what it drives). results, errors
clock(period, count)              LCLK alone. In a real board neither side makes it

LAD of the chip is None while it does not drive. The pull-ups make 1111 when nobody does. Call step at every change and at `due`.
DMA and bus master cycles are not in this model.

Sources: [LPC] Intel LPC Interface Specification 1.1, pages 13 to 30. [SST] data sheet SST49LF080A, S71235, tables 16 and 18, for
the times that [LPC] 10.1 takes from the PCI specification, which is not public."""

import sys
from bisect import bisect_right
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import need  # noqa: E402

NS = 1000
PERIOD, HALF = 30 * NS, 11 * NS                            # LCLK, at least, [SST] table 16
SETUP, HOLD = 7 * NS, 0                                    # [SST] table 18
VALID = (2 * NS, 11 * NS)                                  # an output changes after the rising edge, [SST] table 18
OFF = 28 * NS                                              # and lets go, at most, [SST] table 18
SHORT = 8                                                  # clocks of 0101 before the host may give up, [LPC] 4.2.1.9
SILENT = 3                                                 # clocks without a SYNC, the same
ABORT = 4                                                  # clocks of LFRAME# low, [LPC] 4.2.1.13

# start, type (None: IDSEL follows), nibbles of the address, write, [LPC] pages 15 to 24
KINDS = {
    "io read": (0, 0, 4, 0), "io write": (0, 2, 4, 1), "memory read": (0, 4, 8, 0), "memory write": (0, 6, 8, 1),
    "firmware read": (13, None, 7, 0), "firmware write": (14, None, 7, 1),
}  # fmt: skip
SIZES = {1: 0, 2: 1, 4: 2, 16: 4, 128: 7}                  # MSIZE, [LPC] table 4

Cycle = namedtuple("Cycle", "kind address data waits sync idsel", defaults=("", 0, 0))


def nibbles(data):
    return [n for byte in data for n in (byte & 15, byte >> 4)]


def head(cycle, spoil=None):
    """What the host drives first, START included, then what each side drives until the end of the cycle."""
    start, kind, count, write = KINDS[cycle.kind]
    data = bytes(cycle.data)
    address = [cycle.address >> 4 * k & 15 for k in reversed(range(count))]
    if spoil == "address":
        address.reverse()
    out = [start, *([kind] if kind is not None else [cycle.idsel]), *address]
    if kind is None:
        out.append(SIZES[len(data)])
    else:
        need(len(data) == 1, "a target cycle has one byte")
    pairs = nibbles(data)
    if spoil == "data":
        pairs = [n for byte in data for n in (byte >> 4, byte & 15)]
    sync = [int(w) for w in cycle.waits] + [cycle.sync]
    host = out + (pairs if write else []) + [15]
    return host, sync + ([] if write else pairs) + [15]


def clock(period, count, start=0, high=None):
    high = period / 2 if high is None else high
    return [(start - period + high, 0)] + [(round(start + k * period + part), up) for k in range(count) for part, up in ((0, 1), (high, 0))]


def wave(cycles, period=PERIOD, start=0, high=None, valid=6 * NS, frame=None, low=1, gap=2, spoil=None):
    """valid, frame: the delay of LAD and of LFRAME#. low: clocks of LFRAME#. gap: idle clocks between cycles."""
    frame = valid if frame is None else frame
    slots = [(1, 15)] * 2
    for k, cycle in enumerate(cycles):
        last = spoil if k == len(cycles) // 2 else None
        host, other = head(cycle, last)
        slots += [(0, host[0])] * low + [(1, n) for n in host[1:]]
        slots += [(1, 0 if last == "turn" else 15)] + [(1, n) for n in other] + [(1, 15)] * (1 + gap)
        if last == "cut":
            del slots[-(gap + 4) :]
    lclk = clock(period, len(slots) + 3, start, high)
    lframe, lad = [(lclk[0][0], 1)], [(lclk[0][0], 15)]
    middle = next(k for k in range(len(slots) // 2, len(slots)) if slots[k][1] != slots[k - 1][1])
    for k, (f, n) in enumerate(slots):
        at = start + k * period
        late = {"early": 1 * NS, "late": period - SETUP + 1 * NS}.get(spoil, valid) if k == middle else valid
        if f != lframe[-1][1]:
            lframe.append((round(at + frame), f))
        if n != lad[-1][1]:
            lad.append((round(at + late), n))
    return {"lclk": lclk, "lframe": lframe, "lad": lad}


def level(trace, ps):
    """The level just before ps."""
    return trace[max(0, bisect_right(trace, (ps - 1, 99)) - 1)][1]


def read(wires, period=PERIOD, strict=True):
    """strict: every change comes 2 to 11 ns after a rising edge. Without it only the needs of the receiver count."""
    lclk, lframe, lad = wires["lclk"], wires["lframe"], wires["lad"]
    edges = [ps for ps, up in lclk[1:] if up]
    inner = [item for item in lclk[1:] if item[0] >= edges[0]]
    for (a, up), (b, _) in zip(inner, inner[1:]):
        need(b - a >= HALF - 1, f"LCLK is {'high' if up else 'low'} for {(b - a) / NS:.1f} ns, 11 are needed")
    for a, b in zip(edges, edges[1:]):
        need(b - a >= period - 1, f"a period of LCLK of {(b - a) / NS:.1f} ns, {period / NS:.1f} are needed")
    for name, trace in (("LFRAME#", lframe), ("LAD", lad)):
        for ps, _ in trace[1:]:
            k = bisect_right(edges, ps)
            after, before = (ps - edges[k - 1] if k else None), (edges[k] - ps if k < len(edges) else None)
            need(before is None or before >= SETUP - 1, f"{name} changes {(before or 0) / NS:.1f} ns before LCLK rises, 7 are needed")
            need(not strict or after is None or VALID[0] - 1 <= after <= VALID[1] + 1,
                 f"{name} changes {(after or 0) / NS:.1f} ns after LCLK rose, 2 to 11 are allowed")  # fmt: skip
    return cycles_of([(level(lframe, ps), level(lad, ps)) for ps in edges])


def cycles_of(slots):
    out, k = [], 0
    while k < len(slots):
        if slots[k][0]:
            k += 1
            continue
        while k < len(slots) and not slots[k][0]:
            start, k = slots[k][1], k + 1
        if start == 15:
            continue                                       # the end of an abort
        need(start in (0, 13, 14), f"START {start:04b} is reserved or for a bus master")
        end = next((n for n in range(k, len(slots)) if not slots[n][0]), len(slots))
        rest = [n for _, n in slots[k:end]]
        cycle, used = one(start, rest, end < len(slots))
        out.append(cycle)
        k += used
    return out


def one(start, rest, stopped):
    place = 0

    def take(count, what):
        nonlocal place
        need(len(rest) >= place + count, f"the cycle ends inside {what}")
        place += count
        return rest[place - count : place]

    kind, idsel = take(1, "the type")[0], 0
    if start == 0:
        name = next((n for n, v in KINDS.items() if v[1] is not None and v[1] == kind & 14), None)
        need(name and not kind & 1, f"cycle type {kind:04b}")
    else:
        name, idsel = ("firmware read", "firmware write")[start - 13], kind
    _, _, count, write = KINDS[name]
    address = 0
    for n in take(count, "the address"):
        address = address << 4 | n
    size = 1
    if start:
        code = take(1, "the size")[0]
        size = next((s for s, c in SIZES.items() if c == code), None)
        need(size and (not write or size <= 4), f"size {code:04b}")
        need(address % size == 0, f"address {address:x} for {size} bytes")

    def data():
        part = take(2 * size, "the data")
        return bytes(low | high << 4 for low, high in zip(part[::2], part[1::2]))

    body = data() if write else None
    need(take(2, "the turn-around") == [15, 15], "LAD is not 1111 in the turn-around of the host")
    waits = ""
    while True:
        sync = take(1, "SYNC")[0]
        if sync not in (5, 6):
            break
        need(not waits or waits[-1] == str(sync), "0101 and 0110 in one SYNC")
        waits += str(sync)
    need(sync in (0, 10), f"SYNC {sync:04b} is reserved")
    need(waits[:1] != "5" or len(waits) <= SHORT, f"{len(waits)} clocks of 0101")
    if not write:
        body = data()
    need(take(2, "the last turn-around") == [15, 15], "LAD is not 1111 in the turn-around of the peripheral")
    return Cycle(name, address, body, waits, sync, idsel), place


class Side:
    """What both devices have: the edges of LCLK, the delay of their outputs and who may drive LAD."""

    def __init__(self, valid, off):
        need(VALID[0] <= valid <= VALID[1] and VALID[0] <= off <= OFF, "times of the model itself")
        self.valid, self.off, self.errors = valid, off, []
        self.lclk, self.rose, self.plan, self.out, self.lad, self.edges = None, None, [], None, None, 0
        self.held = None                                   # what the chip drives on LAD
        self.closed = None                                 # from this time on the chip must be off LAD
        self.now = self.changed = -(10**15)

    @property
    def due(self):
        times = [self.plan[0][0]] if self.plan else []
        if self.closed is not None and self.closed > self.now:
            times.append(self.closed)
        return min(times) if times else None

    def error(self, ps, text):
        self.errors.append(f"{ps}: {text}")

    def moves(self, ps, name, off=False):
        """The chip changed an output."""
        if self.rose is None:
            return
        after = ps - self.rose
        limit = OFF if off else VALID[1]
        if not VALID[0] - 1 <= after <= limit + 1:
            self.error(ps, f"{name} {'let go' if off else 'changes'} {after / NS:.1f} ns after LCLK rose, 2 to {limit // NS} are allowed")

    def look(self, ps, lad):
        if lad != self.held:
            self.moves(ps, "LAD", lad is None)
        fresh = lad != self.held or self.closed is not None and self.now < self.closed <= ps
        self.held, self.now = lad, ps
        if fresh and lad is not None and self.closed is not None and self.closed <= ps:
            self.error(ps, "the chip drives LAD in the time of the other side")
        if fresh and lad is not None and self.out is not None and lad != self.out:
            self.error(ps, f"both drive LAD, {lad:04b} and {self.out:04b}")

    def bus(self):
        return self.held if self.held is not None else self.out if self.out is not None else 15

    def drive(self, ps, value):
        self.plan.append((ps + (self.off if value is None else self.valid), value))

    def run(self, ps):
        while self.plan and self.plan[0][0] <= ps:
            self.out = self.plan.pop(0)[1]


class Peripheral(Side):
    """Answers memory, I/O and firmware cycles in `memory`, a dict of (space, address). answers: one for each cycle,
    (waits, sync), or None for silence. Without one it is ready at once. space: "io", "memory" or "firmware"."""

    def __init__(self, memory=None, answers=(), valid=11 * NS, off=OFF, idsel=0):
        super().__init__(valid, off)
        self.memory = memory if memory is not None else {}
        self.answers, self.idsel = list(answers), idsel
        self.lframe, self.heard, self.aborts, self.low = 1, [], 0, 0
        self.state, self.got, self.send, self.stopped = "idle", [], [], False

    def step(self, ps, lclk, lframe, lad):
        before = (self.lframe, self.bus())                 # what stood on the wires until now is what this edge takes
        self.run(ps)
        rising = self.lclk == 0 and lclk == 1
        if rising:
            if self.rose is not None and ps - self.changed < SETUP - 1:
                self.error(ps, f"an input changes {(ps - self.changed) / NS:.1f} ns before LCLK rises, 7 are needed")
            self.rose = ps
        if lframe != self.lframe or lad is not None and lad != self.bus():
            self.changed = ps                              # letting go is no change, the pull-ups or the other side follow
        if lframe != self.lframe:
            self.moves(ps, "LFRAME#")
        self.lframe = lframe
        self.look(ps, lad)
        if rising:
            self.edge(ps, *before)
        self.lclk = lclk
        self.run(ps)
        return self.out

    def edge(self, ps, lframe, lad):
        if not lframe:
            if self.state not in ("idle", "start"):
                self.abort(ps)
            self.low += 1
            if self.low == ABORT and self.stopped and lad != 15:
                self.error(ps, "LAD is not 1111 in the 4th clock of an abort")
            self.state, self.start = "start", lad
            return
        if self.state == "start":
            if self.stopped and self.low < ABORT:
                self.error(ps, f"LFRAME# is low for {self.low} clocks in an abort, 4 are needed")
            self.low, self.stopped = 0, False
            self.got = []
            self.state = "head" if self.start in (0, 13, 14) else "idle"
            if self.start not in (0, 13, 14, 15):
                self.error(ps, f"START {self.start:04b}")
        if self.state == "head":
            self.head(ps, lad)
        elif self.state == "turn":
            self.turn(ps, lad)
        elif self.state == "send":
            self.next(ps)

    def abort(self, ps):
        self.stopped = True
        self.aborts += 1
        self.send = []
        if self.out is not None or self.plan:
            self.plan = []
            self.drive(ps, None)
        self.closed = None

    def head(self, ps, lad):
        self.got.append(lad)
        if self.start == 0:
            kind = self.got[0]
            name = next((n for n, v in KINDS.items() if v[1] is not None and v[1] == kind & 14), None)
            if name is None or kind & 1:
                self.error(ps, f"cycle type {kind:04b}")
                self.state = "idle"
                return
            size, skip = 1, 1
        else:
            name, skip, size = ("firmware read", "firmware write")[self.start - 13], 1, 1
        count, write = KINDS[name][2:]
        full = skip + count
        if self.start:
            full += 1
            if len(self.got) >= full:
                size = next((s for s, c in SIZES.items() if c == self.got[full - 1]), None)
                if size is None or write and size > 4:
                    self.error(ps, f"size {self.got[full - 1]:04b}")
                    self.state = "idle"
                    return
        if len(self.got) < full + (2 * size if write else 0):
            return
        address = int("".join(f"{n:x}" for n in self.got[skip : skip + count]), 16)
        part = self.got[full:]
        self.cycle = Cycle(name, address, bytes(a | b << 4 for a, b in zip(part[::2], part[1::2])), "", 0, self.got[0] if self.start else 0)
        self.size, self.state, self.turns = size, "turn", 0

    def turn(self, ps, lad):
        self.turns += 1
        if lad != 15:
            self.error(ps, "LAD is not 1111 in the turn-around of the host")
        if self.turns == 1:
            if self.held is None:
                self.error(ps, "nobody drives 1111 in the first clock of the turn-around")
            self.closed = ps + OFF + 1
            return
        cycle, write = self.cycle, KINDS[self.cycle.kind][3]
        answer = self.answers.pop(0) if self.answers else ("", 0)
        if answer is None or KINDS[cycle.kind][1] is None and cycle.idsel != self.idsel:
            self.heard.append(cycle._replace(sync=None))
            self.state, self.closed = "silent", None       # the host has to stop this
            return
        waits, sync = answer
        space = cycle.kind.split()[0]
        if write:
            if sync in (0, 10):
                for k, byte in enumerate(cycle.data):
                    self.memory[space, cycle.address + k] = byte
            data = cycle.data
        else:
            data = bytes(self.memory.get((space, cycle.address + k), 0xFF) for k in range(self.size))
        self.heard.append(cycle._replace(data=data, waits=waits, sync=sync))
        self.send = [int(w) for w in waits] + [sync] + ([] if write else nibbles(data)) + [15, None]
        self.state = "send"
        self.next(ps)

    def next(self, ps):
        if not self.send:
            return
        value = self.send.pop(0)
        self.drive(ps, value)
        if value is None:
            self.state, self.closed = "idle", None


class Host(Side):
    """Runs the cycles in a row, `gap` idle clocks between them. results: a Cycle with what the chip answered, or the text
    "silent" (no SYNC in 3 clocks, then an abort) or "slow" (more than 8 short waits). low: clocks of LFRAME#."""

    def __init__(self, cycles, valid=11 * NS, off=OFF, gap=1, low=1, spoil=None):
        super().__init__(valid, off)
        self.cycles, self.gap, self.low, self.spoil = list(cycles), gap, low, spoil
        self.results, self.lframe, self.frames = [], 1, []
        self.wait, self.state, self.todo, self.count = 2, "idle", [], 0

    @property
    def due(self):
        times = [t for t in (super().due, self.frames[0][0] if self.frames else None) if t is not None]
        return min(times) if times else None

    @property
    def finished(self):
        return not self.cycles and self.state == "idle" and self.wait <= 0

    def run(self, ps):
        super().run(ps)
        while self.frames and self.frames[0][0] <= ps:
            self.lframe = self.frames.pop(0)[1]

    def step(self, ps, lclk, lad):
        before = self.bus()
        self.run(ps)
        rising = self.lclk == 0 and lclk == 1
        if rising:
            if ps - self.changed < SETUP - 1:
                self.error(ps, f"LAD changes {(ps - self.changed) / NS:.1f} ns before LCLK rises, 7 are needed")
            self.rose = ps
        if lad is not None and lad != self.bus():          # letting go is no change, the pull-ups or the other side follow
            self.changed = ps
        self.look(ps, lad)
        if rising:
            self.edge(ps, before)
        self.lclk = lclk
        self.run(ps)
        return self.lframe, self.out

    def edge(self, ps, lad):
        if self.state == "idle":
            self.wait -= 1
            if self.held is not None:
                self.error(ps, "the chip drives LAD while the bus is idle")
            if self.wait <= 0 and self.cycles:
                self.cycle = self.cycles.pop(0)
                host, _ = head(self.cycle, self.spoil)
                self.todo = [(0, host[0])] * self.low + [(1, n) for n in host[1:]]
                self.state, self.got, self.waits, self.quiet = "talk", [], "", 0
                self.closed = ps
            else:
                return
        if self.state == "abort":
            self.aborting(ps)
            return
        if self.state == "talk":
            if self.todo:
                frame, value = self.todo.pop(0)
                if frame != (self.frames[-1][1] if self.frames else self.lframe):
                    self.frames.append((ps + self.valid, frame))
                self.drive(ps, value)
                return
            self.drive(ps, None)                           # second clock of the turn-around: nobody drives
            self.state = "turn"
            return
        if self.state == "turn":
            self.state, self.closed = "sync", None           # the chip may drive after this edge
            return
        write = KINDS[self.cycle.kind][3]
        if self.state == "sync":
            if self.held is None or lad not in (0, 5, 6, 10):
                if self.held is not None:
                    self.error(ps, f"SYNC {lad:04b} is reserved")
                self.quiet += 1
                if self.quiet == SILENT:
                    self.stop(ps, "silent")
                return
            if lad in (5, 6):
                if self.waits and self.waits[-1] != str(lad):
                    self.error(ps, "0101 and 0110 in one SYNC")
                self.waits += str(lad)
                if lad == 5 and len(self.waits) > SHORT:
                    self.stop(ps, "slow")
                return
            self.sync, self.state = lad, "last" if write else "data"
            self.left = 2 * len(self.cycle.data)
            return
        if self.held is None and not (self.state == "last" and self.got and self.got[-1] == "end"):
            self.error(ps, f"the chip does not drive LAD in {'the data' if self.state == 'data' else 'its turn-around'}")
        if self.state == "data":
            self.got.append(lad)
            self.left -= 1
            if not self.left:
                self.state = "last"
            return
        if self.got and self.got[-1] == "end":
            if self.held is not None:
                self.error(ps, "the chip still drives LAD in the second clock of its turn-around")
            self.got.pop()
            data = bytes(a | b << 4 for a, b in zip(self.got[::2], self.got[1::2])) if not write else bytes(self.cycle.data)
            self.results.append(self.cycle._replace(data=data, waits=self.waits, sync=self.sync))
            self.state, self.wait = "idle", self.gap
            return
        if lad != 15:
            self.error(ps, "the chip does not end with 1111")
        self.got.append("end")
        self.closed = ps + OFF + 1

    def stop(self, ps, why):
        """Abort: LFRAME# low for 4 clocks, 1111 in the 4th. The chip lets go on the clock after it sees LFRAME#."""
        self.results.append(why)
        self.frames += [(ps + self.valid, 0)]
        self.state, self.count = "abort", 0

    def aborting(self, ps):
        self.count += 1
        if self.count == 1:
            self.closed = ps + OFF + 1
        if self.count == 3:
            self.drive(ps, 15)
        if self.count == 4:
            self.frames += [(ps + self.valid, 1)]
        if self.count == 5:
            self.drive(ps, None)
            self.state, self.wait = "idle", self.gap
