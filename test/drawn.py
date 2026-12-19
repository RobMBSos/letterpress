#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Protocols that nobody chose: a random source draws a line code, and this file speaks and reads it.

Nothing here knows the chip. A protocol is a drawing and a few numbers, and the functions below make
the wire of a message from the drawing alone, and read a wire back into messages. sealed.py puts the
chip at the other end. docs/SEALED.md has the rules of the draw.

    python3 test/drawn.py <seed> [count]        prints the protocols that a seed draws
"""

import os
import random
import sys

CLOCK_PS = 16668                                # one clock of the chip at 60 MHz, as the test bench makes it
SHAPES = [(2, 4), (2, 5), (2, 6), (2, 8), (3, 4), (3, 5), (4, 4)]       # cells in a letter, ticks in a cell
CLOCKS = [2.5, 3, 3.75, 4, 5, 6, 7.3, 8, 10, 12, 16, 25]                # clocks in a tick
NAMES = ("zero", "one", "start", "end")
# The sender's clock is off by up to 0.5 % and its edges move by up to a quarter tick. Only the table of
# margins in docs/SEALED.md is made with other numbers.
OFFSET, SHAKE = float(os.environ.get("SEALED_OFFSET", 0.005)), float(os.environ.get("SEALED_SHAKE", 0.25))


def draw(rng):
    """One protocol. Every choice comes from rng, and a draw that breaks a rule is thrown away whole."""
    while True:
        cells, ticks = rng.choice(SHAPES)
        clocks = rng.choice(CLOCKS)
        idle = rng.randrange(2)
        patterns = ["".join(rng.choice("01") for _ in range(cells)) for _ in NAMES]
        zero, one, start, end = patterns
        quiet = str(idle)
        rules = [
            cells * ticks * clocks >= 24,                               # a letter lasts 24 clocks or more
            len(set(patterns)) == 4,                                    # four different letters
            all("01" in p or "10" in p for p in (zero, one)),           # every bit has an edge to follow
            start[0] != quiet,                                          # a frame begins with an edge
            end[-1] == quiet,                                           # and leaves the wire at rest
            all(quiet * s + start[: cells - s] != start for s in range(1, cells)),      # no start before the start
            all(end[s:] + quiet * s != start for s in range(1, cells)),                 # and none after the end
        ]
        if not all(rules):
            continue
        bits = rng.choice([8, 12, 16])
        return {
            "cells": cells, "ticks": ticks, "rate": round(65536 / clocks), "idle": idle,
            "zero": zero, "one": one, "start": start, "end": end,
            "code": rng.choice(["plain", "change"]),
            "crc_bits": bits, "crc": rng.getrandbits(bits) | 1,
            "words": rng.randint(1, 4),
            "offset": rng.uniform(-OFFSET, OFFSET), "shake": SHAKE,
        }  # fmt: skip


def tick_ps(protocol):
    """How long the chip makes one tick: 65536 / rate clocks."""
    return 65536 / protocol["rate"] * CLOCK_PS


def bit_rate(protocol):
    return 1e12 / (tick_ps(protocol) * protocol["cells"] * protocol["ticks"])


def check_sum(protocol, bits):
    """The rest of the division by the polynomial, most significant bit first, starting from zero."""
    size, r = protocol["crc_bits"], 0
    for bit in bits:
        top = bit ^ r >> size - 1
        r = r << 1 & (1 << size) - 1
        if top:
            r ^= protocol["crc"]
    return [r >> k & 1 for k in range(size - 1, -1, -1)]


def bits_of(words):
    return [word >> k & 1 for word in words for k in range(15, -1, -1)]


def letters_of(protocol, words):
    """The letters of one frame. With the code "change" a one is the other letter than the one before,
    and a zero the same letter again. The first letter counts from "zero"."""
    bits = bits_of(words)
    bits += check_sum(protocol, bits)
    out, last = ["start"], 0
    for bit in bits:
        last = last ^ bit if protocol["code"] == "change" else bit
        out.append(NAMES[last])
    return out + ["end"]


def cells_of(protocol, frames, gap=3, spoil=None):
    """The level of the wire in every cell: frames with `gap` letters of rest after each one.
    spoil = (frame, letter): that data letter is sent as the other one."""
    out = []
    for n, words in enumerate(frames):
        letters = letters_of(protocol, words)
        if spoil and spoil[0] == n:
            k = 1 + spoil[1] % (len(letters) - 2)
            letters[k] = "one" if letters[k] == "zero" else "zero"
        for name in letters:
            out += [int(c) for c in protocol[name]]
        out += [protocol["idle"]] * (gap * protocol["cells"])
    return out


def edges_of(protocol, cells, rng, lead=4):
    """(time in ps, level) for a sender with its own clock and shaking edges, after `lead` letters of rest."""
    tick = tick_ps(protocol) * (1 + protocol["offset"])
    cell = tick * protocol["ticks"]
    at, level, out = lead * protocol["cells"] * cell, protocol["idle"], []
    for k, now in enumerate(cells):
        if now != level:
            level = now
            out.append((round(at + k * cell + rng.uniform(-1, 1) * protocol["shake"] * tick), level))
    return out, round(at + len(cells) * cell)


def level_at(trace, ps):
    """The level of a recorded wire at a time. The trace is a list of (ps, level) in order."""
    low, high = 0, len(trace) - 1
    while low < high:
        middle = (low + high + 1) // 2
        if trace[middle][0] <= ps:
            low = middle
        else:
            high = middle - 1
    return trace[low][1]


def read(protocol, trace, frames, gap=3):
    """Judges a wire that the chip drove. Gives the frames found and what was wrong.

    The first edge away from the level of rest is the start of the first frame. From there every
    tick is looked at in its middle and has to be what the drawing says, for all frames and the rests
    between them. Every edge has to sit on a tick, within one clock and a half."""
    tick, cells, ticks = tick_ps(protocol), protocol["cells"], protocol["ticks"]
    first = next((at for at, level in trace[1:] if level != protocol["idle"]), None)
    if first is None:
        return {"frames": 0, "wrong_ticks": None, "edge_ps": None, "note": "the wire never left its rest"}
    want = [level for level in cells_of(protocol, frames, gap) for _ in range(ticks)]
    seen = [level_at(trace, first + (k + 0.5) * tick) for k in range(len(want))]
    wrong = sum(a != b for a, b in zip(seen, want))
    end = first + len(want) * tick
    worst = max((abs((at - first) / tick - round((at - first) / tick)) * tick for at, _ in trace[1:] if first <= at < end), default=0)
    # the frames, read back from the ticks that were seen: letters, bits, check sum
    found, at, size = [], 0, cells * ticks
    letter = {tuple(int(c) for c in protocol[name] for _ in range(ticks)): k for k, name in enumerate(NAMES)}
    for words in frames:
        count = 16 * len(words) + protocol["crc_bits"]
        got = [letter.get(tuple(seen[at + k * size : at + (k + 1) * size])) for k in range(count + 2)]
        at += (count + 2 + gap) * size
        if got[0] != 2 or got[-1] != 3 or any(g not in (0, 1) for g in got[1:-1]):
            continue
        bits, last = [], 0
        for g in got[1:-1]:
            bits.append(g ^ last if protocol["code"] == "change" else g)
            last = g
        data, tail = bits[: 16 * len(words)], bits[16 * len(words) :]
        if check_sum(protocol, data) == tail:
            found.append([int("".join(map(str, data[k : k + 16])), 2) for k in range(0, len(data), 16)])
    return {"frames": sum(a == b for a, b in zip(found, frames)) if len(found) == len(frames) else 0,
            "wrong_ticks": wrong, "ticks": len(want), "edge_ps": round(worst)}


def describe(protocol):
    code = "each bit is its letter" if protocol["code"] == "plain" else "a one changes the letter"
    return (f"{protocol['cells']} cells of {protocol['ticks']} ticks, {bit_rate(protocol) / 1e3:.0f} kb/s, rest {protocol['idle']}, "
            f"0={protocol['zero']} 1={protocol['one']} start={protocol['start']} end={protocol['end']}, {code}, "
            f"check sum of {protocol['crc_bits']} bits with 0x{protocol['crc']:x}, {16 * protocol['words']} data bits")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    source = random.Random(sys.argv[1])
    for number in range(int(sys.argv[2]) if len(sys.argv) > 2 else 10):
        print(f"{number + 1:3}  {describe(draw(source))}")
