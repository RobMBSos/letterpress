# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The sealed round: protocols that a public random number draws after this file was published.

drawn.py draws each protocol and judges it, and knows nothing of the chip. Here the chip gets the
drawing as an alphabet, says frames that drawn.py reads tick by tick, and hears frames that drawn.py
sends with its own clock and shaking edges, one of them damaged. Every result goes into the report,
also the bad ones. tools/sealed.sh runs it, docs/SEALED.md has the rules.

    SEALED   the seed, any text. The same seed always draws the same protocols.
    COUNT    how many protocols, 20 if not given.
"""

import json
import os
import random
from pathlib import Path

import cocotb
from cocotb.triggers import Timer
from cocotb.utils import get_sim_time

from chip import DATA
import alphabet
import drawn
import programs as p
from test import power_up

PIN = 8                                         # P8: its output is bit 2 of uo_out, its input bit 0 of `in`
SAID, HEARD = 3, 4                              # frames in each direction
RECORDS = 128                                   # where the hearing program writes, after the alphabet and the data

SAY = (
    p.BEGIN
    + """
        ldi r1 (BASE+64)&255
        ldih r1 (BASE+64)>>8
        ldi r3 FRAMES
        say 4           ; the wire takes its level of rest
frame:  crczero
        state 0
        say 2           ; start
        ldi r2 WORDS
more:   ld r0 r1 +
        puth r0
        spell 16 crc
        dbnz r2 more
        spell BITS sendcrc
        say 3           ; end
        say 4 4 4       ; rest
        dbnz r3 frame
        wait voice
        out r3
        halt
"""
)


def hear(words):
    """One read is always queued ahead of the one that is taken, so the program is written out for the
    number of words. Each frame leaves a record: its words, then 1 good, 2 a letter that is no letter,
    3 a wrong check sum, then the wear of the wire."""
    lines = [p.BEGIN, f"""
        ldi r1 (BASE+{RECORDS})&255
        ldih r1 (BASE+{RECORDS})>>8
        ldi r2 FRAMES
frame:  mov r3 r1
        crczero
        state 0
        hunt 4 0        ; the start letter, exactly
        read 16 crc"""]
    for _ in range(words - 1):
        lines.append("        read 16 crc\n        getl r0 pop\n        br bad fail\n        st r0 r3 +")
    lines.append(f"""
        read BITS crc
        getl r0 pop
        br bad fail
        st r0 r3 +
        read 1 raw      ; the end letter
        getl r0 pop     ; the check sum
        br bad fail
        br crcbad wrong
        getl r0 pop
        br bad fail
        bnl 3 fail
        ldi r0 1
        jmp done
wrong:  getl r0 pop
        ldi r0 3
        jmp done
fail:   abort
        ldi r0 2
done:   st r0 r1 {words}
        wear r0
        st r0 r1 {words + 1}
        addi r1 {words + 2}
        dbnz r2 frame
        out r2
        halt
