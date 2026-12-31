# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The other half of point 5 of bench_together.py: the readings of the wires of a program with a mistake. The decoders of sigrok
have to disagree with what was asked, where the note says so. bench_sigrok.py has read the other wires of the same tapes."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_sigrok  # noqa: E402

if __name__ == "__main__":
    folder, wrong = Path(sys.argv[1]), 0
    bench_sigrok.outside.RATE, bench_sigrok.outside.CHANNELS = int(folder.name), 32
    for note in sorted(folder.glob("refuse/*.json")):
        whole = json.loads(note.read_text())
        for judge in whole["judges"]:
            got, want = bench_sigrok.shown(folder / f"{note.stem}.bin", judge), judge["expect"]
            refused = got != want
            first = next((k for k, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
            wrong += whole["must"] and not refused
            print(f"tape {note.stem}, {judge['stack'][-1][0]} with a mistake: {'refused' if refused else 'not refused'}"
                  f"{', and it has to be: WRONG' if whole['must'] and not refused else ''}. Line {first}: read {got[first : first + 2]}, asked {want[first : first + 2]}")
    sys.exit(1 if wrong else 0)
