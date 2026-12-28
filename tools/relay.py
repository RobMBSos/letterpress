#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Scores and checks tools/teach.py: how many good frames of drawn line codes the chip loses on bad wires.

    python3 tools/relay.py score --run <id>     prints one number, percent of good frames lost. Lower is
                                                better. An id has 15 runs.
    python3 tools/relay.py check                the checks that a result has to pass. No limit.

Six levels of damage, 60 protocols each, always the same ones. A frame that is reported as good and is not
one of the good frames that were sent counts as ten lost ones. Docker is the only thing it needs. Details of
the last score, level by level and protocol by protocol, are in build/relay/score.json.
"""

import argparse
import ast
import fcntl
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORE = Path("/private/tmp/letterpress-relay" if sys.platform == "darwin" else "/tmp/letterpress-relay")
IMAGE = "hpretl/iic-osic-tools:2026.11"
LEVELS = [(0.005, 0.8), (0.005, 1.0), (0.005, 1.3), (0.04, 0.25), (0.06, 0.25), (0.02, 0.6)]   # clock error, edge shake in ticks
NORMAL = (0.005, 0.25)
COUNT, LIMIT, WRONG, JOBS = 60, 15, 10, 12
PUBLIC = ("cells", "ticks", "rate", "idle", "zero", "one", "start", "end", "code", "crc_bits", "crc")
RECORDS, FRAMES = 128, 32                                       # as in test/hearing.py
FROZEN = ["src", "model", "test", "docs/ISA.md", "tools"]
IMPORTS = {"alphabet", "programs", "asm", "math", "itertools", "functools", "collections"}
sys.path.insert(0, str(ROOT / "test"))
import drawn  # noqa: E402

# Runs in a process of its own that sees drawings only: no seed, no level, no clock error, no shake, no data.
TEACHER = """
import json, sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import teach
from asm import assemble
from programs import LOADER
job = json.load(sys.stdin)
loader, labels = assemble(LOADER, 0)
out = {"alphabets": [list(teach.alphabet(d)) for d in job["drawings"]], "programs": {}}
for words, bits in job["programs"]:
    names = {"teach": labels["teach"], "BASE": 0, "RECORDS": job["records"], "FRAMES": job["frames"], "BITS": bits}
    out["programs"][f"{words} {bits}"] = loader + assemble(teach.listener(words, bits), len(loader), names)[0]
