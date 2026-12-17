# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Generate a replayable, clock-bounded four-thread case."""
import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from alphabet import voice
from asm import assemble
from programs import LOADER, BEGIN


def config(rng, i):
    n = rng.choice([1, 1, 2, 2, 2, 3, 4, 8, 16])
    pins = (2*i, 2*i+1)
    rate = rng.choice([8192, 16384, 32768, 32768, 0])
    chars = "0011xxww" if rate else "0011xx"
    letters = [("0", "x"), ("1", "x")]
    for j in range(6):
        if rng.randrange(3) == 0:
            letters.append(rng.choice(letters))
        else:
            letters.append(tuple("".join(rng.choices(chars, k=n)) for _ in pins))
    table = []
    for state in range(16):
        take = int(state == 15 or rng.randrange(4) != 0)
        zero = rng.randrange(8)
        one = rng.randrange(8) if take and rng.randrange(3) else zero
        nxt = rng.randrange(16) if take else state+1
        table.append((zero, nxt, one, rng.randrange(16) if take else nxt, take))
    brk = (rng.choice(["rise", "edge"]), 8+i) if rng.randrange(3) else None
    return voice(n, letters, table, rate=rate, most=rng.choice([0, 1, 15]),
                 track=bool(rng.randrange(2)), say=pins, hear=pins, tick_pin=12,
                 drain=(True, bool(rng.randrange(2))), brk=brk, lag=rng.choice([0, 3, 4, 15]),
                 mask=rng.choice([0, 0xffffffff, rng.getrandbits(32)]),
                 msb=rng.randrange(2), crc_inv=rng.randrange(2), poly=rng.getrandbits(32))


def generate(seed, clocks=4096):
    if clocks < 1:
        raise ValueError("clocks must be positive")
    rng = random.Random(seed)
    code, names = assemble(LOADER)
    data = [0]*1024
    starts = []
    for i in range(4):
        base = 64*i
        data[base:base+59] = config(rng, i)
        starts.append(len(code))
        lines = [BEGIN, "ldi r3 64", "timer set r3 watch", "crc 32",
                 "ldi r0 %d" % rng.randrange(256), "putl r0", "puth r0",
                 "say 2 3 4", "say 5 6 7", "spell 32 crc", "wait voice"]
        for _ in range(7):
            a, b, c = rng.choices(range(8), k=3)
            bits = rng.choice([1, 2, 8, 16, 32])
            lines += ["timer set r3 watch", "state %d" % rng.randrange(16)]
            lines += rng.choice([
                [f"say {a} {b} {c} x", "getl r1 pop"],
                [f"spell {bits} x", "geth r2 pop"],
                [f"hunt {1<<a} {b}", f"read {bits} crc", "geth r1 pop"],
                [f"sync {a} {b}", "read 1 raw", "getl r1 pop"],
                [f"say {c} {b} {a}", "spell 32", "spell 32 sendcrc", "wait voice"],
                ["wait break timer", "abort"],
                [f"read {bits} raw", "geth r2 pop"]])
            lines += ["stat r0", "st r0 r1 1"]
        lines += ["wait voice", "halt"]
        block, _ = assemble("\n".join(lines), len(code), dict(names, BASE=base))
        code.extend(block)
    # P0..7 loop back with pull-ups. P8..12 are external stimuli.
    changes = []
    at, pins = 0, 0x1f00
    while at < clocks:
        changes.append([at, pins])
        at += rng.randint(8, 120)
        pins ^= 1 << rng.randrange(8, 13)
    return dict(seed=seed, clocks=clocks, starts=starts, program=code+[0xf000]*(512-len(code)),
                data=data, changes=changes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seed", type=int)
    parser.add_argument("--clocks", type=int, default=4096)
    args = parser.parse_args()
    print(json.dumps(generate(args.seed, args.clocks)))

