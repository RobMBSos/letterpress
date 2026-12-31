# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Gives the tapes of a bench of the core round to the decoders of sigrok, with test/outside.py. `python3 bench_sigrok.py
folder`, the folder is named after its samples a second. The decoder of flash memories also names every single byte: only the
lines that spi_model.printed knows are compared."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import outside  # noqa: E402
import spi_model  # noqa: E402

read = outside.read


def shown(tape, judge):
    lines = read(tape, judge)
    return spi_model.shown(lines) if judge["show"].startswith("spiflash") else lines


if __name__ == "__main__":
    outside.RATE, outside.CHANNELS, outside.read = int(Path(sys.argv[1]).name), 32, shown
    outside.main()
