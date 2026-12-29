# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""DShot600, one ordinary (non-inverted) frame to a logic-level ESC input.
wave(value, telemetry=False, ppm=0, jitter=lambda: 0, spoil=False) -> edges.
read(edges) -> (11-bit value, telemetry bool). Idle low, first rise to last fall.
All times in ps. Positive ppm means faster. jitter() adds ps to each edge.
"""

from standards import Wrong, need, number

# Public description, no formal standard: Chris Landa, "DSHOT - the missing
# Handbook", Frame Structure (600 row) and Calculating the CRC.
# https://brushlesswhoop.com/dshot-and-bidirectional-dshot/
BIT = 1e12 / 600_000
HIGH = (625_000, 1_250_000)
# No published tolerance there. Test each width and period within 5 percent.
LIMIT = 0.05


def wave(value, telemetry=False, ppm=0, jitter=lambda: 0, spoil=False):
    need(0 <= value < 2048 and telemetry in (0, 1), "bad DShot command")
    data = value << 1 | telemetry
    check = (data ^ data >> 4 ^ data >> 8) & 15
    scale = 1 + ppm / 1e6
    edges = []
    for k, bit in enumerate(number(data << 4 | check ^ spoil, 16)):
        edges.append((round(k * BIT / scale + (jitter() if k else 0)), 1))
        edges.append((round((k * BIT + HIGH[bit]) / scale + jitter()), 0))
    return edges


def read(edges):
    if edges and edges[0][1] == 0:
        edges = edges[1:]
    need(len(edges) == 32, "DShot needs 16 pulses")
    word = 0
    for i in range(0, 32, 2):
        (rise, a), (fall, b) = edges[i:i + 2]
        need((a, b) == (1, 0), "missing rise or fall")
        width = fall - rise
        # A pair of rounded timestamps can change a width by up to one ps.
        bits = [k for k, high in enumerate(HIGH) if abs(width - high) <= LIMIT * high + 1]
        need(len(bits) == 1, f"high for {width} ps in bit {i // 2}")
        word = word << 1 | bits[0]
        if i < 30:
            period = edges[i + 2][0] - rise
            need(abs(period - BIT) <= LIMIT * BIT + 1, f"bit lasts {period} ps")
    for column in range(4):
        need(sum(word >> k & 1 for k in range(column, 16, 4)) % 2 == 0, "wrong DShot check sum")
    return word >> 5, bool(word & 16)
