#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The blind judge: is what the ear learned from the chip's recordings the code that is on the wire?

drawn.py draws a code. A far end sends endless frames of random data in it, with its own clock, moving
edges and rests of any length. tools/learn.py, the ear, gets recordings of that wire and nothing else, in
a process of its own that is told no seed, no name and no drawing. This file decides if its answer is right.

Right means the same signal, not the same numbers. The answer is spoken the way the chip would speak it,
and the far end reads every frame by the true drawing, on the sender's real clock. The frames that a drawing
can make are given by a few of them, one for each data bit and one more, because letters and check sums only
add bits. If the far end takes those, it takes all. Both drawings have as many frames as there are data, so
they make the same ones, and no listener could tell them apart.

On a few wires two drawings make the same frames and give them other data. There the right answer is none.
undecided() finds these wires from the true drawing alone. docs/UNKNOWN.md has the rules.

    python3 test/unknown.py --offline <seed> [count] [--jobs 2]      without the chip: samples made from the edges
    python3 test/unknown.py --add <report> <report> ...              adds the reports of parts up to one

tools/unknown.sh does the same with the chip in Verilator (unknown_chip.py), which then also has to speak
and hear with what was learned.
"""

import hashlib
import json
import os
import random
import select
import shutil
import subprocess
import sys
import tempfile
import time
from bisect import bisect_right
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import drawn

ROOT = Path(__file__).resolve().parent.parent
LEARN = ROOT / "tools" / "learn.py"
FOLDER = ROOT / "build" / "unknown"
WORDS = 880                                     # of 16 samples in one recording: what the recorder keeps
RECORDINGS, SLOWEST = 40, 4096                  # at most, for one wire, and the most clocks between two samples
PATIENCE = 120                                  # seconds that the ear may think about one recording
CLOCK = drawn.CLOCK_PS
KEYS = ("cells", "ticks", "rate", "idle", "zero", "one", "start", "end", "code", "crc_bits", "crc", "words")
RIGHT, NONE, WRONG = "learned and right", "no answer", "WRONG ANSWER"
GUESS = "the signal is right, but A GUESS"        # an answer on a wire where nobody can know
CHIP = "the drawing is right, the CHIP FAILED"


# ---- The far end ------------------------------------------------------------------------------------

def real_tick(protocol):
    return drawn.tick_ps(protocol) * (1 + protocol["offset"])


def rest(protocol, rng):
    """A rest in ps: 3 to 10 letters, and only sometimes a whole number of ticks."""
    ticks = rng.uniform(3, 10) * protocol["cells"] * protocol["ticks"]
    return (round(ticks) if rng.random() < 0.25 else ticks) * real_tick(protocol)


def stream(protocol, rng, frames):
    """(ps, level) of every edge, for frames given as cells, with a rest after each one."""
    at = 0.0
    for cells in frames:
        edges, end = drawn.edges_of(protocol, cells, rng, lead=0)
        for when, level in edges:
            yield round(at + when), level
        at += end + rest(protocol, rng)


def data(protocol, rng):
    return [rng.getrandbits(16) for _ in range(protocol["words"])]


def in_both_codes(protocol, words):
    """Whether a frame is a good one also for somebody who takes plain for change, or change for plain. About half
    of all frames are: if p divides the letters L, it divides (x+1)L, and only a one at the end is lost there."""
    letters = [name == "one" for name in drawn.letters_of(protocol, words)[1:-1]]
    if protocol["code"] == "plain":
        letters = [a ^ b for a, b in zip(letters, [0, *letters])]
    size = 16 * protocol["words"]
    return drawn.check_sum(protocol, letters[:size]) == [int(bit) for bit in letters[size:]]


def telling(protocol, rng, count, but=None):
    """New random data for some frames, drawn again as long as all of them are good in both codes: then a few frames
    could not tell the codes apart. The frame with the number `but` will be damaged and does not count."""
    while True:
        frames = [data(protocol, rng) for _ in range(count)]
        if not all(in_both_codes(protocol, words) for n, words in enumerate(frames) if n != but):
            return frames


def endless(protocol, rng):
    while True:
        yield drawn.cells_of(protocol, [data(protocol, rng)], gap=0)


def message(protocol, rng, frames, spoiled, letter):
    """Some frames, one of them with one letter changed. Gives the edges and the end in ps."""
    cells = [drawn.cells_of(protocol, [words], gap=0, spoil=(0, letter) if n == spoiled else None) for n, words in enumerate(frames)]
    edges = list(stream(protocol, rng, cells))
    return edges, edges[-1][0] + round(11 * protocol["cells"] * protocol["ticks"] * real_tick(protocol))


class Line:
    """A wire that moves for ever, seen from a random moment on."""

    def __init__(self, edges, level, start=0):
        self.edges, self.level = edges, level
        self.now, self.next = 0, (0, level)
        self.start = start
        self.at(0)

    def at(self, ps):
        """The level at a time, which may not go back."""
        while self.next is not None and self.next[0] - self.start <= ps:
            self.level = self.next[1]
            self.next = next(self.edges, None)
        return self.level

    def moves(self):
        """The edges that are still to come, as (ps, level)."""
        while self.next is not None:
            when, self.level = self.next
            self.next = next(self.edges, None)
            yield when - self.start, self.level


def wire(protocol, rng):
    """The wire of a drawn code. It starts anywhere in its first three frames."""
    letters = 16 * protocol["words"] + protocol["crc_bits"] + 2
    start = rng.uniform(0, 3 * (letters + 6.5) * protocol["cells"] * protocol["ticks"] * real_tick(protocol))
    return Line(stream(protocol, rng, endless(protocol, rng)), protocol["idle"], round(start))


# ---- Wires that must give no answer -------------------------------------------------------------------

def noise(protocol, rng):
    at, level, tick = 0.0, 0, real_tick(protocol)
    while True:
        at, level = at + (0.3 + 3 * rng.expovariate(1)) * tick, 1 - level
        yield round(at), level


def square(protocol, rng):
    half, shake = rng.uniform(4, 60) * CLOCK, rng.choice([0, 0.05])
    n = 0
    while True:
        n += 1
        yield round((n + rng.uniform(-shake, shake)) * half), n & 1


def tail_of(protocol, bits, kind, rng):
    """The bits after the data in a code that is not of the family."""
    if kind == "no check sum":
        return [rng.getrandbits(1) for _ in range(protocol["crc_bits"])]
    # a check sum that starts from ones: the same as ones added to the first bits of the data
    size = protocol["crc_bits"]
    return drawn.check_sum(protocol, [bit ^ (k < size) for k, bit in enumerate(bits)])


def outside(kind):
    def frames(protocol, rng):
        while True:
            if kind == "frames of any length":
                yield drawn.cells_of(protocol, [[rng.getrandbits(16) for _ in range(rng.randint(1, 4))]], gap=0)
                continue
            bits = drawn.bits_of(data(protocol, rng))
            out, last = [int(c) for c in protocol["start"]], 0
            for bit in bits + tail_of(protocol, bits, kind, rng):
                last = last ^ bit if protocol["code"] == "change" else bit
                out += [int(c) for c in protocol[drawn.NAMES[last]]]
            yield out + [int(c) for c in protocol["end"]]

    def bytes_(protocol, rng):
        """A UART: a start bit, eight bits without an edge of their own, a stop bit."""
        while True:
            yield [cell for _ in range(rng.randint(1, 12)) for cell in (0, *(rng.getrandbits(1) for _ in range(8)), 1)]

    def edges(protocol, rng):
        if kind == "bytes of a UART":
            protocol = {**protocol, "cells": 1, "ticks": 8, "idle": 1}
            return stream(protocol, rng, bytes_(protocol, rng))
        return stream(protocol, rng, frames(protocol, rng))

    return edges


OUTSIDE = {k: outside(k) for k in ("bytes of a UART", "no check sum", "a check sum that starts from ones", "frames of any length")}
SILENT = {"noise": noise, "still": lambda protocol, rng: iter(()), "square wave": square, **OUTSIDE}


def silent_wire(kind, rng):
    """A wire that must give no answer. Clocks, letters and the level of rest come from a drawn code."""
    protocol = drawn.draw(rng)
    if kind == "a check sum that starts from ones":     # with 8 bits one in 128 of these is a code of the family
        while protocol["crc_bits"] != 16:
            protocol = drawn.draw(rng)
    level = 1 if kind == "bytes of a UART" else protocol["idle"]
    return Line(SILENT[kind](protocol, rng), level, round(rng.uniform(0, 2e8)))


# ---- What the chip does, without the chip ---------------------------------------------------------------

def ticks_at(rate, count, phase=0):
    """The clocks at which a voice ends its ticks: it adds the rate in every clock, and a carry is a tick."""
    return [-((phase - (k << 16)) // rate) for k in range(1, count + 1)]


def record(line, clocks, start):
    """What the recorder keeps from a moment on: 880 words, the first sample is bit 0 of the first word. The rate of
    a voice is a whole number of 1/65536, so the time between two samples is 65536 / round(65536 / clocks) clocks. For
    2, 4, 8 and so on that is exact, for 10 it is 0.006 % less, and for 100 it is 0.05 % more."""
    levels = [line.at(start + at * CLOCK) for at in ticks_at(round(65536 / clocks), 16 * WORDS)]
    return [sum(level << k for k, level in enumerate(levels[at : at + 16])) for at in range(0, len(levels), 16)]


def spoken(drawing, words, phase=0):
    """The wire when the chip says one frame of a drawing: edges at whole clocks, as (ps, level). `phase` is
    what the voice has left of the rate at the first edge, less than one rate."""
    cells = drawn.cells_of(drawing, [words], gap=3)
    ends = [0, *ticks_at(drawing["rate"], len(cells) * drawing["ticks"], phase)]
    level, trace = drawing["idle"], [(-10 * CLOCK, drawing["idle"])]
    for k, now in enumerate(cells):
        if now != level:
            level = now
            trace.append((ends[k * drawing["ticks"]] * CLOCK, level))
    return trace


# ---- The judge --------------------------------------------------------------------------------------------

def read(protocol, trace, count):
    """Reads `count` frames that the chip said, each on its own: from its first edge, on the sender's real clock,
    every tick in its middle, by the true drawing. Gives for each frame its data, or a text that says why not."""
    tick, idle = real_tick(protocol), protocol["idle"]
    times, levels = [at for at, _ in trace], [level for _, level in trace]
    letters = 16 * protocol["words"] + protocol["crc_bits"] + 2
    size = protocol["cells"] * protocol["ticks"]
    name = {tuple(int(c) for c in protocol[n] for _ in range(protocol["ticks"])): k for k, n in enumerate(drawn.NAMES)}
    out, at = [], 0
    if levels[0] != idle:
        return ["the wire does not rest at its level"] * count
    while len(out) < count:
        while at < len(times) and levels[at] == idle:
            at += 1
        if at == len(times):
            out.append("no frame")
            continue
        first = times[at]
        look = lambda k: levels[bisect_right(times, first + (k + 0.5) * tick) - 1]
        got = [name.get(tuple(look(n * size + k) for k in range(size))) for n in range(letters)]
        quiet = all(look(k) == idle for k in range(letters * size, (letters + 3) * size - 1))
        at = bisect_right(times, first + ((letters + 3) * size - 1) * tick)
        wrong = [n for n, g in enumerate(got) if g not in ((2,) if n == 0 else (3,) if n == letters - 1 else (0, 1))]
        if wrong:
            out.append(f"letter {wrong[0]} of {letters} is not as drawn")
        elif not quiet:
            out.append("the frame goes on after its end")
        else:
            bits, last = [], 0
            for g in got[1:-1]:
                bits.append(g ^ last if protocol["code"] == "change" else g)
                last = g
            words, tail = bits[: 16 * protocol["words"]], bits[16 * protocol["words"] :]
            if drawn.check_sum(protocol, words) == tail:
                out.append([int("".join(map(str, words[k : k + 16])), 2) for k in range(0, len(words), 16)])
            else:
                out.append("wrong check sum")
    if any(level != idle for level in levels[at:]):
        out.append("more frames than were said")
    return out


def frames_in(protocol, clocks, words):
    """(good, all) frames that lie whole in a recording, read from its samples by the true drawing."""
    levels = [word >> k & 1 for word in words for k in range(16)]
    trace = [(0, levels[0])] + [(k * clocks * CLOCK, b) for k, (a, b) in enumerate(zip(levels, levels[1:]), 1) if a != b]
    letter = protocol["cells"] * protocol["ticks"] * real_tick(protocol)
    long = (16 * protocol["words"] + protocol["crc_bits"] + 5) * letter
    good = whole = 0
    for (before, _), (at, level) in zip(trace, trace[1:]):
        if level != protocol["idle"] and at - before > 2.9 * letter and at + long < len(levels) * clocks * CLOCK:
            cut = [(before, protocol["idle"])] + [e for e in trace if at <= e[0] < at + long]
            whole += 1
            good += not isinstance(read(protocol, cut, 1)[0], str)
    return good, whole


def legal(answer):
    """Why an answer is not a drawing of the family, or None."""
    number = lambda key, low, high: type(answer[key]) in (int, float) and low <= answer[key] <= high and answer[key] == answer[key]
    if not isinstance(answer, dict) or any(key not in answer for key in KEYS):
        return "keys are missing"
    if (answer["cells"], answer["ticks"]) not in drawn.SHAPES:
        return "no such cells and ticks"
    if not number("rate", 1, 65535) or answer["idle"] not in (0, 1) or answer["code"] not in ("plain", "change"):
        return "a rate, a level of rest or a code that does not exist"
    if any(not isinstance(answer[n], str) or len(answer[n]) != answer["cells"] or set(answer[n]) - {"0", "1"} for n in drawn.NAMES):
        return "a letter that is no drawing"
    if len({answer[n] for n in drawn.NAMES}) != 4:      # difference() counts on it: other data gives another wire
        return "two letters are the same"
    if answer["crc_bits"] not in (8, 12, 16) or type(answer["crc"]) is not int or not 0 <= answer["crc"] < 1 << answer["crc_bits"]:
        return "a check sum that does not exist"
    if not answer["crc"] & 1:
        return "an even polynomial, which is not in the family"
    if type(answer["words"]) is not int or not 1 <= answer["words"] <= 4:
        return "a length that does not exist"


def taught(answer):
    """The drawing as the chip gets it: nothing but the keys of the interface, and a whole number for the rate."""
    return {**{key: answer[key] for key in KEYS}, "rate": round(answer["rate"]), "offset": 0.0, "shake": 0.0}


def difference(answer, protocol, rng):
    """What makes the answer another signal than the protocol, or None if they are the same. See the top of the file."""
    size = 16 * answer["words"]
    for k in range(size + 1):
        value = 1 << size - 1 - k if k < size else 0
        frame = [value >> 16 * n & 0xFFFF for n in range(answer["words"] - 1, -1, -1)]
        got = read(protocol, spoken(answer, frame, rng.randrange(answer["rate"])), 1)
        if len(got) != 1 or isinstance(got[0], str):
            return f"the far end refuses a frame: {got[-1]}"


def undecided(protocol):
    """The other drawing of the family that makes exactly the frames of this one and gives them other data, or None.
    If there is one, no listener can know what the sender means. The letters of the two are the same drawings, so
    only their names and the code can differ, and then the polynomial follows: it is the check sum of the data 0...01."""
    names, size = drawn.NAMES, 16 * protocol["words"]
    for code in ("plain", "change"):
        for swap in (0, 1):
            if (code, swap) == (protocol["code"], 0):
                continue
            # the letters that the other drawing says for the data 0...01, by the names of this one
            letters = [int(k == size - 1) ^ swap for k in range(size)]
            bits = [a ^ b for a, b in zip(letters, [0, *letters])] if protocol["code"] == "change" else letters
            data = [int("".join(map(str, bits[k : k + 16])), 2) for k in range(0, size, 16)]
            whole = [names.index(name) ^ swap for name in drawn.letters_of(protocol, data)[1:-1]]
            tail = [a ^ b for a, b in zip(whole, [0, *whole])][size:] if code == "change" else whole[size:]
            crc = int("".join(map(str, tail)), 2)
            other = {**protocol, "code": code, "crc": crc, "offset": 0.0, "shake": 0.0}
            if swap:
                other["zero"], other["one"] = protocol["one"], protocol["zero"]
            true = {**protocol, "offset": 0.0, "shake": 0.0}
            if crc & 1 and difference(other, true, random.Random(0)) is None:
                return {key: other[key] for key in KEYS}


def meaning(answer, protocol, words):
    """The data that a frame of the protocol carries for somebody who knows only the answer. If zero and one, or the
    two codes, cannot be told apart on this wire, that may be other data than the sender meant."""
    wide = lambda drawing, name: "".join(c * (12 // drawing["cells"]) for c in drawing[name])
    bit = {wide(answer, "zero"): 0, wide(answer, "one"): 1}
    letters = [bit.get(wide(protocol, name)) for name in drawn.letters_of(protocol, words)[1:-1]]
    if None in letters:
        return None
    if answer["code"] == "change":
        letters = [a ^ b for a, b in zip(letters, [0, *letters])]
    return [int("".join(map(str, letters[k : k + 16])), 2) for k in range(0, 16 * answer["words"], 16)]


# ---- The ear, in a process of its own -----------------------------------------------------------------------

EAR = """
import json, os, sys
out = os.fdopen(os.dup(1), "w")
os.dup2(2, 1)                       # what the ear prints is not an answer
sys.path.insert(0, sys.argv[1])
import learn
def say(what):
    out.write(json.dumps(what) + "\\n")
    out.flush()
