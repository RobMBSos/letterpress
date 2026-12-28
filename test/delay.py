#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Copies the cell models of the PDK and gives every flip-flop and latch a delay of 0.1 ns.

    python3 delay.py <cell file of the PDK> <copy>

The models have no delay, so the data of a flip-flop can change in the same instant as its clock.
Then the order of events in the simulator decides which bit it takes. With the delay the old bit
is still there when the clock arrives. All other gates stay as they are.

The copy is only written if every cell that stores something got its delay.
"""
import re
import sys
from pathlib import Path

DELAY = "#0.1"              # in the time unit of the file, which is 1 ns
TIMESCALE = "1ns/10ps"
MODULE = re.compile(r"^\s*module\s+(\w+).*?\bendmodule\b", re.S | re.M)
# A cell stores a bit if its name says so, as in test.py, or if its model has a register.
STORES = re.compile(r"\A\s*module\s+\w+_(?:s?df|dl[hl])|\breg\b")
# The primitive that holds the bit: ihp_dff_r (out, ...); or ihp_latch (out, ...);
PRIMITIVE = re.compile(r"^(\s*ihp_(?:dff|latch)\w*)(\s*\()", re.M)


def delayed(text):
    """The text with the delays, and how many cells have one."""
    scales = {scale.strip() for scale in re.findall(r"`timescale(.*)", text)}
    if scales != {TIMESCALE}:
        sys.exit(f"delay.py: the time scale is {sorted(scales)}, not {TIMESCALE}")
    seen, cells = 0, 0

    def cell(match):
        nonlocal seen, cells
        body, count = PRIMITIVE.subn(rf"\1 {DELAY}\2", match[0])
        if count != bool(STORES.search(body)):
            sys.exit(f"delay.py: {match[1]} is not the model of a cell that we know, {count} delays set")
        seen, cells = seen + 1, cells + count
        return body

    text = MODULE.sub(cell, text)
    if not cells:
        sys.exit("delay.py: no flip-flop or latch found")
    holders = re.findall(r"(?<!primitive )\bihp_(?:dff|latch)", text)
    if seen != len(re.findall(r"\bendmodule\b", text)) or cells != len(holders):
        sys.exit("delay.py: a part of the file could not be read")
    return text, cells


if __name__ == "__main__":
    source, copy = map(Path, sys.argv[1:])
    text, cells = delayed(source.read_text())
    if not copy.exists() or copy.read_text() != text:       # a new file would compile everything again
        copy.write_text(text)
    print(f"{cells} cells of {source.name} store a bit, each now has a delay of {DELAY[1:]} ns")
