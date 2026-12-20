#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Writes the report of tools/five.sh from the pins that web/five.mjs recorded.

    python3 tools/five.py <folder>      prints the report and leaves it in <folder>/report.txt

For every run the model in model/letterpress.py gets the pins that the chip had (model/replay.py) and
the report says where the two differ. The frame of 10BASE-T is read by test/standards.py. The command
ends with 0 only if chip and model agree in every clock and the frame is the one that was sent.
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "model"), str(ROOT / "tools")]
import frame as a_frame  # noqa: E402
import replay as again  # noqa: E402


def replay(job):
    again.listen_closely()
    return again.replay(*job)


def plural(n, word):
    return f"{n:,} {word}" + ("" if n == 1 else "s")


def table(rows, head):
    """Columns of numbers under their names."""
    wide = [max(len(str(r[i])) for r in [head] + rows) for i in range(len(head))]
    return ["   " + "   ".join(str(x).rjust(w) for x, w in zip(r, wide)) for r in [head] + rows]


def sampled(pins, shift, start, tick, count):
    """One wire as its levels in the middle of `count` ticks."""
    return "".join(str(pins[round(start + (t + 0.5) * tick)] >> shift & 1) for t in range(count))


def a_wrong_byte(folder, run, part, byte, letters):
    """The story of one byte that the chip took for another one."""
    code = run["code"]
    names = ["zero", "one", "start", "rest"]
    lines = [f"   Sent {byte['sent']:#04x}, heard {byte['got']:#04x}, and the chip reported a wear of {byte['wear']}.",
             "   The letters of this byte as the chip judged them, with the model's second nearest letter:"]
    rows = [(names[l], w, s, s - w) for _, l, w, s in letters]
    lines += ["   " + line for line in table(rows, ("letter", "wrong ticks", "second nearest", "between"))]
    sent = [byte["sent"] >> k & 1 for k in range(8)]
    got = [l for _, l, _, _ in letters][-8:]
    if len(letters) == 8 and all(l < 2 for l in got):
        turned = [k for k in range(8) if got[k] != sent[k]]
        lines.append(f"   Sent bits {''.join(map(str, sent))}, heard {''.join(map(str, got))}: "
                     + ("the frame was found in the wrong place." if len(turned) > 2 else f"letter {', '.join(str(k + 1) for k in turned)} was turned."))
        # the wire of the first turned letter: the frame begins at the first edge of wire A after the byte was given
        pins_in, pins_out = (Path(folder, f"{part['name']}.{end}").read_bytes() for end in ("in", "out"))
        tick = code["clocks"] / (1 + part["harm"].get("off", 0))
        edge = next((k for k in range(byte["from"], byte["to"]) if (pins_out[k] ^ pins_out[k - 1]) & 4), None)
        if turned and edge:
            at = edge + (1 + turned[0]) * code["length"] * tick
            lines.append(f"   The wires of letter {turned[0] + 1}, one figure for each tick, as the chip said them and as they came back:")
            for w in range(code["wires"]):
                said, came = sampled(pins_out, 2 + w, at, tick, code["length"]), sampled(pins_in, 3 + w, at + part["harm"]["shake"], tick, code["length"])
                lines.append(f"      wire {'AB'[w]}  said {said}   came {came}   " + "".join(" ^"[a != b] for a, b in zip(said, came)).rstrip())
    else:
        lines.append("   The frame was found in the wrong place, so these are not the eight letters that were sent.")
    return lines


