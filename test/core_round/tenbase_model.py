# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The far end of 10BASE-T. Times are in ps, a trace is [(ps, level), ...], and the level is the sign of the pair: 1, -1, or 0 with
nobody driving. The points are those of tenbase_scope.md.

frame(to, by, kind, data)             a frame without check sequence, as short as the data
filled(frame)                         what is on the wire after the preamble: filled up to 60 bytes, with its check sequence
wave(frame, ...)                      the signal of a frame, right up to the ends of the tolerance or with one of SPOILS
pulse(ps, width), burst(ps)           a link pulse, a burst of them as clause 28 has it
join(traces)                          one trace out of parts in the order of time
read(trace, until, half)              what the chip sent: [Frame or Pulse, ...], or Wrong. Checks points 1 to 4
accepts(frame, own, filter)           whether a good frame has to be told, point 8
judge_link(activity, told, until)     whether the link state that the chip told is one that the sheet allows, point 9
collisions(trace, heard)              point 13: [(try, bits after the collision began, wait), ...], or Wrong

Sources: IEEE 802.3 clauses 3, 4, 7, 14 and 28 as in the sheet. [IOL] UNH-IOL Embedded MAU Test Suite 5.2."""

import random
import sys
import zlib
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import bits_of, bytes_of, need  # noqa: E402

NS, US, MS = 1000, 1_000_000, 1_000_000_000
HALF, BIT = 50 * NS, 100 * NS
GAP, SLOT = 96 * BIT, 512 * BIT                            # 4.4.2
SHAKE = 13.5 * NS                                          # [IOL] 14.2.2: a receiver takes edges that are moved by this
STEADY = 11 * NS                                           # [IOL] 14.1.10: a sender keeps them inside of this
IDLE = (250 * NS, 450 * NS)
EVERYBODY = b"\xff" * 6
SPOILS = ("check", "short", "long", "bits", "cut", "code")

Frame = namedtuple("Frame", "start end body")              # end: of the last bit. body: without the check sequence
Pulse = namedtuple("Pulse", "start end")


def frame(to, by, kind, data):
    return bytes(to) + bytes(by) + kind.to_bytes(2, "big") + bytes(data)


def filled(body, least=60):
    body = bytes(body) + bytes(max(0, least - len(body)))
    return body + zlib.crc32(body).to_bytes(4, "little")


def signal(bits, start=0, half=HALF, shake=0.0, rng=None, idle=300 * NS):
    """Manchester for any bits, then the start of idle. A level that is None instead of a bit has no edge in its middle."""
    trace, last = [], 0
    for k, bit in enumerate(bits):
        for j, level in enumerate(((-1, 1) if bit else (1, -1)) if bit is not None else (1, 1)):
            if level != last:
                moved = rng.uniform(-shake, shake) if shake and trace else 0.0
                trace.append((round(start + (2 * k + j) * half + moved), level))
                last = level
    end = start + 2 * len(bits) * half
    if idle:
        if last != 1:
            trace.append((round(end), 1))
        trace.append((round(end + idle), 0))
    else:
        trace.append((round(end), 0))
    return trace


def wave(body, start=0, ppm=0, shake=0.0, rng=None, idle=300 * NS, missing=0, spoil=None):
    """missing: bits of the preamble that the far end lost, 5 at most, an even number begins with a one. spoil: one of SPOILS."""
    rng = rng or random.Random(1)
    data = filled(body)
    if spoil == "check":
        k = rng.randrange(8 * len(data))
        data = bytes(b ^ (1 << k % 8 if n == k // 8 else 0) for n, b in enumerate(data))
    if spoil == "short":
        data = filled(body[: rng.randrange(14, 60)], 0)
    if spoil == "long":
        data = filled(bytes(body) + rng.randbytes(1515 - len(body) + rng.randrange(40)))
    bits = bits_of(data)
    if spoil == "bits":
        bits += [rng.randrange(2) for _ in range(rng.randrange(1, 8))]
    if spoil == "code":
        bits[rng.randrange(8, len(bits) - 8)] = None
    if spoil == "cut":
        bits, idle = bits[: rng.randrange(8, len(bits) - 8)], 0
    return signal((bits_of(b"\x55" * 7 + b"\xd5"))[missing:] + bits, start, HALF * (1 - ppm / 1e6), shake, rng, idle)


def pulse(start, width=100 * NS, sign=1):
    return [(round(start), sign), (round(start + width), 0)]


def burst(start, word=0x0021):
    """The fast link pulses of clause 28: 17 pulses 125 us apart, and one in the middle for each bit of the word that is a one."""
    out = []
    for k in range(17):
        out += pulse(start + k * 125 * US)
        if k < 16 and word >> k & 1:
            out += pulse(start + k * 125 * US + 62.5 * US)
    return out


def join(traces, start=0):
    out = [(start, 0)]
    for trace in sorted(traces):
        need(trace[0][0] > out[-1][0], "two signals at the same time")
        out += trace
    return out


# ---- What the chip sends -----------------------------------------------------------------------------

def bursts(trace):
    """The parts between two silences, each with the 0 at its end."""
    out, part = [], []
    for ps, level in trace:
        if part or level:
            part.append((ps, level))
        if part and not level:
            out.append(part)
            part = []
    need(not part, "the sender never stops")
    return out


def halves(part, half=HALF):
    """The levels of all half bits, the time of the first edge and the length of the start of idle. Checks every edge."""
    need(part[0][1] == -1, "the first bit of the preamble is a one, which starts low")
    levels, place = [], [0]
    for (a, level), (b, _) in zip(part, part[1:-1]):
        need(level, "the signal stops for a moment")
        count = round((b - a) / half)
        need(count in (1, 2) and abs(b - a - count * half) <= 2 * STEADY + 1, f"a level of {(b - a) / NS:.1f} ns, {len(levels) / 2:.1f} bits after the start")
        levels += [level] * count
        place.append(len(levels))
    times = [ps for ps, _ in part[:-1]]
    n = len(times)
    need(n > 2, "a signal of two edges")
    mean_x, mean_y = sum(place) / n, sum(times) / n        # the best line through all edges
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(place, times)) / sum((x - mean_x) ** 2 for x in place)
    need(n < 50 or abs(slope / half - 1) < 2e-4, f"the rate is {(half / slope - 1) * 1e6:+.0f} ppm off")
    worst = max(abs(y - mean_y - slope * (x - mean_x)) for x, y in zip(place, times))
    need(worst <= STEADY + 1, f"an edge is {worst / NS:.1f} ns from its place, 11 are allowed")
    need(part[-2][1] == 1, "the start of idle must be positive")
    if len(levels) % 2:                                    # the last bit is a one, its second half goes over into idle
        levels.append(1)
    end = mean_y + slope * (len(levels) - mean_x)
    return levels, times[0], round(end), part[-1][0] - end


def bits_in(levels):
    for k in range(0, len(levels), 2):
        need(levels[k] != levels[k + 1], f"bit {k // 2} has no edge in its middle")
    return [int(level == 1) for level in levels[1::2]]


def read_frame(part, half=HALF):
    levels, start, end, idle = halves(part, half)
    bits = bits_in(levels)
    need(IDLE[0] - NS <= idle <= IDLE[1] + NS, f"the start of idle lasts {idle / NS:.0f} ns, 250 to 450 are right")
    need(bits[:64] == [1, 0] * 31 + [1, 1], "wrong preamble or start of frame")
    need(len(bits) % 8 == 0, f"{len(bits) % 8} bits more than whole bytes")
    data = bytes_of(bits[64:])
    need(64 <= len(data) <= 1518, f"a frame of {len(data)} bytes, 64 to 1518 are right")
    need(zlib.crc32(data[:-4]).to_bytes(4, "little") == data[-4:], "wrong check sequence")
    return Frame(start, end, data[:-4])


def read(trace, until=None, half=HALF):
    """Everything on the pair of the chip, from the begin of the record to `until`."""
    out, last = [], None
    for part in bursts(trace):
        if len(part) == 2:
            (a, level), (b, _) = part
            need(level == 1, "a link pulse is positive")
            need(60 * NS - 1 <= b - a <= 200 * NS + 1, f"a link pulse of {(b - a) / NS:.0f} ns, 60 to 200 are right")
            out.append(Pulse(a, b))
        else:
            out.append(read_frame(part, half))
        if last is not None:
            quiet = out[-1].start - last
            need(quiet >= GAP - 1, f"only {quiet / US:.2f} us after the signal before, 9.6 are needed")
            need(quiet <= 24 * MS + 1, f"{quiet / MS:.1f} ms of silence, 24 are the most")
            need(isinstance(out[-1], Frame) or quiet >= 8 * MS - 1, f"a link pulse after {quiet / MS:.2f} ms, 8 are the least")
        last = out[-1].end
    if until is not None:
        need(until - (trace[0][0] if last is None else last) <= 24 * MS, "no link pulse for more than 24 ms")
    return out


# ---- What the chip has to tell -----------------------------------------------------------------------

def accepts(body, own, everything=False):
    return everything or body[:6] in (bytes(own), EVERYBODY)


def activity(trace):
    """What a receiver gets from a trace: ("pulse", start, end) or ("frame", start, end). It does not look into the frames."""
    return [("pulse" if len(part) == 2 and part[1][0] - part[0][0] <= 210 * NS else "frame", part[0][0], part[-1][0]) for part in bursts(trace)]


def link_range(signs, fast=False):
    """[(ps, may be up, must be up), ...] from what was heard, [IOL] 14.3.1 to 14.3.4. fast: a burst counts as one pulse."""
    out, last, before, sure, maybe = [(None, False, False)], None, None, 0, 0
    may = must = False
    for kind, start, end in signs:
        if last is not None:
            if start > last + 50 * MS and may:
                out.append((last + 50 * MS, may, False))
                must = False
            if start > last + 150 * MS and may:
                out.append((last + 150 * MS, False, False))
                may, sure, maybe = False, 0, 0
        if kind == "frame":
            may = must = True
        else:
            gap = None if before is None else start - before
            if fast and gap is not None and gap < 2 * MS:
                last = end                                 # the rest of a burst
                before = start
                continue
            if gap is None or gap < 2 * MS or gap > 150 * MS:
                sure = maybe = 1
            elif 7 * MS <= gap <= 25 * MS:
                sure, maybe = sure + 1, maybe + 1
            else:
                sure, maybe = 1, maybe + 1
            before = start
            may, must = may or maybe >= 2, must or sure >= 10
        last = end
        out.append((end, may, must))
    if last is not None:
        out += [(last + 50 * MS, may, False), (last + 150 * MS, False, False)]
    return out


def judge_link(signs, told, until, late=2 * MS, fast=False):
    """told: [(ps, up), ...], what the host saw, first entry at the start. late: how long the chip and its host may need."""
    spans = link_range(signs, fast)
    marks = sorted({ps for ps, *_ in spans[1:]} | {ps + late for ps, *_ in spans[1:]} | {ps for ps, _ in told} | {until})
    for ps in marks:
        if ps > until or ps < told[0][0]:
            continue
        up = [level for t, level in told if t <= ps][-1]
        recent = [span for span in spans if span[0] is None or span[0] <= ps]
        window = [recent[-1], *[a for a, b in zip(recent, recent[1:]) if b[0] > ps - late]]
        need(not up or any(may for _, may, _ in window), f"the link is told as up at {ps / MS:.1f} ms, and it can not be")
        need(up or not all(must for *_, must in window), f"the link is told as down at {ps / MS:.1f} ms, and it has to be up")


def collisions(trace, heard, half=HALF):
    """Every signal of the chip that somebody else's signal met. The rest has to be complete frames. A new try has to begin after
    the wire was silent for 9.6 us, and after 2^k - 1 slots at most."""
    parts, others, out, tries = bursts(trace), activity(heard), [], 0
    end = None
    for part in parts:
        if len(part) == 2:
            continue
        start, stop = part[0][0], part[-1][0]
        met = [max(start, a) for _, a, b in others if a < stop and b > start]
        if end is not None:
            clear = max([own] + [b for _, a, b in others if a < start])
            need(start - clear >= GAP - 1, f"a new try {(start - clear) / US:.1f} us after the wire was silent")
            if tries:
                wait = start - end
                need(start - clear <= GAP + (2 ** min(tries, 10) - 1) * SLOT + 20 * US, f"a new try after {wait / US:.0f} us, that is too late for try {tries}")
                out[-1] = out[-1][:2] + (wait,)
        end, last = stop, part[-2][0]                       # own: the end of the last bit, from there point 3 counts the gap. If
        own = last + half * (round((last - start) / half) % 2)       # that is a one, the wire is high from its middle on
        if not met:
            read_frame(part, half)
            tries = 0
            continue
        tries += 1
        need(tries <= 16, "more than 16 tries")
        began, sent = (min(met) - start) / BIT, (stop - min(met)) / BIT
        more = sent + began - max(began, 64)               # the preamble is sent to its end first
        need(more >= 31, f"only {more:.0f} bits after the collision began, 32 are needed")
        need(more <= 80, f"{more:.0f} bits after the collision began")
        out.append((tries, sent, None))
    return out
