# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Modbus RTU on a UART. Times are in ps. The level is that of a logic UART: 1 is idle, 0 a start bit.

read(trace, baud, parity)       what the chip sent, [(ps, level), ...] from an idle line: a list of Frames (data has no CRC)
wave(data, baud, parity)        a right frame with its CRC. off, shake, pause: errors of the far end. spoil: a wrong one
question(unit, first, count)    a request to read holding registers. answer(request, registers) the only right response
check_pause(before, after)      the silence of 3.5 characters between two frames
Client(requests)                the far end: step(ps, level of the chip) gives 0 or 1. Call it at every change of the chip
                                and when `due` (ps) comes. results: the response to each request, or None for silence
parity is "even" (the default of the standard), "odd" or "none", which has two stop bits. 19200 baud is the default.
Outside the chip: an RS-485 transceiver. Who turns its driver on is not judged here.

[S] MODBUS over Serial Line, Specification and Implementation Guide V1.02, 2006, public.
[A] MODBUS Application Protocol Specification V1.1b3, 2012, public. Both from modbus.org.
"""

import random
import sys
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import Wrong, need  # noqa: E402

US = 1_000_000
CHARACTER = 11                                             # bits, with parity or a second stop bit, [S] 2.5.1
RATE_TX, RATE_RX = 0.01, 0.02                              # [S] 3.2
FAST = 19200                                               # above it the two silences are fixed, [S] 2.5.1.1
LONGEST = 256                                              # bytes in a frame, [S] 2.5.1
READ_HOLDING = 3                                           # [A] 6.3
ILLEGAL_FUNCTION, ILLEGAL_ADDRESS, ILLEGAL_VALUE, FAILURE = 1, 2, 3, 4         # [A] 7
MOST = 125                                                 # registers in one request, [A] 6.3
ROUND = 1_000                                              # 1 ns, for times that were rounded on the way

Frame = namedtuple("Frame", "data start end")              # end: the end of the last stop bit


def crc16(data):
    """[S] 6.2.2: start with ones, the low bit first, polynomial A001. The low byte is sent first."""
    r = 0xFFFF
    for byte in data:
        r ^= byte
        for _ in range(8):
            r = r >> 1 ^ (0xA001 if r & 1 else 0)
    return r


def silences(baud):
    """The two silences in ps: t1.5 and t3.5, [S] 2.5.1.1."""
    if baud > FAST:
        return 750 * US, 1750 * US
    return 1.5 * CHARACTER * 1e12 / baud, 3.5 * CHARACTER * 1e12 / baud


# ---- What is said ------------------------------------------------------------------------------

def question(unit, first, count, function=READ_HOLDING):
    return bytes([unit, function]) + first.to_bytes(2, "big") + count.to_bytes(2, "big")


def answer(request, registers, unit=None, broken=False):
    """The response that [A] 6.3 (figure 13) asks for, or None for silence. registers: {address: value}.

    unit: the address of the responder, by default the one that was asked. Function codes other than 3 are refused.
    broken: the device cannot read its registers (exception 4)."""
    asked, function = request[0], request[1]
    if asked == 0 or unit is not None and asked != unit:   # 0 is a broadcast, nobody answers it, [S] 2.1
        return None
    refuse = lambda code: bytes([asked, function | 0x80, code])
    if function != READ_HOLDING:
        return refuse(ILLEGAL_FUNCTION)
    if len(request) != 6:
        return refuse(ILLEGAL_VALUE)                       # [A] 7: the implied length is incorrect
    first, count = int.from_bytes(request[2:4], "big"), int.from_bytes(request[4:6], "big")
    if not 1 <= count <= MOST:
        return refuse(ILLEGAL_VALUE)
    if any(a not in registers for a in range(first, first + count)):
        return refuse(ILLEGAL_ADDRESS)
    if broken:
        return refuse(FAILURE)
    return bytes([asked, function, 2 * count]) + b"".join(registers[a].to_bytes(2, "big") for a in range(first, first + count))


# ---- Speaking ----------------------------------------------------------------------------------

def character(byte, parity="even", spoil=None):
    """[S] 2.5.1: start bit, eight bits with the lowest first, parity or a second stop bit, stop bit."""
    ones = bin(byte).count("1") % 2
    check = {"even": ones, "odd": 1 - ones, "none": 1}[parity]
    if spoil == "parity":
        check ^= 1
    return [0, *(byte >> k & 1 for k in range(8)), check, 0 if spoil == "stop" else 1]


def wave(data, baud=FAST, parity="even", off=0.0, shake=0, pause=0.0, lead=None, rng=None, spoil=None, beyond=False):
    """One frame after `lead` ps of silence, by default 4 characters. The CRC is added.

    off: so much faster, a receiver must take 0.02. shake: every edge moves by up to so many ps, and the frame stays
    inside of 2 %. pause: characters of silence between two characters, up to 1.5.
    spoil: "crc", (n, "parity"), (n, "stop") for character n, (n, "pause") for a silence of 2.5 characters before it."""
    bit = 1e12 / baud / (1 + off)
    fixed = silences(baud)[0] / (CHARACTER * 1e12 / baud)
    if not beyond and not (abs(off) <= RATE_RX and 0 <= shake <= most_shake(baud, off) + 1 and 0 <= pause <= fixed):
        raise ValueError("outside of the standard")
    rng = rng or random.Random(0)
    crc = crc16(data) ^ (0x0100 if spoil == "crc" else 0)
    t, out = (4 * CHARACTER * 1e12 / baud if lead is None else lead), [(0, 1)]
    for n, byte in enumerate(data + crc.to_bytes(2, "little")):
        hurt = spoil[1] if isinstance(spoil, tuple) and spoil[0] == n else None
        if hurt == "pause":
            t += (silences(baud)[0] + silences(baud)[1]) / 2
        for k, level in enumerate(character(byte, parity, hurt)):
            if out[-1][1] != level:
                out.append((round(t + k * bit + (rng.uniform(-shake, shake) if k else 0)), level))
        t += CHARACTER * bit
        if hurt == "stop":
            out.append((round(t), 1))
            t += bit
        t += pause * CHARACTER * 1e12 / baud
    return out


def most_shake(baud, off=0.0):
    """How far an edge may move so that the first bit of a character stays inside of 2 %, in ps."""
    bit = 1 / (1 + off)
    return max(0.0, min(1 / (1 - RATE_RX) - bit, bit - 1 / (1 + RATE_RX)) * 1e12 / baud)


# ---- Reading -----------------------------------------------------------------------------------

def tidy(trace):
    """The trace without entries that change nothing."""
    return [entry for k, entry in enumerate(trace) if not k or entry[1] != trace[k - 1][1]]


def characters(trace, baud, parity, rate):
    """[(byte, start), ...]. Every edge of a character has to be where that rate allows it, counted from its start."""
    bit, k, out = 1e12 / baud, 1, []
    least, most = bit / (1 + rate), bit / (1 - rate)
    need(trace[0][1] == 1, "the line must be idle at first")
    need(trace[-1][1] == 1, "the line stays low")
    while k < len(trace):
        start = trace[k][0]
        need(not out or start - out[-1][1] >= CHARACTER * least - ROUND, f"character {len(out)}: the stop bit before it is too short")
        levels, at = [], 0
        while at < CHARACTER:
            level = trace[k][1]
            to = trace[k + 1][0] - start if k + 1 < len(trace) else None
            if level == 1 and (to is None or to >= CHARACTER * least - ROUND):
                levels += [1] * (CHARACTER - at)
                k += 1
                break
            place = round(to / bit)
            need(place > at and place * least - ROUND <= to <= place * most + ROUND,
                 f"character {len(out)}: an edge {to / bit:.3f} bits after its start, the rate may be {100 * rate:.0f} % off")
            need(place < CHARACTER, f"character {len(out)}: the stop bit is low")
            levels += [level] * (place - at)
            at, k = place, k + 1
        byte = sum(b << i for i, b in enumerate(levels[1:9]))
        need(levels[10] == 1, f"character {len(out)}: the stop bit is low")
        if parity == "none":
            need(levels[9] == 1, f"character {len(out)}: only one stop bit, without parity there are two")
        else:
            need(levels == character(byte, parity), f"character {len(out)} ({byte:02x}) has the wrong parity")
        out.append((byte, start))
    return out


def read(trace, baud=FAST, parity="even", rate=RATE_TX):
    """Every frame in a trace, its CRC checked and taken away. rate: how far the baud rate may be off."""
    length = CHARACTER * 1e12 / baud
    short, long = silences(baud)
    room = rate / (1 - rate) * length + ROUND              # what the character before may add or take
    groups = []
    for byte, start in characters(tidy(trace), baud, parity, rate):
        silence = start - groups[-1][-1][1] - length if groups else None
        if silence is None or silence >= long - room:
            groups.append([(byte, start)])
            continue
        need(silence <= short + room, f"{silence / length:.2f} characters of silence inside a frame, 1.5 are allowed and 3.5 end it")
        groups[-1].append((byte, start))
    frames = []
    for group in groups:
        data = bytes(byte for byte, _ in group)
        need(4 <= len(data) <= LONGEST, f"a frame of {len(data)} bytes")
        need(crc16(data[:-2]).to_bytes(2, "little") == data[-2:], f"wrong CRC: {data[-2:].hex()} after {data[:-2].hex()}")
        frames.append(Frame(data[:-2], group[0][1], round(group[-1][1] + length)))
    return frames


def check_pause(before, after, baud=FAST):
    """The silence between two frames, in ps."""
    t = after.start - before.end
    need(t >= silences(baud)[1] - ROUND, f"{t / US:.0f} us between two frames, {silences(baud)[1] / US:.0f} are asked")
    return t


# ---- The far end -------------------------------------------------------------------------------

class Client:
    """Sends requests to a responder, one after the other, and keeps what comes back.

    requests: bytes without CRC, or (bytes, spoil) with a spoil of wave(). patience: ps that it waits for a response,
    the standard leaves that to the user ([S] 2.4.1). turnaround: ps after a broadcast. results has the data of each
    response or None. pauses: the silence before each response. errors: what the chip did wrong, in words."""

    def __init__(self, requests, baud=FAST, parity="even", off=0.0, shake=0, pause=0.0, rng=None,
                 patience=20_000 * US, turnaround=2_000 * US):  # fmt: skip
        self.requests = [r if isinstance(r, tuple) else (r, None) for r in requests]
        self.baud, self.parity, self.off, self.shake, self.pause = baud, parity, off, shake, pause
        self.rng, self.patience, self.turnaround = rng or random.Random(0), patience, turnaround
        self.results, self.pauses, self.errors = [], [], []
        self.t35 = round(silences(baud)[1]) + 1
        self.trace, self.last, self.edge, self.out, self.plan = [(0, 1)], 1, 0, 1, []
        self.asked, self.until, self.free = None, 0, self.t35

    @property
    def done(self):
        return not self.requests and self.asked is None

    @property
    def quiet_from(self):
        """When a response is over: 3.5 characters after the last one, whose bits may all be high after its last edge."""
        return self.edge + round(CHARACTER * 1e12 / self.baud) + self.t35

    @property
    def due(self):
        if self.plan:
            return self.plan[0][0]
        if len(self.trace) > 1:
            return self.quiet_from if self.last else None
        if self.asked:
            return self.until
        return self.free if self.requests else None

    def step(self, ps, level):
        level = 1 if level is None else level
        if level != self.last:
            if self.asked is None or ps < self.asked.end:
                self.errors.append(f"{ps}: the chip talks when nobody asked")
            self.trace.append((ps, level))
            self.last, self.edge = level, ps
        if len(self.trace) > 1 and self.last and ps >= self.quiet_from:
            self.finish(ps)
        elif self.asked and not self.plan and len(self.trace) == 1 and ps >= self.until:
            self.results.append(None)
            self.asked, self.free = None, ps
        if self.requests and self.asked is None and len(self.trace) == 1 and ps >= self.free:
            self.ask(ps)
        while self.plan and self.plan[0][0] <= ps:
            self.out = self.plan.pop(0)[1]
        return self.out

    def ask(self, ps):
        data, spoil = self.requests.pop(0)
        made = wave(data, self.baud, self.parity, self.off, self.shake, self.pause, 0, self.rng, spoil)[1:]
        self.plan = [(ps + t, level) for t, level in made]
        # The end of the last stop bit, from the last character: it is not an edge.
        size, bit = len(data) + 2, 1e12 / self.baud / (1 + self.off)
        extra = {"pause": sum(silences(self.baud)) / 2, "stop": bit}.get(spoil[1] if isinstance(spoil, tuple) else None, 0)
        end = round(ps + size * CHARACTER * bit + (size - 1) * self.pause * CHARACTER * 1e12 / self.baud + extra)
        self.asked = Frame(data, ps, end)
        self.until = end + max(self.t35, self.turnaround if data[0] == 0 else self.patience)

    def finish(self, ps):
        trace, self.trace = self.trace, [(self.edge, 1)]
        result = None
        try:
            frames = read(trace, self.baud, self.parity)
            need(len(frames) == 1, f"{len(frames)} frames for one request")
            result = frames[0].data
            if self.asked:
                self.pauses.append(check_pause(self.asked, frames[0], self.baud))
        except Wrong as wrong:
            self.errors.append(f"{trace[1][0]}: {wrong}")
        if self.asked:
            self.results.append(result)
        self.asked, self.free = None, ps
