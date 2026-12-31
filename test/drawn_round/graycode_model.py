# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""An encoder with 2 to 8 wires in the reflected binary code. Times are in ps, a trace is [(ps, word), ...], d0 is bit 0.

code(p), position(word)          from a position to its wires and back
wave(path, n, state)             a right signal of the positions in `path`. shake, rng: uneven states. spoil: a wrong one
read(trace, n)                   what a source showed: a list of Step(ps, position, count), or Wrong
steady(trace, n, state)          the same at a constant speed: every state is as long as the data sheet allows
printed(trace, n)                the rows "phase" and "count" that a right decoder prints for this trace
walk(rng, n, steps)              a random path with turns, over both ends of the code

Sources: F. Gray, US patent 2 632 058 (the code), Broadcom AV02-1132EN, HEDS-9040/9140 (page 6: 100 kHz for a cycle of four
states, 90 degrees for a state with an error of 30 at most). There is no source for more than two wires: same speed."""

import sys
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import need  # noqa: E402

US = 1_000_000
STATE = 2.5 * US                                           # a quarter of a cycle at 100 kHz
LEAST, MOST = 2 / 3, 4 / 3                                 # 90 degrees, 30 more or less
SHORTEST = STATE * LEAST

Step = namedtuple("Step", "ps position count")


def code(p):
    return p ^ p >> 1


def position(word):
    p = 0
    while word:
        p ^= word
        word >>= 1
    return p


def walk(rng, n, steps):
    """Runs of random length, up or down. The first two go over the end of the code, upwards and back."""
    size, p, path = 1 << n, (1 << n) - 2, [(1 << n) - 2]
    runs = [(1, size + 3), (-1, size + 5)] if steps >= 2 * size + 8 else [(1, 3), (-1, 5)]
    while len(path) <= steps:
        way, length = runs.pop(0) if runs else (rng.choice((-1, 1)), rng.randrange(1, 2 * size))
        for _ in range(length):
            p = (p + way) % size
            path.append(p)
    return path[: steps + 1]


def wave(path, n, state=STATE, start=0, shake=0.0, rng=None, pause=0.0, spoil=None):
    """The first position stands at `start`. `pause`: how often the shaft rests for a while."""
    path, ps, trace = list(path), start, []
    if spoil == "jump":                                    # one position is left out: two wires change at once
        at = next(k for k in range(len(path) // 2, len(path) - 1) if path[k - 1] != path[k + 1])
        del path[at]
    for k, p in enumerate(path):
        word = code(p)
        if spoil == "binary":
            word = p
        if spoil == "wire" and k >= len(path) // 2:
            word &= ~1                                     # a broken wire
        if not trace or word != trace[-1][1]:
            trace.append((round(ps), word))
        ps += state * (1 + (rng.uniform(-shake, shake) if shake else 0))
        if spoil == "short" and k == len(path) // 2:
            ps -= state * 0.5
        if pause and rng.random() < pause:
            ps += rng.uniform(1, 40) * state
    return trace


def read(trace, n):
    need(2 <= n <= 8, f"{n} wires")
    steps, count = [], 0
    for k, (ps, word) in enumerate(trace):
        need(0 <= word < 1 << n, f"a word of {word:b} on {n} wires")
        p = position(word)
        if k:
            moved = word ^ trace[k - 1][1]
            need(moved and moved & moved - 1 == 0, f"{bin(moved).count('1')} wires change at {ps}, a step changes one")
            way = (p - steps[-1].position) % (1 << n)
            need(way in (1, (1 << n) - 1), f"from {steps[-1].position} to {p} is no step")
            count += 1 if way == 1 else -1
            if k > 1:                                      # nobody knows when the first state began
                held = ps - trace[k - 1][0]
                need(held >= SHORTEST - 1, f"a state of {held / US:.3f} us, the shortest is {SHORTEST / US:.3f}")
        steps.append(Step(ps, p, count))
    return steps


def steady(trace, n, state):
    need(state >= STATE - 1, f"{state / US:.3f} us for a state is faster than 100 kHz")
    steps = read(trace, n)
    for a, b in zip(steps[1:], steps[2:]):
        part = (b.ps - a.ps) / state
        need(LEAST - 1e-6 <= part <= MOST + 1e-6, f"a state of {part * 90:.1f} degrees at {a.ps}, 90 with 30 more or less is allowed")
    return steps


def printed(trace, n):
    """A value is printed when it ends, so the last position is missing. n = 2 has no jumps either: read() saw to that."""
    steps = read(trace, n)
    return [str(s.position) for s in steps[:-1]], [str(s.count) for s in steps[:-1]]
