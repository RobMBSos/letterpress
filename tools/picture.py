#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The picture of a wire: how long it stays high and low, from what the recorder program kept.

The chip records, this file counts. It needs a wire whose shortest stay is one bit, as an
alternating pattern or any data with single bits in it. Longer stays are used for the bit time only.

    samples = picture.samples(words)            the words of data memory, as the host read them
    picture.read(samples)                       bit time, jitter and the difference between high and low
"""

from math import sqrt

CLOCK_NS = 1e3 / 60


def samples(words):
    """Bit 0 of the first word is the first sample."""
    return [word >> k & 1 for word in words for k in range(16)]


def runs(record):
    """(level, samples) for every whole stay of the wire. The first and the last are cut off, so they go."""
    out, last, since = [], record[0], 0
    for k, level in enumerate(record):
        if level != last:
            out.append((last, k - since))
            last, since = level, k
    return out[1:]


def read(record, sample_ns=2 * CLOCK_NS):
    """What a record says about the wire. Times in nanoseconds. sample_ns is the time between two samples.

    bit       the time of one bit: the span from the first edge to the last, over the bits in it.
              The error of a single edge does not add up, so it gets better with a longer record.
    high, low the mean stay at each level, of the stays of one bit.
    jitter    how much one edge moves, RMS, as a pair: (if the clock of the wire drifts against ours,
              if it is locked to ours). A sampler adds an error of up to one sample to every edge. With
              drift that error is spread evenly and its known size is taken away. Without drift it is
              the same every time and adds nothing. The truth lies between the two numbers.
    """
    stays = runs(record)
    if len(stays) < 8:
        raise ValueError("the record has fewer than eight whole stays")
    shortest = min(n for _, n in stays)
    ones = [(level, n) for level, n in stays if n < 1.5 * shortest]
    unit = sum(n for _, n in ones) / len(ones)
    bit = sum(n for _, n in stays) / sum(max(1, round(n / unit)) for _, n in stays)
    out = {"bit": bit * sample_ns, "stays": len(stays), "single": len(ones)}
    for name, level in (("high", 1), ("low", 0)):
        mine = [n for which, n in ones if which == level]
        out[name] = sum(mine) / len(mine) * sample_ns if mine else None
    # The stays of each level are judged apart, so a wire that is longer high than low does not count as jitter.
    spread, count = 0.0, 0
    for level in (0, 1):
        mine = [n for which, n in ones if which == level]
        if len(mine) > 1:
            mean = sum(mine) / len(mine)
            spread += sum((n - mean) ** 2 for n in mine)
            count += len(mine) - 1
    variance = spread / count if count else 0.0
    # A stay has two edges, so the movement of one edge is the spread of a stay over the root of two.
    out["jitter"] = (sqrt(max(variance - 1 / 6, 0) / 2) * sample_ns, sqrt(variance / 2) * sample_ns)
    return out
