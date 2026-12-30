# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The chip records real signals and their relatives, and the ear names them. named.py has the signals and the judge,
unknown_chip.py the recordings. tools/named.sh runs it, with the seed in ../build/named/job.json."""

import json
import random

import cocotb

import named as n
import unknown as u
from test import power_up
from unknown_chip import listen

FOLDER = u.ROOT / "build" / "named"


@cocotb.test()
async def named(dut):
    seed = json.loads((FOLDER / "job.json").read_text())["seed"]
    lines = []
    for number, kind in enumerate(n.CHIP):
        rng = random.Random(f"{seed} {number}, {kind}")
        line, truth, log, _ = n.signal(kind, rng)
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        ear = n.Ear()
        try:
            _, fault = await listen(dut, chip, ear, line, rng)
            # the log holds everything that was on the wire up to now, also between two recordings
            lines.append(n.judge(kind, truth, None if fault else ear.name(), fault, n.Counter(what for _, _, what in log), ear))
        finally:
            ear.close()
        for row in n.tell(lines[-1]).split("\n"):
            dut._log.info(f"named: {row}")
    (FOLDER / "report.json").write_text(json.dumps({"seed": seed, "signals": lines}, indent=1))
    for row in n.table(lines):
        dut._log.info(f"named: {row}")
    assert not any(line["verdict"] == n.WRONG for line in lines)