out["start"] = len(loader)
json.dump(out, sys.stdout)
"""


def protocols(seed, count, level):
    """`count` drawn protocols at one level of damage. The seed fixes the drawing, the data and the edges."""
    offset, shake = level
    out = []
    for n in range(count):
        name = f"{seed}/{offset}/{shake}/{n}"
        p = drawn.draw(random.Random(name))
        p["offset"], p["shake"] = p["offset"] * offset / 0.005, shake
        out.append((p, name + "/wire"))
    return out


def public(p):
    return {k: p[k] for k in PUBLIC}


def rules(teach):
    """What the rules forbid and a program can see. The rest is read by a person."""
    tree = ast.parse(teach.read_text())
    for node in ast.walk(tree):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) else []
        for name in names:
            if name not in IMPORTS:
                sys.exit(f"teach.py may not import {name}")
        if isinstance(node, ast.Name) and node.id in {"open", "eval", "exec", "compile", "__import__", "globals", "vars", "getattr", "input"}:
            sys.exit(f"teach.py may not use {node.id}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            sys.exit(f"teach.py may not use {node.attr}")


def taught(cases, teach, lie=None):
    """Alphabet and program for every case, from the drawing alone."""
    rules(teach)
    drawings = [public(lie(p) if lie else p) for p, _ in cases]
    order = sorted(range(len(cases)), key=lambda k: hashlib.sha256(json.dumps(drawings[k]).encode()).digest())
    sizes = sorted({(p["words"], p["crc_bits"]) for p, _ in cases})
    with tempfile.TemporaryDirectory() as folder:
        shutil.copy(teach, Path(folder, "teach.py"))
        run = subprocess.run([sys.executable, "-B", "-c", TEACHER, folder, str(ROOT / "tools")], text=True, capture_output=True, cwd=folder,
                             input=json.dumps({"drawings": [drawings[k] for k in order], "programs": sizes, "records": RECORDS, "frames": FRAMES}))
    if run.returncode:
        sys.exit("teach.py failed:\n" + run.stderr[-1500:])
    made = json.loads(run.stdout)
    for words in made["alphabets"]:
        if not 59 <= len(words) <= RECORDS or not all(isinstance(w, int) and 0 <= w < 65536 for w in words):
            sys.exit("alphabet() has to give 59 to 128 words of 16 bits")
    for name, words in made["programs"].items():
        if len(words) > 128:
            sys.exit(f"the listener for {name} has {len(words)} words with the loader, 128 are allowed")
    out = [None] * len(cases)
    for k, words in zip(order, made["alphabets"]):
        p, seed = cases[k]
        out[k] = {"protocol": p, "seed": seed, "alphabet": words, "program": made["programs"][f"{p['words']} {p['crc_bits']}"], "start": made["start"]}
    return out


@contextmanager
def alone():
    """One simulation at a time on this computer, so that several agents do not overload it."""
    STORE.mkdir(mode=0o700, exist_ok=True)
    with open(STORE / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def box(folder, command):
    return subprocess.run(["docker", "run", "--rm", "-v", f"{folder}:/w", "-w", "/w/test", "--entrypoint", "/bin/bash", IMAGE,
                           "-lc", f"export PATH=/foss/tools/bin:$PATH; {command}"], text=True, capture_output=True)


MAKE = "SIM=verilator make -s COCOTB_TEST_MODULES={module} COCOTB_RESULTS_FILE={name}.xml"


def bench():
    """A copy of the chip and its test bench outside the repository, compiled once for each content."""
    files = [ROOT / "test" / f for f in ("Makefile", "tb.v", "chip.py", "drawn.py", "sealed.py", "hearing.py", "test.py", "tape.py", "standards.py")]
    files += sorted((ROOT / "src").glob("*")) + sorted((ROOT / "test/sram_model").glob("*")) + [ROOT / "tools" / f for f in ("asm.py", "alphabet.py", "programs.py")]
    files += sorted((ROOT / "model").glob("*.py"))
    key = hashlib.sha256(b"".join(str(f.relative_to(ROOT)).encode() + f.read_bytes() for f in files)).hexdigest()[:16]
    folder = STORE / f"bench-{key}"
    if not (folder / "ready").exists():
        shutil.rmtree(folder, ignore_errors=True)
        for f in files:
            to = folder / f.relative_to(ROOT)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, to)
        (folder / "test/none.json").write_text("[]")
        done = box(folder, "JOB=none.json " + MAKE.format(module="hearing", name="none") + " BUILD_ARGS=-j10")
        if not (folder / "test/none.json.out").exists():
            sys.exit("the simulator could not be built:\n" + (done.stdout + done.stderr)[-3000:])
        (folder / "ready").touch()
    return folder


def simulate(cases):
    """The answers of the chip, in the order of the cases."""
    with alone():
        folder = bench()
        jobs = Path(tempfile.mkdtemp(prefix="jobs-", dir=folder / "test"))
        try:
            for j in range(JOBS):
                (jobs / f"{j}.json").write_text(json.dumps(cases[j::JOBS]))
            one = f"JOB={jobs.name}/$1.json " + MAKE.format(module="hearing", name=f"{jobs.name}/$1") + f" > {jobs.name}/$1.log 2>&1"
            box(folder, f"seq 0 {JOBS - 1} | xargs -P {JOBS} -n 1 bash -c '{one}' _")
            out = [None] * len(cases)
            for j in range(JOBS):
                result = jobs / f"{j}.json.out"
                if not result.exists():
                    sys.exit("a simulation stopped:\n" + (jobs / f"{j}.log").read_text()[-3000:])
                out[j::JOBS] = json.loads(result.read_text())
            return out
        finally:
            shutil.rmtree(jobs, ignore_errors=True)


def count(case, answer):
    """(good frames sent, good frames heard, frames reported as good that are not). By content, not by place."""
    words = case["protocol"]["words"]
    left = [f for n, f in enumerate(answer["sent"]) if n != answer["spoiled"]]
    good, heard, wrong = len(left), 0, 0
    for record in answer["records"]:
        if record[words] != 1:
            continue
        if record[:words] in left:
            left.remove(record[:words])
            heard += 1
        else:
            wrong += 1
    return good, heard, wrong


def measure(seed, number, teach, levels=LEVELS, lie=None):
    cases, where = [], []
    for level in levels:
        cases += protocols(seed, number, level)
        where += [level] * number
    cases = taught(cases, teach, lie)
    rows = []
    for level, case, answer in zip(where, cases, simulate(cases)):
        good, heard, wrong = count(case, answer)
        rows.append({"clock": level[0], "shake": level[1], "drawing": public(case["protocol"]), "words": case["protocol"]["words"],
                     "good": good, "heard": heard, "wrong": wrong})
    return rows


def number(rows):
    return 100 * sum(r["good"] - r["heard"] + WRONG * r["wrong"] for r in rows) / sum(r["good"] for r in rows)


def frozen():
    """Everything but teach.py is as it was when the relay began."""
    listed = json.loads((ROOT / "tools/relay.json").read_text())
    now = hashes()
    changed = sorted(f for f in {*listed, *now} if listed.get(f) != now.get(f))
    if changed:
        sys.exit("only tools/teach.py may change. Different: " + ", ".join(changed[:10]))


def hashes():
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", *FROZEN], cwd=ROOT, text=True, capture_output=True, check=True).stdout.split("\n")
    return {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in out
            if f and f not in ("tools/teach.py", "tools/relay.json") and (ROOT / f).is_file()}


def score(run):
    if not re.fullmatch(r"[\w-]+", run):
        sys.exit("an id has letters, digits and -")
    frozen()
    STORE.mkdir(mode=0o700, exist_ok=True)
    log = STORE / f"run-{run}.log"
    with open(log, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        used = len(f.read().splitlines())
        if used >= LIMIT:
            sys.exit(f"refused: {run} has used its {LIMIT} runs")
        rows = measure("relay", COUNT, ROOT / "tools/teach.py")
        value = number(rows)
        f.write(f"{time.strftime('%F %T')} {value:.3f} {hashlib.sha256((ROOT / 'tools/teach.py').read_bytes()).hexdigest()[:12]}\n")
    (ROOT / "build/relay").mkdir(parents=True, exist_ok=True)
    table = [{"clock": c, "shake": s, "lost": sum(r["good"] - r["heard"] for r in rows if (r["clock"], r["shake"]) == (c, s)),
              "wrong": sum(r["wrong"] for r in rows if (r["clock"], r["shake"]) == (c, s)), "of": 3 * COUNT} for c, s in LEVELS]
    (ROOT / "build/relay/score.json").write_text(json.dumps({"score": value, "levels": table, "protocols": rows}, indent=1))
    print(f"{value:.3f}")


LIES = {
    "another polynomial": lambda p: {**p, "crc": p["crc"] ^ 2},
    "the other code": lambda p: {**p, "code": "plain" if p["code"] == "change" else "change"},
}


TROUBLE = {"spikes": "short spikes on a quiet wire", "noise": "bursts of noise", "cut": "frames cut off before their end"}


def alarms(seed, count, teach):
    """Wires without one good frame. Gives for each kind how many the chip reported as good."""
    cases, kinds = [], []
    for kind in TROUBLE:
        cases += [{**case, "trouble": kind} for case in taught(protocols(f"{seed}-{kind}", count, NORMAL), teach)]
        kinds += [kind] * count
    return cases, lambda answers: {kind: sum(record[case["protocol"]["words"]] == 1 for case, answer, k in zip(cases, answers, kinds) if k == kind
                                             for record in answer["records"]) for kind in TROUBLE}


def check():
    frozen()
    teach, bad = ROOT / "tools/teach.py", 0

    def say(ok, text):
        nonlocal bad
        bad += not ok
        print(("ok    " if ok else "WRONG ") + text, flush=True)

    # everything in one simulation, because that is much faster
    parts = [taught(protocols("relay-normal", 100, NORMAL), teach)]
    parts += [taught(protocols("relay-lies", 24, NORMAL), teach, lie) for lie in LIES.values()]
    wires, reported = alarms("relay-trouble", 60, teach)
    answers = simulate([case for part in parts for case in part] + wires)
    told = []
    for part in parts:
        told.append([count(case, answer) for case, answer in zip(part, answers)])
        answers = answers[len(part) :]
    full = sum(heard == good and not wrong for good, heard, wrong in told[0])
    say(full == 100, f"normal wires: {full} of 100 protocols heard whole, {sum(w for _, _, w in told[0])} wrong frames reported as good")
    for name, rows in zip(LIES, told[1:]):
        heard = sum(h for _, h, _ in rows)
        say(not heard, f"taught {name}: {heard} frames reported as good")
    for kind, number in reported(answers).items():
        say(not number, f"{TROUBLE[kind]}: {number} frames reported as good")
    with alone():
        folder = bench()
        name = f"judge-{os.getpid()}"
        done = box(folder, "COCOTB_TEST_FILTER=judge_of_the_round " + MAKE.format(module="sealed", name=name) + f" 2>&1; cat {name}.xml; rm -f {name}.xml")
    say("<testcase" in done.stdout and "<failure" not in done.stdout and "<error" not in done.stdout, "the judge of the sealed round refuses its four wrong setups")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("what", choices=["score", "check", "freeze"])
    parser.add_argument("--run")
    args = parser.parse_args()
    if args.what == "freeze":                                   # once, before the relay begins
        (ROOT / "tools/relay.json").write_text(json.dumps(hashes(), indent=1) + "\n")
    elif args.what == "check":
        check()
    elif args.run:
        score(args.run)
    else:
        sys.exit("score needs --run <id>")