def report(folder):
    run = json.loads(Path(folder, "run.json").read_text())
    code = run["code"]
    turns = [f"turn{phase}" for phase in range(4) if Path(folder, f"turn{phase}.in").exists()]
    names = [part["name"] for part in run["runs"]] + ["frame"] * Path(folder, "frame.in").exists() + turns
    with ProcessPoolExecutor() as pool:                 # the model is slow: one run on each processor
        replays = dict(zip(names, pool.map(replay, [(folder, name) for name in names])))
    out = [f"Letterpress, checked with seed {run['seed']}", "",
           "The chip is the Verilog of src/ as docs/play.html holds it. The model is model/letterpress.py.", "",
           "1. The alphabet that the seed drew",
           f"   {code['cells']} cells of {code['ticks']} ticks in a letter, {plural(code['wires'], 'wire')}, {code['clocks']} clocks in a tick: "
           f"{60e6 / code['length'] / code['clocks'] / 1e3:,.0f} thousand letters in a second."]
    for name, said, ear in zip(("zero", "one", "start", "rest"), code["letters"], code["ears"]):
        out.append(f"   {name:6}" + "".join(f"  {s}  heard as {e.replace('x', '.')}" for s, e in list(zip(said, ear))[: code["wires"]]))
    out.append(f"   Zero, one and start differ in {code['gap']} compared ticks or more, so the chip takes a letter with up to {plural(code['most'], 'wrong tick')}.")
    exact = True
    for n, part in enumerate(run["runs"]):
        harm, answers = part["harm"], part["answers"]
        r = replays[part["name"]]
        chip = [m for m in part["marks"] if not m["lock"]]
        mine = r["heard"][1]
        same = sum(1 for a, b in zip(chip, mine) if a["letter"] == b[1] and a["wrong"] == b[2])
        right = [a for a in answers if not a["lost"] and a["got"] == a["sent"]]
        wrong = [a for a in answers if not a["lost"] and a["got"] != a["sent"]]
        refused = [a for a in answers if a["lost"]]
        what = ("clean wires" if not harm else
                f"{harm['hits']:.0%} of the ticks turned over, every edge up to {2 * harm['shake']} clocks late, the sender {harm['off']:.1%} fast")
        out += ["", f"{n + 2}. {part['name'].capitalize()}: {what}",
                f"   The chip said {plural(len(answers), 'byte')} and heard itself: {len(right):,} right, {len(refused):,} refused, {len(wrong):,} wrong."]
        data = [w for w in r["words"] if w[0] >> 14 == 2]
        status = [w for w in r["words"] if w[0] >> 14 == 3]
        bad_data = sum(1 for w in data if w[1] != w[2])
        bad_status = [w for w in status if w[1] != w[2]]
        only_busy = all((w[1] ^ w[2]) & ~15 == 0 for w in bad_status)
        out += [f"   The model got the same pins for {r['clocks']:,} clocks. Its two wires differ from the chip's in {plural(r['wires'], 'clock')}.",
                f"   Letters judged: {len(chip):,} by the chip, {len(mine):,} by the model, {same:,} the same letter with the same wrong ticks.",
                f"   Words that the host read: {len(data):,} bytes with their wear, {bad_data:,} differ. {len(status):,} status words, {len(bad_status):,} differ"
                + ("." if not bad_status else ", all only in a busy bit: the replay does not time that bit to the clock." if only_busy else ".")]
        exact &= not r["wires"] and same == len(chip) == len(mine) and not bad_data and only_busy
        if not harm:
            continue
        # every byte that was accepted, by its wear and by its doubt
        place, count = [], 0
        for m in part["marks"]:
            place.append(count)
            count += not m["lock"]
        place.append(count)
        doubts = {}
        if same == len(chip) == len(mine):
            for a in right + wrong:
                letters = mine[place[a["marks"][0]] : place[a["marks"][1]]]
                if letters:
                    doubts[a["from"]] = (min(s - w for _, _, w, s in letters[-8:]), letters)
        rows = [(w, sum(1 for a in right if a["wear"] == w), sum(1 for a in wrong if a["wear"] == w))
                for w in sorted({a["wear"] for a in right + wrong})]
        out += ["   Bytes that the chip accepted, by the wear it reported (the wrong ticks of their worst letter):"] + table(rows, ("wear", "right", "wrong"))
        if doubts:
            near = lambda a: doubts[a["from"]][0] if a["from"] in doubts else None
            rows = [(d, sum(1 for a in right if near(a) == d), sum(1 for a in wrong if near(a) == d))
                    for d in sorted({near(a) for a in right + wrong} - {None})]
            out += ["   The same bytes by their doubt: for the least sure letter, the ticks between it and the second nearest letter.",
                    "   The chip does not have this number. The model worked it out from the same pins."] + table(rows, ("between", "right", "wrong"))
            if wrong:
                limit = max(near(a) for a in wrong if near(a) is not None)
                cost = sum(1 for a in right if near(a) is not None and near(a) <= limit)
                out.append(f"   A program that refused every byte with a letter at most {limit} from another one would have stopped all {len(wrong):,} wrong bytes, "
                           f"and {cost:,} of the {len(right):,} right ones.")
        if wrong:
            a = wrong[0]
            out += ["   One byte that the chip accepted wrongly:"] + a_wrong_byte(folder, run, part, a, doubts.get(a["from"], (0, []))[1])
        else:
            out.append("   No byte was accepted wrongly in this run.")
    if "frame" in replays:
        r = replays["frame"]
        lines, same = a_frame.check(folder)
        bad = sum(1 for w in r["words"] if w[1] != w[2])
        out += ["", f"{len(run['runs']) + 2}. A frame of 10BASE-T, read by a reader that does not know the chip"] + lines
        out.append(f"   The model got the same pins for {r['clocks']:,} clocks. Its two wires differ from the chip's in {plural(r['wires'], 'clock')}, "
                   f"and {bad:,} of the {plural(len(r['words']), 'word')} that the host read.")
        exact &= same and not r["wires"] and not bad
    if turns:
        clocks = sum(replays[name]["clocks"] for name in turns)
        wires = sum(replays[name]["wires"] for name in turns)
        out += ["", f"{len(run['runs']) + 3}. The turns of the threads",
                "   A thread has its turn every fourth clock. Four threads were started with one word, and the first one got two",
                "   words from the host, each at every one of the four clocks of a turn. Their instructions move pins,",
                "   between letters of a voice, so the pins show the clock in which every instruction ran.",
                f"   The model got the same pins for {clocks:,} clocks. Its six pins differ from the chip's in {plural(wires, 'clock')}."]
        exact &= not wires
    out += ["", "Chip and model agree on every wire, every letter and every byte." if exact else "CHIP AND MODEL DO NOT AGREE. See the lines above."]
    return "\n".join(out), exact


if __name__ == "__main__":
    text, exact = report(sys.argv[1])
    Path(sys.argv[1], "report.txt").write_text(text + "\n")
    print(text)
    sys.exit(0 if exact else 1)


