# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""DALI, 1200 b/s on one wire. Times are in ps. The level is that of the bus: 1 is idle, 0 is the active state.

read(trace)              what the chip sent, [(ps, level), ...] from a time when the bus was idle: a list of Frames
wave(value, bits)        a right frame: 8 bits is a backward, 16 or 24 bits a forward frame. off, shake: errors
forward(address, opcode), power(address, level)          the 16 bits of a command or of a level
check_backward(f, b), check_forward(before, f)           the times between two frames
ControlGear(...)         a lamp: step(ps, level of the chip) gives 0 when it pulls the bus low, else None. Call it at every
                         change of the chip and when `due` (ps) comes. heard, level, dtr0, errors tell what happened
Outside the chip: the bus supply (16 V, at most 250 mA), a transistor that pulls the bus low and a receiver with a
threshold of about 8 V, often opto-couplers. If they turn the level round, turn it back before it comes here.

IEC 62386-101 is not public as a whole. The numbers come from: [A1] IEC 62386-101:2014/AMD1:2018, the public preview with
tables 20 and 21. [REN] Renesas R01AN5396EJ0101 rev 1.01, tables 17 to 20 (pages 25, 26). [MC] Microchip DS90003200A,
frames and commands (pages 6 to 16). Settling times count from the end of the last bit (our reading, the strict one).
"""

import random
import sys
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import Wrong, need  # noqa: E402

US, MS = 1_000_000, 1_000_000_000
HALF = 1e12 / 2400                                         # half a bit, 416.7 us
MULTI = ((400.0 * US, 433.3334 * US), (800.0 * US, 866.6667 * US))             # half and double, [A1] table 21
SINGLE = ((366.6666 * US, 466.6667 * US), (733.3333 * US, 933.3334 * US))      # one master alone, [REN] table 17
STOP = 2450 * US                                           # stop condition, at least, [A1] table 21
BACKWARD = (5.5 * MS, 10.5 * MS)                           # forward to backward frame, [REN] tables 18 and 20
FORWARD = 13.5 * MS                                        # any frame to a forward frame, at least, [REN] tables 18 and 20
TWICE = 94 * MS                                            # two frames count as sent twice up to here, [A1] table 20
SIZES = (8, 16, 24)                                        # data bits, [MC] pages 7 and 8
BROADCAST = 0xFE                                           # address byte 1111111S, [MC] page 7
OFF, MAX, MIN, STORE_LEVEL, SET_MAX, SET_MIN = 0x00, 0x05, 0x06, 0x21, 0x2A, 0x2B               # [MC] pages 12 to 14
STATUS, PRESENT, LAMP_FAILURE, LAMP_ON, DTR0, LEVEL, QUERY_MAX, QUERY_MIN = 0x90, 0x91, 0x92, 0x93, 0x98, 0xA0, 0xA1, 0xA2
SET_DTR0 = 0xA3                                            # a special command: the whole first byte
YES = 0xFF                                                 # no is no answer at all, [MC] page 9

Frame = namedtuple("Frame", "bits value start end")        # end: the end of the last data bit


def forward(address, opcode):
    """A command. address: 0 to 63 for one lamp, "g0" to "g15" for a group, "all" for every lamp."""
    return (address_byte(address) | 1) << 8 | opcode


def power(address, level):
    """Direct arc power: the level 0 to 254 at once, 255 changes nothing."""
    return address_byte(address) << 8 | level


def address_byte(address):
    if address == "all":
        return BROADCAST
    if isinstance(address, str):
        return 0x80 | int(address[1:]) << 1
    return address << 1


# ---- Speaking ----------------------------------------------------------------------------------

def halves(value, bits, spoil=None):
    """The halves of a frame: a start bit, which is a one, then the highest bit first. A one is low, then high."""
    if spoil == "size":
        bits -= 1
    out = [] if spoil == "start" else [0, 1]
    if spoil == "start":
        out = [1, 0]                                       # a zero as start bit
    for k in range(bits - 1, -1, -1):
        out += [0, 1] if value >> k & 1 else [1, 0]
    if spoil == "code":
        out[7] = out[6]                                    # a bit without an edge in its middle
    return out


def wave(value, bits=8, off=0.0, shake=0, lead=5 * MS, limits=SINGLE, rng=None, spoil=None, beyond=False):
    """One frame after `lead` of idle bus, and the stop condition after it.

    off: so much faster. shake: every edge moves by up to so many ps. Both together must stay inside `limits`:
    MULTI allows about 0.04, SINGLE about 0.12. A receiver has to take SINGLE.
    spoil: "size" (a bit too few), "start", "code", or "collision" (two lamps answer at once, the wire is low too long)."""
    half = HALF / (1 + off)
    if not beyond and not (limits[0][0] <= half - 2 * shake and half + 2 * shake <= limits[0][1]):
        raise ValueError("outside of the standard")
    rng = rng or random.Random(0)
    levels = halves(value, bits, spoil)
    if spoil == "collision":
        levels[4:9] = [0] * 5
    out, last = [(0, 1)], 1
    for k, level in enumerate([*levels, 1]):
        if level != last:
            out.append((round(lead + k * half + rng.uniform(-shake, shake)), level))
            last = level
    return out


# ---- Reading -----------------------------------------------------------------------------------

def tidy(trace):
    """The trace without entries that change nothing."""
    return [entry for k, entry in enumerate(trace) if not k or entry[1] != trace[k - 1][1]]


def read(trace, limits=MULTI, sizes=SIZES):
    """Every frame in a trace. limits: MULTI is for a bus with other masters and is the narrower one. The trace
    is taken to go on with its last level, so its last frame counts as complete."""
    trace = tidy(trace)
    need(trace[0][1] == 1, "the bus must be idle at first")
    (short, long), (shorter, longer) = limits
    frames, levels, start = [], [], None
    for k, (ps, level) in enumerate(trace):
        width = trace[k + 1][0] - ps if k + 1 < len(trace) else None
        if start is None:
            if level == 0:
                start, levels = ps, []
            else:
                continue
        if level == 1 and (width is None or width > longer):                   # the bus is idle: the end of a frame
            need(width is None or width >= STOP, f"idle for {(width or 0) / US:.0f} us at {ps / MS:.3f} ms: longer than a bit and no stop condition")
            frames.append(frame_of(levels, start, ps, sizes))
            start = None
            continue
        need(width is not None, "the bus stays low")
        if short <= width <= long:
            levels.append(level)
        else:
            need(shorter <= width <= longer, f"level {level} for {width / US:.1f} us at {ps / MS:.3f} ms, "
                 f"{short / US:.0f} to {long / US:.0f} or {shorter / US:.0f} to {longer / US:.0f} are allowed")
            levels += [level, level]
    return frames


def frame_of(levels, start, last, sizes):
    if len(levels) % 2:                                    # the high half of a one at the end goes over into the idle bus
        levels = [*levels, 1]
        last += (last - start) / (len(levels) - 1)
    bits = []
    for k in range(0, len(levels), 2):                     # the start bit begins with the first low: it can only be a one
        need(levels[k] != levels[k + 1], f"bit {k // 2} has no edge in its middle")
        bits.append(levels[k + 1])
    need(len(bits) - 1 in sizes, f"a frame of {len(bits) - 1} data bits")
    value = int("".join(map(str, bits[1:])), 2)
    return Frame(len(bits) - 1, value, start, round(last))


def check_backward(before, answer):
    """The time from a forward frame to the answer of a lamp, in ps."""
    t = answer.start - before.end
    need(answer.bits == 8, f"a backward frame has 8 bits, not {answer.bits}")
    need(BACKWARD[0] <= t <= BACKWARD[1], f"a backward frame after {t / MS:.2f} ms, 5.5 to 10.5 are allowed")
    return t


def check_forward(before, frame):
    """The time from any frame to a forward frame, in ps."""
    t = frame.start - before.end
    need(t >= FORWARD, f"a forward frame after {t / MS:.2f} ms, 13.5 are asked")
    return t


# ---- The far end -------------------------------------------------------------------------------

class ControlGear:
    """One lamp with its control gear, as far as OFF, MAX, MIN, levels, DTR0 and the queries above go.

    short: its address. groups: the numbers of its groups. wait: ps from the end of a question to the answer.
    failure: the lamp is broken. silent: so many answers are left out. spoil: so many answers arrive as if two lamps
    had talked at once. heard: all good Frames of the chip. twice: configuration commands that came twice in time."""

    def __init__(self, short=0, groups=(), level=254, wait=7 * MS, off=0.0, shake=0, rng=None, failure=False, silent=0, spoil=0):
        if not BACKWARD[0] <= wait <= BACKWARD[1] - HALF:
            raise ValueError("an answer comes after 5.5 to 10.5 ms")
        self.short, self.groups, self.level, self.wait, self.off, self.shake = short, set(groups), level, wait, off, shake
        self.rng, self.failure, self.silent, self.spoil = rng or random.Random(0), failure, silent, spoil
        self.dtr0, self.most, self.least, self.heard, self.twice, self.errors = 0, 254, 1, [], [], []
        self.last, self.edge, self.trace, self.plan, self.out, self.before, self.first = 1, 0, [(0, 1)], [], None, None, None

    @property
    def due(self):
        times = [self.plan[0][0]] if self.plan else []
        if len(self.trace) > 1 and self.last == 1:
            times.append(self.edge + STOP)
        return min(times, default=None)

    def step(self, ps, level):
        level = 1 if level is None else level
        if level != self.last:
            if (self.out == 0 or self.plan and self.plan[0][1] == 1) and level == 0:
                self.errors.append(f"{ps}: the chip talks into the answer")
            self.trace.append((ps, level))
            self.last, self.edge = level, ps
        if len(self.trace) > 1 and self.last == 1 and ps - self.edge >= STOP:
            trace, self.trace = [(trace_start(self.trace), 1), *self.trace[1:]], [(self.edge, 1)]
            try:
                for frame in read(trace):
                    self.hear(frame)
            except Wrong as wrong:
                self.errors.append(f"{trace[1][0]}: {wrong}")
        while self.plan and self.plan[0][0] <= ps:
            self.out = 0 if self.plan.pop(0)[1] == 0 else None
        return self.out

    def hear(self, frame):
        if self.before:
            try:
                check_forward(self.before, frame)
            except Wrong as wrong:
                self.errors.append(f"{frame.start}: {wrong}")
        before, self.before = self.before, frame
        self.heard.append(frame)
        if frame.bits != 16:
            return                                         # not for control gear
        address, opcode = frame.value >> 8, frame.value & 255
        if address == SET_DTR0:
            self.dtr0 = opcode
            return
        mine = address >> 1 == 0x7F or address >> 1 == self.short or address >> 5 == 0b100 and address >> 1 & 15 in self.groups
        if not mine:
            return
        if not address & 1:
            if opcode != 255:
                self.level = 0 if opcode == 0 else min(max(opcode, self.least), self.most)
            return
        if 0x20 <= opcode <= 0x81:                         # configuration: only if it comes twice, [A1] table 20
            again = before and before.value == frame.value and self.first == before and frame.start - before.end <= TWICE
            self.first = None if again else frame
            if again:
                self.twice.append(frame.value)
                self.configure(opcode)
            return
        answer = self.obey(opcode)
        if answer is None:
            return
        if self.silent:
            self.silent -= 1
            return
        spoil, self.spoil = ("collision" if self.spoil else None), max(0, self.spoil - 1)
        made = wave(answer, 8, self.off, self.shake, 0, rng=self.rng, spoil=spoil)[1:]
        start = round(frame.end + self.wait) - made[0][0]
        self.plan = [(start + ps, level) for ps, level in made]
        self.before = Frame(8, answer, start, round(start + 18 * HALF / (1 + self.off)))

    def configure(self, opcode):
        if opcode == STORE_LEVEL:
            self.dtr0 = self.level
        elif opcode == SET_MAX:
            self.most = min(254, max(self.dtr0, self.least))
        elif opcode == SET_MIN:
            self.least = max(1, min(self.dtr0, self.most))

    def obey(self, opcode):
        if opcode in (OFF, MAX, MIN):
            self.level = {OFF: 0, MAX: self.most, MIN: self.least}[opcode]
            return None
        lit = self.level > 0 and not self.failure
        return {
            STATUS: self.failure << 1 | lit << 2, PRESENT: YES, LAMP_FAILURE: YES if self.failure else None,
            LAMP_ON: YES if lit else None, DTR0: self.dtr0, LEVEL: self.level, QUERY_MAX: self.most, QUERY_MIN: self.least,
        }.get(opcode)  # fmt: skip


def trace_start(trace):
    return min(trace[0][0], trace[1][0] - 1)
