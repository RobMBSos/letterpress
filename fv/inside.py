# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Writes the files that the proofs read into build/fv. The design in src/ stays as it is.

voice.sv  src/voice.sv with the properties of voice_proof.sv before its last line.
core.sv   src/core.sv with the properties of core_proof.sv. Its four voices become free inputs,
          so the proof holds for anything that a voice may answer.
core_broken.sv  The same with one planted fault, to see that the proof notices it.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build/fv"


def swap(text, old, new):
    """Every place is found exactly once, or the design has changed and the proof has to be read again."""
    if text.count(old) != 1:
        raise SystemExit(f"fv/inside.py: expected once, found {text.count(old)} times: {old!r}")
    return text.replace(old, new)


def inside(design, proof):
    head, tail = (ROOT / design).read_text().rsplit("endmodule", 1)
    return head + (ROOT / proof).read_text() + "endmodule" + tail


OUT.mkdir(parents=True, exist_ok=True)
(OUT / "voice.sv").write_text(inside("src/voice.sv", "fv/voice_proof.sv"))
core = inside("src/core.sv", "fv/core_proof.sv")
core = swap(core, "    output reg  [13:0] pin_oe\n);", """    output reg  [13:0] pin_oe,
    input  wire [387:0] free,
    output wire [`VIEW-1:0] view,
    output wire [3:0]  shared,
    output wire [1:0]  turn
);""")
core = swap(core, "      voice v (\n", "      voice_free v (\n          .free(free[g*97+:97]),\n")
(OUT / "core.sv").write_text(core)
(OUT / "core_broken.sv").write_text(swap(core, "r[{slot, load_r[slot]}] <= d_rdata;", "r[{2'd0, load_r[slot]}] <= d_rdata;"))
