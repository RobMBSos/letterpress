# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The blind judge with the chip: it hears a wire that nobody described, and then speaks its code.

unknown.py has the far end, the ear and the comparison, and knows nothing of the chip. Here the chip runs the
recorder program for every recording that the ear asks for. The answer becomes an alphabet, and with the two
programs of the sealed round the chip says three frames of new data, which the far end reads on its own clock,
and hears four new ones, one of them damaged. tools/unknown.sh runs it. ../build/unknown/job.json has the seed
and the number of protocols, and the report goes to the same folder."""

import json
import random
from pathlib import Path

import cocotb
from cocotb.triggers import Timer
from cocotb.utils import get_sim_time

from chip import DATA
import drawn
import taught
import unknown as u
from sealed import PIN, RECORDS, SAY, Wire, hear, voice
from test import power_up

FOLDER = Path(__file__).resolve().parent.parent / "build" / "unknown"
SAID, HEARD, PAIRS = 3, 4, u.WORDS // 2
CHIP = "the drawing is right, the CHIP FAILED"


async def move(wires, edges):
    """Drives P8 with edges that are given as (ps from now, level)."""
    start = get_sim_time("ps")
    for at, level in edges:
        await Timer(max(1, start + at - get_sim_time("ps")), "ps")
        wires.value = 0x1E | level


async def listen(dut, chip, ear, line, rng):
    """The chip records what the ear asks for, while the wire goes on. Gives the answer and the fault."""
    wires, loaded, before = dut.__getattr__("in"), False, None
    wires.value = 0x1E | line.level
    far = cocotb.start_soon(move(wires, line.moves()))
    try:
        while (clocks := ear.wants()) is not None:
            await chip.run(0)
            if clocks != before:
                await chip.write(DATA, 0, taught.recorder(PIN, clocks))
                before = clocks
            if not loaded:
                await chip.load(0, taught.RECORDER, {"BASE": 0, "WORDS": PAIRS})
                loaded = True
            await Timer(rng.randrange(20_000_000) + 1, "ps")
            await chip.run(1)
            await Timer((16 * u.WORDS * clocks + 2000) * u.CLOCK, "ps")
            assert await chip.receive(0) == 64 + u.WORDS, "the record is not full"
            ear.hear(clocks, await chip.read(DATA, 64, u.WORDS))
        return ear.answer(), None
    except u.Fault as fault:
        return None, f"FAULT of the ear, {fault}"
    finally:
        far.cancel()
        wires.value = 0x1E | line.level
        await chip.run(0)


async def speak(dut, chip, answer, protocol, rng):
    """The chip knows only the answer, the far end only the protocol. Both directions, with new data."""
    wires, words = dut.__getattr__("in"), answer["words"]
    wires.value = 0x1E | protocol["idle"]
    names = {"BASE": 0, "WORDS": words, "BITS": answer["crc_bits"]}
    out = u.telling(answer, rng, SAID)
    await chip.write(DATA, 0, voice(answer))
    await chip.write(DATA, 64, [word for frame in out for word in frame])
    await chip.load(0, SAY, {**names, "FRAMES": SAID})
    recorder = Wire(dut.uo_out, PIN - 6)
    await chip.run(1)
    try:
        await chip.receive(0)
    except AssertionError:                                              # a chip that never finishes has not passed
        pass
    trace = recorder.stop()
    while len(trace) > 1 and trace[0][1] != protocol["idle"]:           # the wire was released before the chip took it
        trace.pop(0)
    said = u.read(protocol, trace, SAID)
    await chip.run(0)

    spoiled = rng.randrange(HEARD)
    back = u.telling(protocol, rng, HEARD, but=spoiled)
    edges, end = u.message(protocol, rng, back, spoiled, rng.randrange(1 << 16))
    await chip.write(DATA, RECORDS, [0] * (HEARD * (words + 2)))        # nothing old may be taken for a record
    await chip.load(0, hear(words), {**names, "FRAMES": HEARD})
    await chip.run(1)
    await Timer(40_000_000 + rng.randrange(1_000_000), "ps")            # the program loads its alphabet first
    far = cocotb.start_soon(move(wires, [(at + 1_000_000, level) for at, level in edges]))
    await Timer(end + 21_000_000, "ps")
    far.cancel()
    finished = (await chip.status())["out"] & 1
    if finished:
        await chip.receive(0)                                           # or the next program would seem to be done at once
    records = await chip.read(DATA, RECORDS, HEARD * (words + 2))
    records = [records[k : k + words + 2] for k in range(0, len(records), words + 2)]
    await chip.run(0)
    good = [n for n in range(HEARD) if n != spoiled]
    return {
        "said": sum(not isinstance(frame, str) for frame in said[:SAID]), "said_of": SAID,
        "far_end": [frame if isinstance(frame, str) else "accepted" for frame in said],
        "heard": sum(records[n][words] == 1 and records[n][:words] == u.meaning(answer, protocol, back[n]) for n in good),
        "heard_of": len(good), "refused": int(records[spoiled][words] in (2, 3)), "finished": finished,
        "answers": [record[words] for record in records], "spoiled": spoiled,
    }  # fmt: skip


LETTER, SUM = ("is not as drawn", "goes on after its end", "more frames"), ("wrong check sum",)
REASONS = {name: LETTER for name in u.LIES} | {"another polynomial": SUM, "zero and one exchanged": SUM, "the other code": SUM}


def passed(line):
    return line["said"] == line["said_of"] == len(line["far_end"]) and line["heard"] == line["heard_of"] and line["refused"] and line["finished"]


async def one(dut, ear, line, protocol, rng):
    """One wire from the first recording to the last frame. `protocol` is None if it must give no answer."""
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    answer, fault = await listen(dut, chip, ear, line, rng)
    out = u.verdict(ear, answer, fault, protocol, rng)
    if protocol is None or answer is None or u.legal(answer):
        return out
    out |= await speak(dut, chip, u.taught(answer), protocol, rng)
    if out["verdict"] == u.RIGHT and not passed(out):
        out["verdict"] = CHIP
    elif out["verdict"] == u.WRONG and passed(out):
        out["wrong"] += ". The few frames of the chip did not show it"
    return out


def job():
    return json.loads((FOLDER / "job.json").read_text())


def story(line):
    if "said" not in line:
        return ""
    damaged = ("never reported", "TOOK", "refused", "refused")[line["answers"][line["spoiled"]] & 3]
    return (f"\n     the far end took {line['said']} of {line['said_of']} frames of the chip, the chip heard {line['heard']} of {line['heard_of']} "
            f"and {damaged} the damaged one"
            + ("" if passed(line) else f"\n     far end: {', '.join(line['far_end'])}. Marks of the chip: {line['answers']}, damaged was number {line['spoiled'] + 1}"))


def log(dut, text):
    """Every line gets the word that tools/unknown.sh looks for."""
    for row in text.split("\n"):
        dut._log.info(f"unknown: {row}")


@cocotb.test()
async def judge_of_the_judge(dut):
    """An ear that was told the drawing passes, and the recordings of the chip hold the frames of the wire.
    One that changes the drawing a little does not pass, also if only the chip and the far end decide."""
    source = random.Random("the judge is judged")
    protocol = drawn.draw(source)
    while not 4 <= 65536 / protocol["rate"] <= 8 or protocol["words"] > 2:
        protocol = drawn.draw(source)
    log(dut, f"judged with {drawn.describe(protocol)}")
    rng = random.Random(1)

    kept = []
    ear = u.StandIn(protocol, asks=(2,))
    ear.hear = lambda clocks, words: (kept.append((clocks, words)), u.StandIn.hear(ear, clocks, words))
    smooth = {**protocol, "shake": 0.05}                                # so that every tick can be read from two samples
    line = await one(dut, ear, u.wire(smooth, rng), protocol, rng)
    assert line["verdict"] == u.RIGHT, line
    good, whole = u.frames_in(protocol, *kept[0])
    assert good == whole > 0, f"{good} of {whole} frames in the recording of the chip are good"
    log(dut, f"told the truth: {line['verdict']}, {good} good frames in the recording{story(line)}")

    chip, _ = await power_up(dut)
    for name, lie in u.LIES.items():
        told = u.taught(lie(u.StandIn(protocol).told))
        chip.top, chip.teach = 0, None                                  # every program from the start of the memory again
        line = await speak(dut, chip, told, protocol, rng)
        log(dut, f"told {name}: {'PASSED' if passed(line) else 'refused'}{story(line)}")
        assert not passed(line), f"told {name}, and it passed: {line}"
        # Refused for the lie and not for a fault of this bench: the chip spoke, and the far end says what it saw.
        refused = [frame for frame in line["far_end"] if frame != "accepted"]
        assert refused and all(any(word in frame for word in REASONS[name]) for frame in refused), f"told {name}: {line}"

    # A wire on which nobody can tell zero from one: x^8+x^4+1 divides a frame of 24 ones. See test_unknown.py.
    same = {**protocol, "code": "plain", "crc_bits": 8, "crc": 0x11, "words": 1}
    ear = u.StandIn(same, u.LIES["zero and one exchanged"], asks=(3,))
    line = await one(dut, ear, u.wire(same, rng), same, rng)
    log(dut, f"zero and one exchanged where it is the same signal: {line['verdict']}{story(line)}")
    assert line["verdict"] == u.RIGHT, line


@cocotb.test()
async def wires_without_an_answer(dut):
    """Noise, a wire that never moves, a square wave, and one code outside the family that the seed picks."""
    if job()["stand_in"]:
        return
    rng = random.Random(f"{job()['seed']}, silent")
    lines = []
    for kind in ("noise", "still", "square wave", rng.choice(sorted(u.OUTSIDE))):
        ear = u.Ear()
        try:
            lines.append({"wire": kind, **await one(dut, ear, u.silent_wire(kind, rng), None, rng)})
        finally:
            ear.close()
        log(dut, u.tell(kind, lines[-1], None))
    (FOLDER / "silent.json").write_text(json.dumps(lines))
    assert not any(line["verdict"] == u.WRONG or line["fault"] for line in lines)


@cocotb.test()
async def unknown(dut):
    """Every drawn protocol. The report keeps every line. The test fails for a wrong answer, a fault or a failure of
    the chip, and not for an ear that says that it does not know."""
    seed, count, stand_in = (job()[key] for key in ("seed", "count", "stand_in"))
    lines, silent = [], json.loads((FOLDER / "silent.json").read_text()) if (FOLDER / "silent.json").exists() else []
    for number, protocol in enumerate(u.job_of(seed, count), 1):
        rng = random.Random(f"{seed}, wire {number}")
        ear = u.StandIn(protocol) if stand_in else u.Ear()
        try:
            line = await one(dut, ear, u.wire(protocol, rng), protocol, rng)
        finally:
            ear.close()
        lines.append({"protocol": {**protocol, "kbps": round(drawn.bit_rate(protocol) / 1e3, 1)}, **line})
        log(dut, u.tell(number, line, protocol) + story(line))
    text = u.summary(lines, silent)
    failed = sum(line["verdict"] == CHIP for line in lines)
    text += [f"{failed} right drawings with which THE CHIP FAILED"] if failed else []
    text += ["A STAND-IN WAS TOLD EVERY DRAWING. This says nothing about learning."] if stand_in else []
    name = "".join(c if c.isalnum() else "-" for c in seed)[:40] + ("-stand-in" if stand_in else "")
    (FOLDER / f"{name}.json").write_text(json.dumps({"seed": seed, "count": count, "summary": text, "protocols": lines, "silent": silent}, indent=1))
    log(dut, "\n".join(text))
    assert not any(line["verdict"] in (u.WRONG, CHIP) or line["fault"] for line in lines)
