# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Lets the chip hear frames of drawn line codes on bad wires. tools/relay.py runs it and counts.

JOB names a file with the protocols, the words of their alphabets and the program words, all made before
the simulator starts. The records of the chip go to JOB.out as they are: nothing is judged here."""

import json
import os
import random
from pathlib import Path

import cocotb
from cocotb.triggers import Timer

from chip import CONTROL, DATA, PROGRAM
import drawn
from sealed import send
from test import power_up

HEARD, RECORDS, FRAMES = 4, 128, 32             # frames that are sent, where the records begin, how many fit


@cocotb.test()
async def hearing(dut):
    job = Path(os.environ["JOB"])
    out = []
    for case in json.loads(job.read_text()):
        protocol, words = case["protocol"], case["protocol"]["words"]
        rng = random.Random(case["seed"])
        chip, _ = await power_up(dut)
        dut.peer_rst_n.value = 0
        wires = dut.__getattr__("in")
        wires.value = 0x1E | protocol["idle"]
        # No record of the protocol before may be taken for one of this protocol.
        await chip.write(DATA, RECORDS, [0] * (FRAMES * (words + 2)))
        await chip.write(DATA, 0, case["alphabet"])
        await chip.write(PROGRAM, 0, case["program"])
        await chip.write(CONTROL, 4, [case["start"]])
        sent = [[rng.getrandbits(16) for _ in range(words)] for _ in range(HEARD)]
        spoiled = rng.randrange(HEARD)
        edges, end = drawn.edges_of(protocol, drawn.cells_of(protocol, sent, spoil=(spoiled, rng.randrange(1 << 16))), rng)
        await chip.run(1)
        await Timer(40_000_000 + rng.randrange(2 * drawn.CLOCK_PS), "ps")   # the alphabet is loaded, at any moment of the clock
        sender = cocotb.start_soon(send(wires, edges))
        await Timer(end + 20_000_000, "ps")
        sender.cancel()
        records = await chip.read(DATA, RECORDS, FRAMES * (words + 2))
        out.append({"sent": sent, "spoiled": spoiled, "records": [records[k : k + words + 2] for k in range(0, len(records), words + 2)]})
    Path(f"{job}.out").write_text(json.dumps(out))
