#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Draws the alphabets of the example programs into docs/alphabets.svg.

The drawings are read back from the 59 words that the chip gets, not from the source text.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import programs as p  # noqa: E402

TICK, HIGH, GAP, ROW = 9, 16, 22, 74
SETS = [
    ("UART, 8 ticks per bit", p.uart(115200), ["0", "1"], 1),
    ("10BASE-T, 6 ticks per bit of 100 ns", p.ethernet(), ["0", "1", "idle", "release"], 2),
    ("USB low speed, 10 ticks per bit", p.usb_low_speed(0, 1), ["K", "J", "SE0", "release"], 2),
    ("I2C controller, 8 ticks per bit (SCL above, SDA below)", p.i2c_controller(2, 3),
     ["0", "1", "START", "STOP", "again"], 2),
    ("SPI controller, mode 0 (SCK above, MOSI below)", p.spi_controller(0, 8, 9, 10, 1e6), ["0", "1", "rest"], 2),
]  # fmt: skip


def wire(words, index, side, length):
    value = words[4 * index + 2 * side] | words[4 * index + 2 * side + 1] << 16
    return [value >> 2 * (length - 1 - k) & 3 for k in range(length)]


def trace(codes, x, y):
    """One wire: a line for low and high, a dashed middle for released, dots where time waits."""
    out, path, last = [], "", None
    for k, code in enumerate(codes):
        left, right = x + k * TICK, x + (k + 1) * TICK
        if code < 2:
            level = y if code else y + HIGH
            path += f"{'L' if last is not None else 'M'}{left} {level}L{right} {level}"
            last = level
        else:
            last = None
            out.append(f'<path class="{"w" if code == 3 else "x"}" d="M{left} {y + HIGH / 2}H{right}"/>')
    return (f'<path class="d" d="{path}"/>' if path else "") + "".join(out)


def main():
    parts, y, width = [], 30, 0
    for title, words, names, wires in SETS:
        length = (words[49] & 15) + 1
        parts.append(f'<text class="t" x="16" y="{y}">{title}</text>')
        x = 16
        for index, name in enumerate(names):
            parts.append(f'<text x="{x}" y="{y + 20}">{name}</text>')
            for side in range(wires):
                parts.append(trace(wire(words, index, side, length), x, y + 28 + side * (HIGH + 8)))
            x += length * TICK + GAP
        width = max(width, x)
        y += ROW + 24 * (wires - 1) + 8
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {y}" width="{width}" height="{y}" '
        'role="img" aria-label="The letters of five protocols as two wires over time">'
        "<style>text{font:12px sans-serif;fill:#444}.t{font-weight:600;fill:#111}"
        "path{fill:none;stroke-width:2}.d{stroke:#1a4fd0}.x{stroke:#999;stroke-dasharray:2 3}"
        ".w{stroke:#c2410c;stroke-dasharray:1 2}</style>"
        f'<rect width="{width}" height="{y}" fill="#fff"/>' + "".join(parts) + "</svg>\n"
    )
    (Path(__file__).resolve().parent.parent / "docs" / "alphabets.svg").write_text(svg)


if __name__ == "__main__":
    main()