ear = learn.Ear()
while (clocks := ear.wants()) is not None:
    say({"wants": clocks})
    ear.hear(*json.loads(sys.stdin.readline()))
answer = ear.answer()
say({"answer": answer, "why": str(getattr(ear, "why", ""))})
"""


class Fault(Exception):
    """The ear broke the interface: it crashed, was too slow, or asked for something that the chip cannot do."""


class Ear:
    """learn.py alone in an empty folder, with an empty environment. It gets clocks and words through a pipe."""

    program = EAR

    def __init__(self, source=LEARN, patience=PATIENCE):
        self.patience, self.count, self.seconds, self.why, self.rest = patience, 0, 0.0, "", b""
        self.folder = tempfile.mkdtemp(prefix="ear-")
        shutil.copy(source, Path(self.folder) / "learn.py")
        self.errors = open(Path(self.folder) / "errors", "w+")
        python = shutil.which("python3")                    # in the simulator sys.executable is not Python
        self.process = subprocess.Popen([python, "-I", "-B", "-c", self.program, self.folder], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=self.errors, cwd=self.folder, env={"PATH": os.environ.get("PATH", "")})

    def reply(self):
        began = time.monotonic()
        while b"\n" not in self.rest:
            left = began + self.patience - time.monotonic()
            if left <= 0 or not select.select([self.process.stdout], [], [], left)[0]:
                raise Fault(f"it thought for more than {self.patience} seconds")
            more = os.read(self.process.stdout.fileno(), 1 << 16)
            if not more:
                self.errors.seek(0)
                raise Fault("it crashed: " + (self.errors.read().strip().splitlines() or ["no message"])[-1])
            self.rest += more
        line, self.rest = self.rest.split(b"\n", 1)
        self.seconds += time.monotonic() - began
        return json.loads(line)

    def wants(self):
        """Clocks between two samples of the next recording, or None when it has its answer."""
        self.last = self.reply()
        if "wants" not in self.last:
            return None
        clocks = self.last["wants"]
        if type(clocks) is not int or not 2 <= clocks <= SLOWEST:
            raise Fault(f"it asked for {clocks} clocks between two samples")
        if self.count == RECORDINGS:
            raise Fault(f"it asked for more than {RECORDINGS} recordings")
        return clocks

    def hear(self, clocks, words):
        self.count += 1
        try:
            self.process.stdin.write(json.dumps([clocks, words]).encode() + b"\n")
            self.process.stdin.flush()
        except BrokenPipeError:
            pass                                            # reply() says why

    def answer(self):
        self.why = self.last["why"]
        return self.last["answer"]

    def close(self):
        self.process.kill()
        self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()
        self.errors.close()
        shutil.rmtree(self.folder)


class StandIn:
    """Not an ear: it is told the true drawing, and may change it. Only for tests of the judge."""

    def __init__(self, protocol, change=lambda drawing: drawing, asks=(2, 5)):
        told = {**{key: protocol[key] for key in KEYS}, "rate": round(protocol["rate"] / (1 + protocol["offset"]))}
        self.told, self.asks, self.count, self.seconds, self.why = change(told), list(asks), 0, 0.0, "a stand-in that was told the drawing"

    def wants(self):
        return self.asks[self.count] if self.count < len(self.asks) else None

    def hear(self, clocks, words):
        self.count += 1

    def answer(self):
        return self.told

    def close(self):
        pass


LIES = {
    "one cell of a letter": lambda q: {**q, "one": q["one"][:-1] + str(1 - int(q["one"][-1]))},
    "one cell of the start": lambda q: {**q, "start": q["start"][:-1] + str(1 - int(q["start"][-1]))},
    "one cell of the end": lambda q: {**q, "end": str(1 - int(q["end"][0])) + q["end"][1:]},
    "another polynomial": lambda q: {**q, "crc": q["crc"] ^ 2},
    "zero and one exchanged": lambda q: {**q, "zero": q["one"], "one": q["zero"]},
    "the other code": lambda q: {**q, "code": "plain" if q["code"] == "change" else "change"},
    "a clock 3 % fast": lambda q: {**q, "rate": round(q["rate"] * 1.03)},
    "a clock 3 % slow": lambda q: {**q, "rate": round(q["rate"] * 0.97)},
    "one word more or less": lambda q: {**q, "words": q["words"] - 1 or 2},
}


# ---- One wire ----------------------------------------------------------------------------------------------------

def verdict(ear, answer, fault, protocol, rng):
    """The first part of a line of the report. `protocol` is None for a wire that must give no answer."""
    line = {"verdict": NONE, "why": fault or ear.why, "fault": bool(fault), "recordings": ear.count, "samples": 16 * WORDS * ear.count,
            "seconds": round(ear.seconds, 2), "answer": answer, "wrong": None, "undecided": bool(protocol and undecided(protocol))}
    if answer is None:
        return line
    line["wrong"] = "there is nothing to learn on this wire" if protocol is None else legal(answer) or difference(taught(answer), protocol, rng)
    return {**line, "verdict": WRONG if line["wrong"] else GUESS if line["undecided"] else RIGHT}


def listen(ear, line, rng):
    """The ear asks and gets recordings, without the chip. Gives the answer and the fault, one of them None."""
    now = 0
    try:
        while (clocks := ear.wants()) is not None:
            now += rng.uniform(50_000, 150_000) * CLOCK     # the host reads the last recording in the meantime
            ear.hear(clocks, record(line, clocks, now))
            now += 16 * WORDS * clocks * CLOCK
        return ear.answer(), None
    except Fault as fault:
        return None, f"FAULT of the ear, {fault}"


def job_of(seed, count):
    """The wires of a round: the drawn codes, as `python3 test/drawn.py <seed> <count>` prints them."""
    source = random.Random(seed)
    return [drawn.draw(source) for _ in range(count)]


def offline(work):
    seed, name, protocol, source = work
    rng = random.Random(f"{seed}, wire {name}")
    line = silent_wire(name, rng) if protocol is None else wire(protocol, rng)
    ear = StandIn(protocol) if source is None else Ear(source)
    try:
        return verdict(ear, *listen(ear, line, rng), protocol, rng)
    finally:
        ear.close()


def tell(name, line, protocol):
    """One wire in words."""
    text = f"{name:>3}  {line['verdict']:<17}  {line['recordings']:>2} recordings, {line['samples']:>6} samples, {line['seconds']:5.1f} s"
    if protocol:
        text += "  " + drawn.describe(protocol)
    if line["wrong"]:
        text += f"\n     wrong because: {line['wrong']}\n     the ear said: {json.dumps(line['answer'])}"
    if line["verdict"] != RIGHT:
        text += f"\n     the ear's reason: {line['why']}"
    if line.get("undecided"):
        text += "\n     the judge: two drawings of the family make exactly these frames, so nobody can know"
    return text


def files():
    """The files that make a result, so that two reports can be compared."""
    paths = [ROOT / name for name in ("tools/learn.py", "tools/taught.py", "test/unknown.py", "test/unknown_chip.py", "test/drawn.py", "test/sealed.py")]
    paths += sorted((ROOT / "src").glob("*.sv"))
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None for p in paths}


def report(job, lines, silent, given):
    """What is kept of a run. `given` are the files() it was made with."""
    whole = (job["from"], job["to"]) == (0, job["count"])
    text = [] if whole or not lines else [f"ONLY A SLICE: wires {job['from'] + 1} to {job['to']} of {job['count']}"]
    text += summary(lines, silent)
    if job["stand_in"]:
        text += ["A STAND-IN WAS TOLD EVERY DRAWING. This says nothing about learning."]
    return {**job, "summary": text, "files": given, "protocols": lines, "silent": silent}


def report_name(job):
    name = "".join(c if c.isascii() and c.isalnum() else "-" for c in job["seed"])[:40] + ("-stand-in" if job["stand_in"] else "")
    if job["to"] == 0:
        return name + "-silent.json"
    return name + ("" if (job["from"], job["to"]) == (0, job["count"]) else f"-{job['from']}-{job['to']}") + ".json"


def add(parts):
    """The report of a whole run from those of its slices and of the wires without an answer, which are the
    part from 0 to 0 and have no count. Says what does not fit together."""
    parts = sorted(parts, key=lambda part: (part["from"], part["to"]))
    first, at, lines, silent = parts[-1], 0, [], []
    if sum(bool(part["silent"]) for part in parts) > 1:
        raise ValueError("the wires without an answer are there twice")
    for part in parts:
        if any(part[key] != first[key] for key in ("seed", "stand_in", "files")) or part["to"] and part["count"] != first["count"]:
            raise ValueError("the parts are not of the same run: another seed, count or file")
        if part["from"] != at or len(part["protocols"]) != part["to"] - at:
            raise ValueError(f"wire {at + 1} is missing, or is there twice")
        at, lines, silent = part["to"], lines + part["protocols"], silent + part["silent"]
    if at != first["count"]:
        raise ValueError(f"wires {at + 1} to {first['count']} are missing")
    for protocol, line in zip(job_of(first["seed"], at), lines):
        if any(line["protocol"][key] != value for key, value in protocol.items()):
            raise ValueError("a wire is not the one that the seed draws")
    return report({"seed": first["seed"], "count": at, "from": 0, "to": at, "stand_in": first["stand_in"]}, lines, silent, first["files"])


def summary(lines, silent):
    """The result in lines. Wires that did not run are not mentioned here: tools/unknown.sh says how to run them."""
    count = Counter(line["verdict"] for line in lines)
    quiet = [line for line in lines if line["verdict"] == NONE]
    excused = sum(line["undecided"] and not line["fault"] for line in quiet)
    out = [] if not lines else [
           f"{count[RIGHT]} of {len(lines)} learned and right",
           f"{excused} no answer, and nobody can know ({sum(line['undecided'] for line in lines)} such wires)",
           f"{len(quiet) - excused} no answer, but it can be known",
           f"{count[WRONG]} WRONG ANSWERS"]
    out += [f"{count[GUESS]} GUESSES where nobody can know"] if count[GUESS] else []
    out += [f"{count[CHIP]} right drawings with which THE CHIP FAILED"] if count[CHIP] else []
    faults = sum(line["fault"] for line in lines + silent)
    out += [f"{faults} FAULTS of the ear, counted as no answer"] if faults else []
    if silent:
        out.append(f"{sum(line['verdict'] == NONE for line in silent)} of {len(silent)} wires without an answer gave none")
    if lines:
        out.append(f"{sum(line['recordings'] for line in lines)} recordings, {sum(line['samples'] for line in lines)} samples, "
                   f"at most {max(line['recordings'] for line in lines)} recordings for one wire")
    return out


def main(words):
    if words[:1] == ["--add"] and len(words) > 1:
        try:
            whole = add([json.loads(Path(name).read_text()) for name in words[1:]])
        except ValueError as error:
            sys.exit(str(error))
        path = FOLDER / report_name(whole)
        path.write_text(json.dumps(whole, indent=1))
        print("\n".join([*whole["summary"], f"the report is {path.relative_to(ROOT)}"]))
        return any(line["verdict"] in (WRONG, CHIP) or line["fault"] for line in whole["protocols"] + whole["silent"])
    jobs = 1
    if "--jobs" in words:
        at = words.index("--jobs")
        jobs = int(words[at + 1])
        del words[at : at + 2]
    truth = "--stand-in" in words                           # for tests of the judge: the ear is told the drawing
    words = [w for w in words if w != "--stand-in"]
    if len(words) not in (2, 3) or words[0] != "--offline":
        sys.exit(__doc__)
    if not truth and not LEARN.exists():
        sys.exit("tools/learn.py is not here yet. With --stand-in the judge runs with an ear that is told the drawing.")
    seed, protocols = words[1], job_of(words[1], int(words[2]) if len(words) > 2 else 20)
    source = None if truth else LEARN
    work = [(seed, n, protocol, source) for n, protocol in enumerate(protocols, 1)]
    quiet = [] if truth else [(seed, kind, None, source) for kind in SILENT]
    with ProcessPoolExecutor(jobs) as pool:
        lines = []
        for (_, name, protocol, _), line in zip(work + quiet, pool.map(offline, work + quiet)):
            print(tell(name, line, protocol), flush=True)
            lines.append(line)
    if truth:
        print("A STAND-IN WAS TOLD EVERY DRAWING. This says nothing about learning.")
    print("\n".join(summary(lines[: len(work)], lines[len(work) :])))
    return any(line["verdict"] == WRONG or line["fault"] for line in lines)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
