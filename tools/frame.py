#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""One 10BASE-T frame for tools/five.sh: what to load into the chip, and the reading of its wires.

    python3 tools/frame.py make <seed> <folder>     the program, the drawings and a frame from the seed,
                                                    and a program that shows the turns of the threads
    python3 tools/frame.py check <folder>           reads the wires that web/five.mjs recorded

The check uses test/standards.py, which knows the standard and nothing about Letterpress, and the
check sequence comes from zlib. Nothing of the chip's own tools takes part in the reading.
"""
import json
import random
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLOCK_NS = 1e9 / 60e6
# A thread has its turn every fourth clock. This program shows on pin 10 in which turn it is, between
# words from the host and letters of its voice. Three more threads move one pin each and stop.
TURNS = """
        in r0
        pin 10 low
        say 2
        pin 10 high
        wait voice
        pin 10 low
        in r0
        putl r0
        say 2 2
        pin 10 high
        wait voice
        pin 10 low
        halt
"""


def make(seed, folder):
    sys.path.insert(0, str(ROOT / "tools"))
    import programs as p
    from asm import assemble

    rng = random.Random(f"frame {seed}")
    frame = bytes(rng.randrange(256) for _ in range(rng.choice([60, 64, 128])))
    code, labels = assemble(p.LOADER, 0)
    start = len(code)
    code += assemble(p.ETH_TX, start, {"teach": labels["teach"], "BASE": 0, "WORDS32": len(frame) // 4})[0]
    words = [int.from_bytes(frame[i : i + 2], "little") for i in range(0, len(frame), 2)]
    turns, labels = assemble(p.LOADER, 0)
    starts = [len(turns)]
    turns += assemble(p.BEGIN + TURNS, starts[0], {"teach": labels["teach"], "BASE": 0})[0]
    for pin in (11, 12, 13):
        starts.append(len(turns))
        turns += assemble(f"pin {pin} low\nhalt\n", starts[-1])[0]
    Path(folder).mkdir(parents=True, exist_ok=True)
    Path(folder, "frame.json").write_text(json.dumps(
        {"frame": frame.hex(), "program": code, "start": start, "data": [[0, p.ethernet(tx=(8, 9))], [64, words]],
         "turns": {"program": turns, "starts": starts}}))


def check(folder):
    sys.path.insert(0, str(ROOT / "test"))
    import standards

    frame = bytes.fromhex(json.loads(Path(folder, "frame.json").read_text())["frame"])
    pins = Path(folder, "frame.out").read_bytes()
    trace = []
    for clock, byte in enumerate(pins):
        level = {0b01: 1, 0b10: -1}.get(byte >> 2 & 3, 0)       # P8 is the positive wire, P9 the negative one
        if not trace or level != trace[-1][1]:
            trace.append((clock * CLOCK_NS, level))
    while trace[0][1] == 0:
        trace.pop(0)
    try:
        got = standards.ethernet_frame(trace)
    except standards.Wrong as wrong:
        return [f"   The reader of the standard refused the wires: {wrong}"], False
    same = got == frame
    return [f"   The chip sent a frame of {len(frame)} bytes from the seed with its 10BASE-T program: {len(trace) - 1:,} edges on two wires.",
            "   test/standards.py read them by the rules of IEEE 802.3: preamble, the edge in the middle of every bit, the rate, the start of idle.",
            f"   The frame it read is {'the one that was sent' if same else 'NOT the one that was sent'}, and its check sequence is the one zlib gives: "
            f"{int.from_bytes(zlib.crc32(got).to_bytes(4, 'little'), 'big'):08x}."], same


if __name__ == "__main__":
    if sys.argv[1] == "make":
        make(sys.argv[2], sys.argv[3])
    else:
        lines, same = check(sys.argv[2])
        print("\n".join(lines))
        sys.exit(0 if same else 1)
