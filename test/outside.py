#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Judges that are not ours: the protocol decoders of the sigrok project read the wires of the chip.

A test run with TAPES=yes leaves tapes in test/tapes: what the wires of the chip did at every
clock, and what the test asked the chip to say (tape.py). This script gives each tape to
sigrok-cli and compares, line by line, what the decoder read with what was asked. Nothing of
Letterpress takes part in the reading. tools/judge.sh runs both steps.

    python3 test/outside.py [-v] [folder with tapes]        -v prints every line that was read
"""

import json
import re
import subprocess
import sys
from pathlib import Path

RATE = 60_000_000
CHANNELS = 24


def read(tape, judge):
    """What the decoders of one judge read from a tape, one line for each thing they name."""
    stack = ",".join(":".join([name, *(f"{k}={v}" for k, v in settings.items())]) for name, settings in judge["stack"])
    command = ["sigrok-cli", "-I", f"binary:numchannels={CHANNELS}:samplerate={RATE}", "-i", str(tape), "-P", stack, "-A", judge["show"]]
    out = subprocess.run(command, capture_output=True, text=True, timeout=1200)
    return [line.split(": ", 1)[1] for line in out.stdout.splitlines() if re.match(r"[a-z0-9_]+-\d+: ", line)]


def main():
    places = [a for a in sys.argv[1:] if a != "-v"]
    folder = Path(places[0] if places else Path(__file__).parent / "tapes")
    notes = sorted(folder.glob("*.json"), key=lambda p: int(p.stem))
    if not notes:
        sys.exit(f"no tapes in {folder}: run the tests with TAPES=yes first")
    wrong, count, by_decoder = 0, 0, {}
    for note in notes:
        record = json.loads(note.read_text())
        for judge in record["judges"]:
            name = "+".join(decoder for decoder, _ in judge["stack"])
            got, want = read(note.with_suffix(".bin"), judge), judge["expect"]
            count += 1
            # A judge that was asked nothing proves nothing. A line asked as null may be anything.
            # After a last line "..." the decoder may read more, and that is not compared.
            more = want[-1:] == ["..."]
            want = want[:-1] if more else want
            size = len(got) >= len(want) if more else len(got) == len(want)
            good = bool(want) and size and all(b is None or a == b for a, b in zip(got, want))
            passed, total = by_decoder.get(name, (0, 0))
            by_decoder[name] = (passed + good, total + 1)
            print(f"{'ok   ' if good else 'WRONG'} tape {note.stem:>3} {record['test']:<22} {name:<28} {len(want):>4} lines")
            if "-v" in sys.argv:
                print("      " + " | ".join(got))
            if not good:
                wrong += 1
                first = next((i for i, (a, b) in enumerate(zip(got, want)) if b is not None and a != b), min(len(got), len(want)))
                print(f"      line {first}: the decoder read {got[first:first + 4]}, asked was {want[first:first + 4]} ({len(got)} lines read)")
    print()
    for name, (passed, total) in sorted(by_decoder.items()):
        print(f"{name:<28} {passed} of {total}")
    print(f"{count - wrong} of {count} readings by sigrok decoders agree with what the tests asked, on {len(notes)} tapes")
    sys.exit(1 if wrong else 0)


if __name__ == "__main__":
    main()
