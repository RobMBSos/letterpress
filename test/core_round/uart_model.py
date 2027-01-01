# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The far end of a UART. Times are in ps, a trace is [(ps, level), ...], a bit time is 1e12 / baud. The points are those
of uart_scope.md.

Format(bits, parity, stop)            5 to 9; "none", "even", "odd", "mark" or "space"; 1, 1.5 or 2
Item(kind, value, gap)                what the far end sends: "byte", "parity" (its bit is wrong), "framing" (the stop bit is low),
                                      "break" (value: how many bits long), "glitch" (value: bits). gap: bits of silence after it
Talker(form, baud, items, error)      sends items. step(ps, cts) gives its level, `due` is when it wants to be called next
wave(form, baud, items, error)        the same as a trace, without flow control
read(trace, form, baud, until)        what the chip sent: [Frame(ps, kind, value, bits), ...], or Wrong. Checks points 3 and 9
hear(trace, form, baud, phase)        a receiver that takes 16 samples a bit, as the 550 does: [(kind, value), ...]
told(items)                           what a receiver has to tell
obeys(frames, cts, form, baud)        no frame began while CTS# forbade it
printed(items, form)                  the lines of the sigrok decoder

Sources: [550] TI TL16C550C, SLLS177I. [AN] Maxim application note 2141."""

import sys
from bisect import bisect_right
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import need  # noqa: E402

CLOCK = 1e12 / 60e6                                        # an edge of the chip can only be on its clock
PARITIES = ("none", "even", "odd", "mark", "space")

Format = namedtuple("Format", "bits parity stop")
Item = namedtuple("Item", "kind value gap", defaults=(0,))
Frame = namedtuple("Frame", "ps kind value bits edges", defaults=((),))   # bits: for a break how long it was, else those of the whole frame
                                                           # edges: how far each belongs from the start edge, and how much later it came

FORMS = [Format(b, p, s) for b in range(5, 10) for p in PARITIES for s in (1, 1.5, 2)]


def before(form):
    """n of the sheet: the bits before the stop bit."""
    return 1 + form.bits + (form.parity != "none")


def tolerance(form, eye=5 / 16):
    """[AN]: how far the rate of the far end may be off. 5/16 for a normal line, 3/16 for a bad one."""
    return eye / (before(form) + 0.5)


def parity_bit(form, value):
    odd = bin(value).count("1") & 1
    return {"even": odd, "odd": 1 - odd, "mark": 1, "space": 0}[form.parity]


def levels(form, value):
    """The bits before the stop bit, [550] 7.7.7."""
    need(0 <= value < 1 << form.bits, f"{value} has more than {form.bits} bits")
    return [0] + [value >> k & 1 for k in range(form.bits)] + ([] if form.parity == "none" else [parity_bit(form, value)])


def steps(form, item):
    """The parts of one item, [(level, length in bits), ...]."""
    if item.kind == "break":
        need(item.value > before(form) + 1, "a break is longer than a whole frame")
        parts = [(0, item.value)]
    elif item.kind == "glitch":
        parts = [(0, item.value)]
    else:
        bits = levels(form, item.value)
        if item.kind == "parity":
            need(form.parity != "none", "there is no parity bit to spoil")
            bits[-1] ^= 1
        if item.kind == "framing":
            need(any(bits), "all bits are zero: that is a break")
        parts = [(bit, 1) for bit in bits] + [(int(item.kind != "framing"), 1)]
        if form.stop > 1:
            parts.append((1, form.stop - 1))
    return parts + ([(1, item.gap)] if item.gap else [])


class Talker:
    """A sender. `error` is how much faster it is than it should be: 0.02 is 2 %. It obeys CTS# if it is given: a frame that has
    begun is sent to its end, and `extra` more follow, as [550] 7.2 allows."""

    def __init__(self, form, baud, items, error=0.0, start=0, extra=0):
        self.form, self.bit, self.items = form, 1e12 / baud / (1 + error), list(items)
        self.extra, self.left = extra, extra
        self.level, self.parts, self.at = 1, [], start     # at: when the next part begins
        self.due, self.sent = start, 0

    @property
    def done(self):
        return not self.items and not self.parts

    def step(self, ps, cts=0):
        if self.due is None:                               # it waited, the next frame begins now
            self.at = max(self.at, ps)
        while ps >= self.at - 0.5:
            if not self.parts:
                if not cts:
                    self.left = self.extra
                if not self.items or (cts and not self.left):
                    self.level, self.due, self.at = 1, None, ps      # call it again when CTS# or the list changes
                    return self.level
                self.left -= bool(cts)
                self.parts = steps(self.form, self.items.pop(0))
                self.sent += 1
            self.level, length = self.parts.pop(0)
            self.at += length * self.bit
        self.due = round(self.at)
        return self.level

    def add(self, *items):
        self.items += items
        if self.due is None:
            self.due = self.at


def squeeze(trace):
    out = []
    for ps, level in trace:
        if not out or out[-1][1] != level:
            out.append((round(ps), level))
    return out


def wave(form, baud, items, error=0.0, start=0, rest=2):
    """All items in a row, with `rest` bits of silence before the first."""
    talker = Talker(form, baud, items, error, start + rest * 1e12 / baud)
    trace, ps = [(start, 1)], talker.due
    while ps is not None:
        trace.append((ps, talker.step(ps)))
        ps = talker.due
    return squeeze(trace)


def level(trace, ps):
    return trace[max(0, bisect_right(trace, (ps, 9)) - 1)][1]


def slack(bit):
    """Point 3: an edge may be off by 1 % of its distance and by this."""
    return max(bit / 16, CLOCK) + 1


def read(trace, form, baud, until=None):
    """The strict judge of a sender. A parity bit that is wrong or a stop bit that is low is refused too, but a break is told."""
    bit, n, frames = 1e12 / baud, before(form), []
    need(trace[0][1] == 1, "the wire is not high at the start")
    until = trace[-1][0] + 20 * bit if until is None else until
    falls = [ps for ps, up in trace[1:] if not up]
    slips, end, least = [], None, None
    k = 0
    while k < len(falls):
        start = falls[k]
        if end is not None:
            need(start >= end - 0.01 * least - CLOCK - 1, f"the next frame begins {(end - start) / bit:.2f} bits too early, "
                 f"{form.stop} stop bits were asked")  # fmt: skip
        first = bisect_right(trace, (start, 9))
        if first == len(trace) or trace[first][0] - start > (n + 0.99) * bit:
            need(first < len(trace), "the wire stays low")
            long = trace[first][0] - start
            need(long > (n + 1.9) * bit, f"a break of {long / bit:.2f} bits, that is less than a frame and one bit")
            frames.append(Frame(start, "break", None, long / bit))
            end, least, k = trace[first][0] + bit, bit, k + 1
            continue
        edges = []
        for ps, _ in trace[first:]:
            far = (ps - start) / bit
            if far > n + 0.5:
                break
            place = round(far)
            off = ps - start - place * bit
            need(place and abs(off) <= 0.01 * place * bit + slack(bit), f"an edge {far:.3f} bits after the start edge")
            edges.append((place * bit, off))
        got = [level(trace, start + (j + 0.5) * bit) for j in range(n + 1)]
        need(got[0] == 0, "the start bit is too short")
        need(got[n], f"a frame with a low stop bit, {(start - trace[0][0]) / 1e6:.3f} us after the begin")
        value = sum(b << j for j, b in enumerate(got[1 : 1 + form.bits]))
        need(got[:n] == levels(form, value), f"{value:#x} has the wrong parity bit")
        frames.append(Frame(start, "byte", value, n + form.stop, tuple(edges)))
        slips += edges
        least, end = (n + form.stop) * bit, start + (n + form.stop) * bit
        while k < len(falls) and falls[k] < start + (n + 0.5) * bit:
            k += 1
    if frames and end is not None:
        need(until >= end - 0.01 * least - CLOCK - 1, "the record ends inside the last stop bit")
    if len(slips) >= 100:
        slope = stretch(slips)[0]
        need(abs(slope) <= 0.01, f"a bit is {100 * slope:+.2f} % too long, 1 is allowed")
    speed(frames, baud)
    return frames


def stretch(slips):
    """How much too long a bit is, by the edges inside the frames: how much later an edge comes for each bit that it is away. And how
    well that is known: the error if one edge alone in the middle of the others is off by 1."""
    x, y = (sum(pair[k] for pair in slips) / len(slips) for k in (0, 1))
    wide = max(1, sum((a - x) ** 2 for a, _ in slips))
    return sum((a - x) * (b - y) for a, b in slips) / wide, wide**-0.5


def speed(frames, baud):
    """The real rate, from frames that follow each other without a gap, or None. Checks the 1 % of point 3.

    The wire is high in the stop bit and in silence, so a little silence after each frame looks like a slow rate from start to start.
    Idle may have any length, a bit may not. If the starts come more than 1 % too late, the edges inside the same frames have to show
    that the bits are right, and their rate is given. gaps() tells the silence. Starts that come too early have no such excuse."""
    bit, best = 1e12 / baud, None
    k = 0
    while k < len(frames):
        j, bits = k, 0.0
        while j + 1 < len(frames) and abs(frames[j + 1].ps - frames[j].ps - frames[j].bits * bit) < 0.3 * bit:
            bits += frames[j].bits
            j += 1
        if bits >= 100 and (best is None or bits > best[0]):
            best = (bits, 1e12 * bits / (frames[j].ps - frames[k].ps), [edge for frame in frames[k:j] for edge in frame.edges])
        k = j + 1
    if best is None:
        return None
    _, real, slips = best
    if real < 0.99 * baud and len(slips) >= 20:
        slope, error = stretch(slips)
        if error * slack(bit) <= 0.002:                    # else the edges are too few or too close to each other to say it
            need(abs(slope) <= 0.01, f"a bit is {100 * slope:+.2f} % too long, 1 is allowed")
            return baud / (1 + slope)
    need(abs(real / baud - 1) <= 0.01, f"the rate is {real:.0f} baud, {baud:.0f} were asked")
    return real


def gaps(frames, baud):
    """The silence between two frames after the stop bits, in bits."""
    bit = 1e12 / baud
    return [(b.ps - a.ps) / bit - a.bits for a, b in zip(frames, frames[1:])]


def hear(trace, form, baud, phase=0.0, until=None):
    """The receiver of [AN] figure 2: 16 samples a bit, the start found up to one of them late, each bit taken in its middle.
    It tells errors as [550] 7.7.8, and after a framing error or a break it waits until the wire is high."""
    tick, n, out = 1e12 / baud / 16, before(form), []
    last = trace[-1][0] + 20 * 16 * tick if until is None else until
    at = trace[0][0] + phase * tick
    edges = [ps for ps, _ in trace]
    while at < last:
        if level(trace, at):
            k = bisect_right(edges, at)
            if k == len(edges):
                break
            at += max(1, -(-(edges[k] - at) // tick)) * tick        # the first sample at or after the next edge
            continue
        got = [level(trace, at + (8 + 16 * j) * tick) for j in range(n + 1)]
        if got[0]:
            at += 8 * tick                                 # it was no start bit
            continue
        value = sum(b << j for j, b in enumerate(got[1 : 1 + form.bits]))
        at += (8 + 16 * n) * tick
        if got[n]:
            wrong = form.parity != "none" and got[n - 1] != parity_bit(form, value)
            out.append(("parity" if wrong else "byte", value))
            continue
        out.append(("framing", value) if any(got) else ("break", None))
        while not level(trace, at) and at < last:
            at += tick
    return out


def told(items):
    return [(item.kind, None if item.kind == "break" else item.value) for item in items if item.kind != "glitch"]


def obeys(frames, cts, form, baud):
    """Point 14: CTS# was not high from half a bit before the start of a frame, or from earlier, until that start."""
    bit = 1e12 / baud
    for frame in frames:
        k = bisect_right(cts, (frame.ps, 9)) - 1
        need(k < 0 or not cts[k][1] or cts[k][0] > frame.ps - 0.5 * bit,
             f"a frame begins {(frame.ps - cts[k][0]) / bit:.2f} bits after CTS# went high")  # fmt: skip


def judge(form, baud):
    """The options of the sigrok decoder. It knows no 2 stop bits, and does not look at the second one."""
    parity = {"mark": "one", "space": "zero"}.get(form.parity, form.parity)
    return {"baudrate": round(baud), "data_bits": form.bits, "parity": parity, "stop_bits": float(min(form.stop, 1.5))}


def printed(items, form):
    """rows data, warnings and break of the decoder, each with its lines in order. A break is also a zero with a frame error."""
    data, warnings, breaks = [], [], []
    for item in items:
        if item.kind != "glitch":
            data.append(f"{0 if item.kind == 'break' else item.value:0{(form.bits + 3) // 4}X}")
        if item.kind in ("framing", "break"):
            warnings.append("Frame error")
        if item.kind == "break":
            breaks.append("Break condition")
    return data, warnings, breaks