""")
    return "\n".join(lines)


def voice(protocol):
    """The drawing as the 59 words of a voice. Letter 4 is the rest between frames, said and never heard.
    The first tick of every cell is left out of the comparison, and the last one too if three are left:
    an edge may fall there. With two ticks left in a cell, a letter heard one tick early cannot be told
    from the wire one cell earlier, and the ear may follow the wrong one."""
    cells, ticks = protocol["cells"], protocol["ticks"]
    wide = lambda pattern: "".join(c * ticks for c in pattern)
    letters = [(wide(protocol[name]), "x") for name in drawn.NAMES] + [(str(protocol["idle"]), "x")]
    length = cells * ticks
    mask = sum(1 << length - 1 - (c * ticks + t) for c in range(cells) for t in range(1, max(4, ticks - 1)))
    table = alphabet.PLAIN if protocol["code"] == "plain" else [(0, 0, 1, 1, 1), (1, 1, 0, 0, 1)]
    return alphabet.voice(
        length, letters, table, rate=protocol["rate"], most=max(0, alphabet.margin(letters[:4], length, mask)), msb=True,
        say=(PIN, 15), hear=(PIN, 15), poly=protocol["crc"] << 32 - protocol["crc_bits"], mask=mask | 0xFFFF0000, mute=(4,),
    )  # fmt: skip


class Wire:
    """Records one output of the chip as (ps, level)."""

    def __init__(self, signal, bit):
        self.signal, self.bit = signal, bit
        self.trace = [(get_sim_time("ps"), int(signal.value) >> bit & 1)]
        self.task = cocotb.start_soon(self.record())

    async def record(self):
        while True:
            await self.signal.value_change
            level = int(self.signal.value) >> self.bit & 1
            if level != self.trace[-1][1]:
                self.trace.append((get_sim_time("ps"), level))

    def stop(self):
        self.task.cancel()
        return self.trace


async def send(wires, edges):
    start = get_sim_time("ps")
    for at, level in edges:
        await Timer(max(1, start + at - get_sim_time("ps")), "ps")
        wires.value = 0x1E | level


async def one(dut, protocol, rng, taught=None):
    """Both directions of one protocol. Gives its line of the report.
    `taught` is what the chip is told, if that is not the protocol that is judged."""
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    wires = dut.__getattr__("in")
    wires.value = 0x1E | protocol["idle"]
    words = protocol["words"]
    names = {"BASE": 0, "WORDS": words, "BITS": protocol["crc_bits"]}
    out = [[rng.getrandbits(16) for _ in range(words)] for _ in range(SAID)]
    await chip.write(DATA, 0, voice(taught or protocol))
    await chip.write(DATA, 64, [word for frame in out for word in frame])

    # the chip says, drawn.py reads
    await chip.load(0, SAY, {**names, "FRAMES": SAID})
    wire = Wire(dut.uo_out, PIN - 6)
    await chip.run(1)
    try:
        await chip.receive(0)
    except AssertionError:                                               # a chip that never finishes has not passed
        pass
    said = drawn.read(protocol, wire.stop(), out)

    # drawn.py says, the chip hears. The second frame has one letter changed.
    back = [[rng.getrandbits(16) for _ in range(words)] for _ in range(HEARD)]
    spoil = (1, rng.randrange(1 << 16))
    edges, end = drawn.edges_of(protocol, drawn.cells_of(protocol, back, spoil=spoil), rng)
    await chip.run(0)
    await chip.load(0, hear(words), {**names, "FRAMES": HEARD})
    await chip.run(1)
    await Timer(40, "us")                                                # the program loads its alphabet first
    sender = cocotb.start_soon(send(wires, edges))
    await Timer(end + 20_000_000, "ps")
    done = (await chip.status())["out"] & 1
    sender.cancel()
    records = await chip.read(DATA, RECORDS, HEARD * (words + 2))
    records = [records[k : k + words + 2] for k in range(0, len(records), words + 2)]
    good = [n for n in range(HEARD) if n != spoil[0]]
    heard = sum(records[n][:words] == back[n] and records[n][words] == 1 for n in good)
    return {
        **{k: protocol[k] for k in ("cells", "ticks", "rate", "idle", "zero", "one", "start", "end", "code", "crc_bits", "crc", "words")},
        "kbps": round(drawn.bit_rate(protocol) / 1e3, 1), "offset_ppm": round(protocol["offset"] * 1e6),
        "said": said["frames"], "said_of": SAID, "ticks_read": said.get("ticks"), "wrong_ticks": said["wrong_ticks"], "edge_ps": said["edge_ps"],
        "heard": heard, "heard_of": len(good), "caught": int(records[spoil[0]][words] == 3), "finished": done,
        "wear": max(record[words + 1] for record in records), "answers": [record[words] for record in records], "spoiled": spoil[0],
    }  # fmt: skip


def passed(line):
    return (line["said"] == line["said_of"] and line["wrong_ticks"] == 0 and line["edge_ps"] <= 1.5 * drawn.CLOCK_PS
            and line["heard"] == line["heard_of"] and line["caught"] == 1 and line["finished"] == 1)


LIES = {
    "another polynomial": lambda q: {**q, "crc": q["crc"] ^ 2},
    "one cell of a letter": lambda q: {**q, "one": q["one"][:-1] + str(1 - int(q["one"][-1]))},
    "a clock 2 % fast": lambda q: {**q, "rate": round(q["rate"] * 1.02)},
    "the other code": lambda q: {**q, "code": "plain" if q["code"] == "change" else "change"},
}


@cocotb.test()
async def judge_of_the_round(dut):
    """The judge is judged first: a chip that was taught something slightly different must not pass."""
    rng = random.Random("the judge is judged")
    for number in range(int(os.environ.get("LIARS", "3"))):
        protocol = drawn.draw(rng)
        for name, lie in LIES.items():
            line = await one(dut, protocol, rng, lie(protocol))
            assert not passed(line), f"taught {name}, and it passed: {drawn.describe(protocol)} {line}"
            dut._log.info(f"taught {name}: said {line['said']} of {line['said_of']}, {line['wrong_ticks']} wrong ticks, "
                          f"heard {line['heard']} of {line['heard_of']}")


@cocotb.test()
async def sealed(dut):
    """Every drawn protocol, said and heard. The report keeps every line. The test fails if one does."""
    seed, count = os.environ.get("SEALED", "rehearsal"), int(os.environ.get("COUNT", "20"))
    rng = random.Random(seed)
    lines = []
    for number in range(count):
        protocol = drawn.draw(rng)
        line = await one(dut, protocol, rng)
        line["passed"] = passed(line)
        lines.append(line)
        dut._log.info(f"{number + 1:3} {'ok   ' if line['passed'] else 'WRONG'} {drawn.describe(protocol)}"
                      + ("" if line["passed"] else f" {line}"))
    good = sum(line["passed"] for line in lines)
    Path("sealed").mkdir(exist_ok=True)
    name = "".join(c if c.isalnum() else "-" for c in seed)[:40]
    Path(f"sealed/{name}.json").write_text(json.dumps({"seed": seed, "count": count, "passed": good, "protocols": lines}, indent=1))
    dut._log.info(f"sealed round '{seed}': {good} of {count} protocols said and heard")
    assert good == count
