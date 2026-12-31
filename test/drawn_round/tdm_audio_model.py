# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""TDM audio on three wires: BCK, LRCK (the frame) and DATA. Times are in ps, a trace is [(ps, level), ...].

Format(slots, width, bits, delay)     slots in a frame, BCK in a slot, bits that count, 1: delayed, 0: left-justified
wave(form, frames, period)            all three wires, right ones: {"bck": trace, "lrck": trace, "data": trace}
clock(form, count, period)            only BCK and LRCK, for a chip that is slave
read(wires, form)                     what a receiver gets: whole frames, or Wrong. Checks all times
Talker(form, frames)                  a sender that is slave: step(ps, bck, lrck) gives its data, `due` when it wants to be called
printed(frames, form)                 the lines that the sigrok decoder should print, with bps=width

Sources: [PCM] TI PCM3168A, SBAS452A, 8.10 and figure 52. [ADI] ADAU7118 rev. A, tables 2 and 12. There is no standard."""

import sys
from bisect import bisect_right
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import need  # noqa: E402

NS = 1000
SETUP = HOLD = 10 * NS                                     # LRCK and data around the rising edge, [PCM] 8.10, [ADI] table 2
HALF = 18 * NS                                             # BCK high and low, at least, [ADI] table 2
FAST, SLOW = 1e12 / 24.576e6, 1e12 / 0.256e6               # the period of BCK, [ADI] table 1
RATE = (4_000, 192_000)                                    # frames in a second, [ADI] table 1
LATE = 30 * NS                                             # a sender changes its data up to here after the falling edge, [PCM] 8.10

Format = namedtuple("Format", "slots width bits delay")


def stream(form, frames):
    """The bits of all frames in a row. Those of a slot that do not count are 0."""
    return [sample >> k & 1 if k >= 0 else 0
            for frame in frames for sample in frame for k in range(form.bits - 1, form.bits - 1 - form.width, -1)]  # fmt: skip


def squeeze(trace):
    out = []
    for ps, level in trace:
        if not out or out[-1][1] != level:
            out.append((round(ps), level))
    return out


def clock(form, count, period, start=0, high=1, duty=0.5, lag=0, rest=4, spoil=None):
    """BCK and LRCK for `count` frames and one more edge of LRCK. Slot 0 begins at a falling edge. high: how many BCK
    LRCK is high. lag: how much later than the falling edge it changes. rest: BCK before the first frame."""
    size = form.slots * form.width
    bck, lrck = [(start - round(period * duty), 1)], [(start - round(period * duty), 0)]
    total = rest + count * size + 3
    for k in range(total):
        fall = start + k * period
        bck += [(fall, 0), (fall + period * (1 - duty), 1)]
        at = k - rest
        if at >= 0:
            if spoil == "frame" and at >= size * (count // 2):
                at += 1                                    # a frame that is one BCK too short
            lrck.append((fall + lag, int(at % size < high)))
    return {"bck": squeeze(bck), "lrck": squeeze(lrck)}


def wave(form, frames, period, start=0, high=1, duty=0.5, lag=0, rest=4, spoil=None):
    wires = clock(form, len(frames), period, start, high, duty, 0 if spoil == "hold" else lag, rest, spoil)
    bits, data = stream(form, frames), [(wires["bck"][0][0], 0)]
    late = {"setup": period * (1 - duty) - SETUP + 2 * NS, "hold": period * (1 - duty) + 5 * NS}.get(spoil, lag)
    shift = form.delay + (1 if spoil == "shift" else 0)
    for k, bit in enumerate(bits):
        if spoil == "low bit first":
            slot = k // form.width * form.width
            bit = bits[slot + form.bits - 1 - k % form.width] if k % form.width < form.bits else 0
        data.append((start + (rest + shift + k) * period + late, bit))
    data.append((start + (rest + shift + len(bits)) * period + late, 0))
    return wires | {"data": squeeze(data)}


def level(trace, ps):
    return trace[max(0, bisect_right(trace, (ps, 9)) - 1)][1]


def quiet(trace, edges, name):
    """No change from SETUP before to HOLD after a rising edge."""
    for ps, _ in trace[1:]:
        k = bisect_right(edges, ps)
        need(k == len(edges) or edges[k] - ps >= SETUP - 1,
             f"{name} changes {(edges[min(k, len(edges) - 1)] - ps) / NS:.1f} ns before BCK rises, 10 are needed")  # fmt: skip
        need(k == 0 or ps - edges[k - 1] >= HOLD - 1, f"{name} changes {(ps - edges[k - 1]) / NS:.1f} ns after BCK rose, 10 are needed")


def read(wires, form):
    """The complete frames, a list of samples for each. The bits of a slot after the sample are not looked at."""
    bck, lrck, data = wires["bck"], wires["lrck"], wires["data"]
    edges = [ps for ps, up in bck[1:] if up]
    need(len(edges) > 2, "BCK does not run")
    inner = bck[1:]
    for (a, up), (b, _) in zip(inner, inner[1:]):
        need(b - a >= HALF - 1, f"BCK is {'high' if up else 'low'} for {(b - a) / NS:.1f} ns, 18 are needed")
    for a, b in zip(edges, edges[1:]):
        need(FAST - 2 <= b - a <= SLOW + 2, f"a period of BCK of {(b - a) / NS:.1f} ns, {FAST / NS:.1f} to {SLOW / NS:.1f} are allowed")
    quiet(lrck, edges, "LRCK")
    quiet(data, edges, "DATA")
    frame = [level(lrck, ps) for ps in edges]
    bits = [level(data, ps) for ps in edges]
    starts = [k for k in range(1, len(frame)) if frame[k] and not frame[k - 1]]
    need(starts, "LRCK never rises")
    size, frames = form.slots * form.width, []
    for a, b in zip(starts, starts[1:]):
        need(b - a == size, f"a frame of {b - a} BCK, not {size}")
        rate = 1e12 / (edges[b] - edges[a])
        need(RATE[0] * 0.999999 <= rate <= RATE[1] * 1.000001, f"{rate:.0f} frames in a second, 4000 to 192000 are allowed")
    for a in starts:
        part = bits[a + form.delay : a + form.delay + size]
        if len(part) < size:
            break
        words = [int("".join(map(str, part[k : k + form.width])), 2) for k in range(0, size, form.width)]
        extra = form.width - form.bits
        frames.append([word >> extra for word in words])
    return frames


class Talker:
    """A sender that follows BCK and LRCK of the chip, as the ADC of a codec does. `sent` counts the frames begun."""

    def __init__(self, form, frames, lag=LATE):
        need(0 <= lag <= LATE, "the lag of a sender")
        self.form, self.frames, self.lag = form, frames, lag
        self.bck = self.lrck = None
        self.was = 1                                       # LRCK at the last rising edge
        self.left, self.plan, self.out, self.sent, self.begin, self.fresh = [], [], 0, 0, False, False

    @property
    def due(self):
        return self.plan[0][0] if self.plan else None

    def step(self, ps, bck, lrck):
        if self.form.delay == 0 and self.lrck == 0 and lrck:
            # Left-justified: the high bit has to come with LRCK itself, before BCK rises.
            self.start(ps)
            self.fresh = True
        if self.bck and not bck:
            if self.begin:
                self.begin = False
                self.start(ps)
            elif self.left and not self.fresh:
                self.plan.append((ps + self.lag, self.left.pop(0)))
        if self.bck == 0 and bck:
            if self.form.delay and lrck and not self.was:
                self.begin = True                          # seen at this edge, the data begin at the next falling one
            self.was, self.fresh = lrck, False
        self.bck, self.lrck = bck, lrck
        while self.plan and self.plan[0][0] <= ps:
            self.out = self.plan.pop(0)[1]
        return self.out

    def start(self, ps):
        frame = self.frames[self.sent] if self.sent < len(self.frames) else [0] * self.form.slots
        self.sent += 1
        self.left = stream(self.form, [frame])
        self.plan = [item for item in self.plan if item[0] <= ps] + [(ps + self.lag, self.left.pop(0))]


def printed(frames, form):
    """With zeros in the bits that do not count."""
    digits = 2 if form.width <= 8 else 4 if form.width <= 16 else 8
    extra = form.width - form.bits
    return [f"Channel {k + 1}: {sample << extra:0{digits}x}" for frame in frames for k, sample in enumerate(frame)]
