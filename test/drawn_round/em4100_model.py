# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""EM4100 Manchester, EM Microelectronic pp. 2, 4-5, fig. 6.

(time in ps, switch off), beginning at the first header bit and ending
with a sample at the boundary after the last stop. Both endpoints matter.
For a demodulator of opposite polarity, set invert=True.
"""

from standards import need


def half_period(field, divider):
    need(100_000 <= field <= 150_000, "field outside 100..150 kHz")
    need(divider in (32, 64), "expected Manchester A5 or A6")
    return 1e12 * divider / (2 * field)


def word(tag):
    need(0 <= tag < 1 << 40, "expected a 40-bit tag")
    bits = "1" * 9
    columns = 0
    for shift in range(36, -1, -4):
        nibble = tag >> shift & 15
        columns ^= nibble
        row = f"{nibble:04b}"
        bits += row + str(row.count("1") % 2)
    return bits + f"{columns:04b}0"


def wave(tag, repeats=2, field=125_000, divider=64, invert=False):
    need(repeats >= 1, "empty tag stream")
    half = half_period(field, divider)
    edges = []
    for i, bit in enumerate(word(tag) * repeats):
        for j in (0, 1):
            level = int(bit) ^ j ^ invert
            if not edges or edges[-1][1] != level:
                edges.append((round((2 * i + j) * half), level))
    return edges + [(round(128 * repeats * half), level)]


def read(edges, field=125_000, divider=64, invert=False):
    half = half_period(field, divider)
    need(len(edges) >= 2, "missing tag")
    levels = []
    origin = edges[0][0]
    for (t, value), (end, _) in zip(edges, edges[1:]):
        n = round((end - t) / half)
        need(value in (0, 1) and n in (1, 2), f"bad Manchester run at {t} ps")
        levels.extend([value ^ invert] * n)
        # Compare absolute times so rounding to whole ps cannot add up.
        need(end - origin == round(len(levels) * half), f"off field clock at {end} ps")
    need(len(levels) % 128 == 0, "cut tag")
    need(edges[-1][1] == edges[-2][1], "unexpected edge at tag boundary")
    tags = []
    for i in range(0, len(levels), 128):
        frame = levels[i:i + 128]
        bits = frame[::2]
        need(all(a != b for a, b in zip(bits, frame[1::2])), "missing mid-bit transition")
        need(bits[:9] == [1] * 9, "bad header")
        need(bits[-1] == 0, "bad stop bit")
        rows = [bits[j:j + 5] for j in range(9, 59, 5)]
        for j, row in enumerate(rows):
            need(sum(row) % 2 == 0, f"row parity {j}")
        for j in range(4):
            need(sum(row[j] for row in rows) % 2 == bits[59 + j], f"column parity {j}")
        tags.append(int("".join(str(b) for row in rows for b in row[:4]), 2))
        need(tags[-1] == tags[0], "tag changed while powered")
    return tags


def device(edges, **settings):
    """Reader observing a powered tag for at least one repetition."""
    tags = read(edges, **settings)
    need(len(tags) >= 2, "no repeat")
    return tags[0]
