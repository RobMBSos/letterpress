# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Classic NEC. wave(address=0, command=0, repeat=False, carrier=False, ppm=0,
jitter=lambda: 0, spoil=False) -> edges. read(edges, carrier=False) ->
(address, command) or None for one repeat. First mark to end of last mark.
False: active-low demodulator output. True: active-high 38 kHz to an LED driver.
All times in ps. Positive ppm means faster. jitter() adds ps to each edge.
"""

from standards import Wrong, bits_of, bytes_of, need

# Public description in place of a standard: SB-Projects, NEC Protocol,
# "Modulation" and "Protocol", https://www.sbprojects.net/knowledge/ir/nec.php
# 9 ms mark, 4.5 ms space (2.25 for repeat), 1.125 or 2.25 ms per bit.
# Use half a short bit for the approximately 560 us bursts. One code per
# capture. The 110 ms start-to-start interval is outside this check.
UNIT = 562_500_000
CYCLE = 1e12 / 38_000
# Bench limits, not specified by NEC: 15% for the envelope, 5% per carrier
# period, duty 20 to 40% around the recommended 1/4 to 1/3.
ENVELOPE = 0.15
CLOCK = 0.05


def wave(address=0, command=0, repeat=False, carrier=False, ppm=0, jitter=lambda: 0, spoil=False):
    data = [address, address ^ 255, command, command ^ 255 ^ spoil]
    marks = [(0, 16)]
    at = 20 if repeat else 24
    if not repeat:
        for bit in bits_of(data):
            marks.append((at, 1))
            at += 4 if bit else 2
    marks.append((at, 1))
    edges = []

    def edge(t, level):
        edges.append((round(t / (1 + ppm / 1e6) + (jitter() if t else 0)), level))

    for start, width in marks:
        if carrier:
            for n in range(round(width * UNIT / CYCLE)):
                edge(start * UNIT + n * CYCLE, 1)
                edge(start * UNIT + (n + 1 / 3) * CYCLE, 0)
        else:
            edge(start * UNIT, 0)
            edge((start + width) * UNIT, 1)
    return edges


def bursts(edges, carrier):
    """Measure whole bursts, including the low tail of the last carrier cycle."""
    if edges and edges[0][1] == 1 - carrier:
        edges = edges[1:]
    need(edges and len(edges) % 2 == 0, "missing NEC burst or trailing edge")
    pulses = []
    for (a, on), (b, off) in zip(edges[::2], edges[1::2]):
        need((on, off) == (carrier, 1 - carrier) and b > a, "bad NEC pulse")
        need(not pulses or a > pulses[-1][1], "NEC pulses overlap")
        pulses.append((a, b))
    if not carrier:
        return pulses
    result = []
    start = pulses[0][0]
    for k, (a, b) in enumerate(pulses):
        period = pulses[k + 1][0] - a if k + 1 < len(pulses) else None
        if period is None or period > 2 * CYCLE:
            need(k and pulses[k - 1][0] >= start, "isolated carrier pulse")
            period = a - pulses[k - 1][0]
            result.append((start, a + period))
            if k + 1 < len(pulses):
                start = pulses[k + 1][0]
        need(abs(period - CYCLE) <= CLOCK * CYCLE + 1, "wrong NEC carrier frequency")
        need(0.20 * period - 1 <= b - a <= 0.40 * period + 1, "wrong NEC carrier duty")
    return result


def read(edges, carrier=False):
    marks = bursts(edges, carrier)
    need(len(marks) in (2, 34), "expected a repeat or 32 NEC bits and a stop")

    def near(width, units):
        return abs(width - units * UNIT) <= ENVELOPE * units * UNIT + 1

    for k, (a, b) in enumerate(marks):
        need(near(b - a, 1 if k else 16), f"wrong NEC mark {k}")
    repeat = len(marks) == 2
    need(near(marks[1][0] - marks[0][1], 4 if repeat else 8), "wrong leader space")
    if repeat:
        return None
    bits = []
    for (a, b), (c, _) in zip(marks[1:], marks[2:]):
        bit = int(near(c - b, 3))
        need(near(c - b, 1 + 2 * bit) and near(c - a, 2 + 2 * bit), "wrong NEC bit time")
        bits.append(bit)
    address, inv_a, command, inv_c = bytes_of(bits)
    need(address ^ inv_a == 255, "wrong NEC address complement")
    need(command ^ inv_c == 255, "wrong NEC command complement")
    return address, command
