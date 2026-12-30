# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""TI DRV8825 Rev. F, 7.6. Samples (ps, STEP | DIR << 1), including
the start and end of observation. Begin and end between pulses.
wave takes (direction bit, high ps, following low ps) for every step.
read returns (rise ps, signed position) pairs, including the last step.
"""

from standards import need

WIDTH = 1_900_000
PERIOD = 4_000_000
GUARD = 650_000


def wave(pulses, setup=GUARD, hold=GUARD):
    edges = [(0, 0)]
    t = max(WIDTH, setup + 1)
    for direction, high, low in pulses:
        need(direction in (0, 1), "expected a direction bit")
        d = direction << 1
        if d != edges[-1][1]:
            edges.append((t - setup, d))
        edges.extend([(t, d | 1), (t + high, d)])
        t += high + low
    # Return DIR to zero after the last step if high. For tests of
    # minimum hold time the change can fall inside the last high pulse.
    if edges[-1][1]:
        change = edges[-2][0] + hold
        fall = edges.pop()[0]
        if change < fall:
            edges.append((change, 1))
        if change > fall:
            edges.append((fall, 2))
        edges.append((max(change, fall), 0))
        t = max(t, change + 1)
    return edges + [(t, 0)]


def read(edges):
    need(edges and edges[0][1] in (0, 2), "expected STEP low")
    step_time = dir_time = edges[0][0]
    position = 0
    steps = []
    for (prev, before), (t, pins) in zip(edges, edges[1:]):
        need(t > prev and 0 <= pins < 4, "bad driver sample")
        if (before ^ pins) & 2:
            need(not steps or t - steps[-1][0] >= GUARD, "DIR hold")
            dir_time = t
        if (before ^ pins) & 1:
            need(t - step_time >= WIDTH, f"STEP {before & 1} too short at {t} ps")
            step_time = t
            if pins & 1:
                need(t - dir_time >= GUARD, "DIR setup")
                need(not steps or t - steps[-1][0] >= PERIOD, "STEP over 250 kHz")
                position += 1 if pins & 2 else -1
                steps.append((t, position))
    need(steps and not edges[-1][1] & 1, "missing or incomplete STEP")
    return steps


def device(edges):
    """Ideal enabled indexer, from position zero. No mechanical model."""
    return read(edges)[-1][1]
