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


def trouble(kind, protocol, sent, rng):
    """A wire without one good frame, as edges_of() gives a wire: (time in ps, level) and the end.
    spikes  a quiet wire with six short pulses
    noise   four bursts as long as a frame, in which the wire moves at random
    cut     four frames whose sender falls silent before the last letter of the check sum begins"""
    tick, rest = drawn.tick_ps(protocol), protocol["idle"]
    letter = tick * protocol["ticks"] * protocol["cells"]
    size = 16 * protocol["words"] + protocol["crc_bits"] + 2
    edges, at = [], 4 * letter
    if kind == "spikes":
        for _ in range(6):
            edges += [(round(at), 1 - rest), (round(at + rng.uniform(0.5, 2) * tick), rest)]
            at += rng.uniform(1.2, 2) * size * letter
    elif kind == "noise":
        for _ in range(4):
            stop, level = at + size * letter, rest
            while at < stop:
                level = 1 - level
                edges.append((round(at), level))
                at += (0.3 + 3 * rng.expovariate(1)) * tick
            if level != rest:
                edges.append((round(at), rest))
            at += 4 * letter
    elif kind == "cut":
        at = 0
        for frame in sent:
            whole, _ = drawn.edges_of(protocol, drawn.cells_of(protocol, [frame], gap=0), rng)
            silent = (4 + rng.uniform(1.5, size - 2)) * letter
            kept = [(at + when, level) for when, level in whole if when < silent]
            if kept[-1][1] != rest:
                kept.append((round(at + silent), rest))
            edges += kept
            at += round(1.5 * size * letter)
    return edges, round(at)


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
        if case.get("trouble"):
            edges, end = trouble(case["trouble"], protocol, sent, rng)
        await chip.run(1)
        await Timer(40_000_000 + rng.randrange(2 * drawn.CLOCK_PS), "ps")   # the alphabet is loaded, at any moment of the clock
        sender = cocotb.start_soon(send(wires, edges))
        await Timer(end + 20_000_000, "ps")
        sender.cancel()
        records = await chip.read(DATA, RECORDS, FRAMES * (words + 2))
        out.append({"sent": sent, "spoiled": spoiled, "records": [records[k : k + words + 2] for k in range(0, len(records), words + 2)]})
    Path(f"{job}.out").write_text(json.dumps(out))
