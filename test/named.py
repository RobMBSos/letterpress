#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Does the ear name real signals rightly? UART, 10BASE-T, WS2812 and infrared NEC, and relatives that are none.

The signals come from the standards (standards.py, more/nec_judge.py, more/spdif_judge.py, more/dshot_judge.py),
with random contents, rates and shapes, a clock that is off and edges that move. The ear is that of unknown.py: it
gets recordings and nothing else, in a process of its own. ear.name() then gives a name with what it measured.

A wrong name is a WRONG ANSWER, and so is a right name with one wrong number: a baud rate or a bit rate more than
1 % off, another parity, a length that is not that of the frame. None is a miss, for the whole answer or for one
number. What the ear says is taken as it is: a wrong answer is reported here, and not repaired.

    python3 test/named.py [seed] [count] [--jobs 2]     `count` signals of each kind that has a name, 30 if not given,
                                                        and a third of that of each relative

tools/named.sh does it with the recordings of the chip (named_chip.py).
"""

import json
import random
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "more"))
import drawn
import standards as s
import unknown as u
import dshot_judge
import nec_judge
import spdif_judge

US, MS = 1_000_000, 1_000_000_000               # in ps
RIGHT, MISS, WRONG = "right", "no name", "WRONG ANSWER"
PROOF = "wrong parity"                          # in the log: a byte that shows that this is not a good UART


class Ear(u.Ear):
    program = u.EAR.replace('"why": str(getattr(ear, "why", ""))', '"why": str(getattr(ear, "why", "")), "name": ear.name()')

    def name(self):
        return self.last["name"]


# ---- Signals. Each gives (rest, edges, truth): endless (ps, level), and `log` gets (start, end, what) of every item ----

def steps(levels, unit, at, before, rng, shake):
    """Edges of a run of levels that last one unit each. Every edge moves by up to `shake` units."""
    out = []
    for k, level in enumerate(levels):
        if level != before:
            out.append((round(at + (k + rng.uniform(-shake, shake)) * unit), level))
            before = level
    return out


def uart(rng, log, spoil=0.0):
    nominal = rng.choice([9600, 19200, 38400, 57600, 115200, 230400, 250000, 460800, 921600, 1_000_000, 2_000_000, 3_000_000, round(10 ** rng.uniform(4, 6.4))])
    baud = nominal * (1 + rng.uniform(-0.02, 0.02))
    data_bits, parity, stop = rng.choice([(8, "none"), (8, "none"), (8, "even"), (8, "odd"), (7, "even"), (7, "odd")]) + (rng.choice([1, 1, 2]),)
    unit, shake, pace = 1e12 / baud, rng.choice([0.01, 0.05]), rng.choice(["dense", "mixed", "mixed", "sparse"])
    text = rng.random() < 0.3 and data_bits == 8 and parity != "none"

    def edges():
        at = 0.0
        while True:
            value = rng.randrange(32, 127) if text else rng.getrandbits(data_bits)
            bits = [value >> k & 1 for k in range(data_bits)]
            bad = False
            if parity != "none":
                bad = rng.random() < spoil
                bits.append(sum(bits) & 1 ^ (parity == "odd") ^ bad)
            frame = [0, *bits] + [1] * stop
            yield from steps(frame, unit, at, 1, rng, shake)
            log.append((at, at + len(frame) * unit, "byte"))
            if bad:
                log.append((at, at + len(frame) * unit, PROOF))
            at += len(frame) * unit
            if pace == "sparse" or pace == "mixed" and rng.random() < 0.4:
                at += rng.uniform(1, 25) * unit

    return 1, edges(), {"name": "UART", "baud": baud, "bit_ns": 1e9 / baud, "data_bits": data_bits, "parity": parity, "stop_bits": stop,
                        "told": f"{baud:.0f} baud, {data_bits} {parity} {stop}, {pace}, edges +-{shake} bit"}


def manchester(rng, log, speed=10e6, ethernet=True):
    """Ethernet frames on one wire, as a line receiver gives them. After a frame the wire rests low or high, and with
    the two wires of the pair exchanged everything is upside down."""
    ppm, shake, rest, upside = rng.uniform(-100, 100), rng.uniform(0, 3.5), rng.randrange(2), rng.randrange(2)
    scale = 10e6 / speed

    def edges():
        at, level = 0.0, rest ^ upside
        while True:
            size = rng.randint(60, 200) if rng.random() < 0.75 else rng.randint(200, 1514)
            wave = s.ethernet_wave(rng.randbytes(size), ppm=ppm, jitter=lambda: rng.uniform(-shake, shake))
            if not ethernet:                            # the same code and speed, but no preamble and no check sum
                wave, now, last = [], 0.0, None
                for bit in [rng.getrandbits(1) for _ in range(8 * size)]:
                    for half in ((-1, 1) if bit else (1, -1)):
                        if half != last:
                            wave.append((now, half))
                            last = half
                        now += s.HALF
                wave.append((now + 5 * s.HALF, 0))
            for ns, sign in wave:
                now = (rest if sign == 0 else int(sign > 0)) ^ upside
                if now != level:
                    level = now
                    yield round(at + ns * 1000 * scale), level
            log.append((at, at + wave[-1][0] * 1000 * scale, "frame"))
            at += wave[-1][0] * 1000 * scale + rng.uniform(9.6, 150) * US * scale

    rate = speed / (1 + ppm / 1e6)
    return rest ^ upside, edges(), {"name": "10BASE-T", "bit_rate": rate, "half_bit_ns": 5e8 / rate, "polarity": "inverted" if upside else "standard",
                                    "told": f"Manchester at {rate / 1e6:.4f} Mb/s, {'upside down' if upside else 'upright'}, rests {'high' if rest ^ upside else 'low'}, edges +-{shake:.1f} ns"}


def pulses(rng, log, bits, times, reset, shake):
    """Pulse codes: bits() gives one frame, times[bit] = (high, low) in ns, `reset` in us between two frames."""
    at = 0.0
    while True:
        start, frame = at, bits()
        for bit in frame:
            high, low = times[bit]
            yield round(at + rng.uniform(-shake, shake) * 1000), 1
            yield round(at + (high + rng.uniform(-shake, shake)) * 1000), 0
            at += (high + low) * 1000
        log.append((start, at, "frame"))
        at += reset * rng.uniform(0.99, 1.01) * US


def ws2812(rng, log):
    times = {bit: tuple(ns + rng.uniform(-100, 100) for ns in s.LED[bit]) for bit in (0, 1)}
    leds, reset, shake = rng.randint(1, 24), rng.uniform(s.LED_RESET / 1000, 700), rng.uniform(0, 30)
    data = lambda: [rng.getrandbits(1) for _ in range(24 * leds)]
    bit = [sum(times[k]) for k in (0, 1)]
    return 0, pulses(rng, log, data, times, reset, shake), {
        "name": "WS2812", "bit_ns": bit, "t0h_ns": times[0][0], "t0l_ns": times[0][1], "t1h_ns": times[1][0], "t1l_ns": times[1][1],
        "reset_us": reset, "bits_per_frame": 24 * leds, "leds": leds,
        "told": f"{leds} lamps, 0 = {times[0][0]:.0f}+{times[0][1]:.0f} ns, 1 = {times[1][0]:.0f}+{times[1][1]:.0f} ns, pause {reset:.0f} us, edges +-{shake:.0f} ns"}


def nec(rng, log, samsung=False):
    """Remote controls, as a demodulator gives them: low while there is light. It makes every burst a bit longer or shorter."""
    ppm, extended, shake = rng.uniform(-20000, 20000), rng.random() < 0.5, rng.uniform(0, 20)
    longer = rng.uniform(-80, 80)                       # us
    unit, period = nec_judge.UNIT / (1 + ppm / 1e6), rng.uniform(107, 112) * MS

    def one(repeat):
        address, command = rng.getrandbits(8), rng.getrandbits(8)
        high = rng.choice([k for k in range(256) if k != address ^ 255]) if extended else address ^ 255
        if not repeat and not extended and not samsung:
            return nec_judge.wave(address, command, ppm=ppm)
        if repeat and not samsung:
            return nec_judge.wave(repeat=True, ppm=ppm)
        # an address of 16 bits is outside nec_judge.py. Samsung has a shorter leader and says the address twice
        lead, data = (8, [address, address, command, command ^ 255]) if samsung else (16, [address, high, command, command ^ 255])
        at, out = lead + 8, [(0, 0), (lead * unit, 1)]
        for bit in s.bits_of(data) + [0]:
            out += [(at * unit, 0), ((at + 1) * unit, 1)]
            at += 4 if bit else 2
        return out

    def edges():
        at = 0.0
        while True:
            for press in range(1 + rng.choice([0, 1, 2, 4])):
                wave = one(press > 0 and not samsung)
                for ps, level in wave:
                    yield round(at + ps + (longer * level + rng.uniform(-shake, shake)) * US), level
                log.append((at, at + wave[-1][0], "repeat" if press and not samsung else "frame"))
                at += period
            at += rng.uniform(0, 300) * MS

    us = unit / US
    return 1, edges(), {"name": "NEC", "unit_us": [us, us + longer], "leader_mark_ms": (16 * us + longer) / 1000, "leader_space_ms": (8 * us - longer) / 1000,
                        "zero_space_us": us - longer, "one_space_us": 3 * us - longer, "extended": extended,
                        "told": f"unit {us:.0f} us, bursts {longer:+.0f} us, {'16' if extended else '8'} bit address, edges +-{shake:.0f} us"}


def spdif(rng, log):
    def edges():
        at, level, shake = 0, rng.randrange(2), rng.uniform(0, 15_000)
        ppm = rng.uniform(-900, 900)
        while True:
            wave = spdif_judge.wave([(rng.getrandbits(24), rng.getrandbits(24)) for _ in range(192)], ppm=ppm, jitter=lambda: rng.uniform(-shake, shake), invert=level)
            yield from ((at + ps, now) for ps, now in wave[:-1])
            at, level = at + wave[-1][0], wave[-1][1]

    return 0, edges(), {"name": None, "told": "S/PDIF, 48 kHz stereo"}


def dshot(rng, log):
    speed = rng.choice([150, 300, 600, 1200])
    scale = 600 / speed

    def edges():
        at = 0.0
        while True:
            wave = dshot_judge.wave(rng.randrange(2048), rng.randrange(2), jitter=lambda: rng.uniform(-10_000, 10_000))
            yield from ((round(at + ps * scale), level) for ps, level in wave)
            at += wave[-1][0] * scale + rng.uniform(50, 400) * US

    return 0, edges(), {"name": None, "told": f"DShot{speed}"}


def other_speed(rng, log):
    rest, edges, truth = manchester(rng, log, speed=rng.choice([1e6, 2e6, 4e6, 5e6, 8e6, 9e6, 11e6, 12e6]))
    return rest, edges, {"name": None, "told": truth["told"]}


def no_ethernet(rng, log):
    rest, edges, truth = manchester(rng, log, ethernet=False)
    return rest, edges, {"name": None, "told": truth["told"] + ", neither preamble nor check sum"}


def bad_parity(rng, log):
    """Eight data bits only: seven and a parity bit that is sometimes wrong are eight good bits without parity."""
    while True:
        rest, edges, truth = uart(rng, log, spoil=0.1)
        if truth["parity"] != "none" and truth["data_bits"] == 8:
            return rest, edges, {"name": None, "proof": PROOF, "told": truth["told"] + ", one parity bit in ten is wrong"}


def samsung(rng, log):
    """Hard: all its bursts begin on even units, so every tenth unit after a burst begins is high, and the whole signal
    is also a good UART of 8 bits without parity at 1778 baud. But then four bits of eight are always 1, but in the leader."""
    rest, edges, _ = nec(rng, log, samsung=True)
    return rest, edges, {"name": None, "told": "a remote control of Samsung: a leader of 4.5 ms and 4.5 ms"}


def of_the_judge(kind):
    def make(rng, log):
        if kind == "drawn code":
            protocol = drawn.draw(rng)
            line, told = u.wire(protocol, rng), drawn.describe(protocol)
        else:
            line, told = u.silent_wire(kind, rng), kind
        return line.level, line.moves(), {"name": None, "told": told}

    return make


NAMED = {"UART": uart, "10BASE-T": manchester, "WS2812": ws2812, "NEC": nec}
RELATIVES = {
    "S/PDIF": spdif, "Manchester at another speed": other_speed, "Manchester without Ethernet": no_ethernet, "DShot": dshot,
    "UART with wrong parity": bad_parity, "Samsung remote": samsung, "drawn code": of_the_judge("drawn code"),
    "noise": of_the_judge("noise"), "still": of_the_judge("still"), "square wave": of_the_judge("square wave"),
}  # fmt: skip


def signal(kind, rng):
    """(line, truth, log, start): the wire from a random moment on."""
    log = []
    rest, edges, truth = {**NAMED, **RELATIVES}[kind](rng, log)
    start = round(rng.uniform(0, 300 * MS if kind in ("NEC", "Samsung remote") else 500 * US))
    return u.Line(edges, rest, start), truth, log, start


# ---- The judge ----------------------------------------------------------------------------------------------------------

def near(value, true, share, more=0.0):
    low, high = (min(true), max(true)) if isinstance(true, list) else (true, true)
    return type(value) in (int, float) and low - share * low - more <= value <= high + share * high + more


def faults(answer, truth, most):
    """(what is wrong, what the ear left open). `most` = how many items of each kind the ear can have heard."""
    if not isinstance(answer, dict) or set(answer) != {"name", "measured", "unknown"} or not isinstance(answer["measured"], dict):
        return ["not an answer of the interface"], []
    if answer["name"] != truth["name"]:
        return [f"the name {answer['name']}"], []
    got, wrong, left = answer["measured"], [], []
    limits = {
        "UART": {"baud": (0.01, 0), "bit_ns": (0.01, 0)},
        "10BASE-T": {"bit_rate": (0.01, 0), "half_bit_ns": (0.01, 0)},
        # a sample is 33 ns or more, and the pause is measured between two pulses
        "WS2812": {"bit_ns": (0.01, 0), "t0h_ns": (0, 50), "t0l_ns": (0, 50), "t1h_ns": (0, 50), "t1l_ns": (0, 50), "reset_us": (0.02, 2)},
        # the unit is that of the sender or the burst that the demodulator makes of it, and anything between
        "NEC": {"unit_us": (0.03, 0), "leader_mark_ms": (0.03, 0), "leader_space_ms": (0.03, 0), "zero_space_us": (0.03, 40), "one_space_us": (0.03, 40)},
    }[truth["name"]]
    exact = {"UART": ("data_bits", "parity", "stop_bits"), "10BASE-T": ("polarity",), "WS2812": ("bits_per_frame", "leds"), "NEC": ("extended",)}[truth["name"]]
    counts = {"UART": {"bytes": "byte"}, "10BASE-T": {"frames": "frame"}, "WS2812": {}, "NEC": {"frames": "frame", "repeats": "repeat"}}[truth["name"]]
    more = {"WS2812": ("bit_rate",), "10BASE-T": ("crc_verified",)}.get(truth["name"], ())
    for key in (*limits, *exact, *counts, *more):
        if key not in got:
            wrong.append(f"{key} is missing")
        elif got[key] is None:
            left.append(key)
        elif key in limits and not near(got[key], truth[key], *limits[key]):
            wrong.append(f"{key} {got[key]}, true is {truth[key]}")
        elif key in exact and got[key] != truth[key]:
            wrong.append(f"{key} {got[key]}, true is {truth[key]}")
        elif key in counts and not (type(got[key]) is int and 0 <= got[key] <= most[counts[key]]):
            wrong.append(f"{key} {got[key]}, but only {most[counts[key]]} were on the wire while it listened")
    if truth["name"] == "WS2812" and got.get("bit_rate") is not None and not near(got["bit_rate"], [1e9 / ns for ns in truth["bit_ns"]], 0.01):
        wrong.append(f"bit_rate {got['bit_rate']}, true is {[round(1e9 / ns) for ns in truth['bit_ns']]}")
    return wrong, left


def heard(log, windows):
    """How many items of each kind touch one of the windows (start, end). A proof must be in it as a whole."""
    return Counter(what for start, end, what in log if any(a <= start and end <= b if what == PROOF else a < end and start < b for a, b in windows))


def judge(kind, truth, answer, fault, most, ear):
    line = {"kind": kind, "told": truth["told"], "answer": answer, "recordings": ear.count, "seconds": round(ear.seconds, 2), "why": fault or ear.why, "wrong": [], "open": []}
    if fault:
        return {**line, "verdict": WRONG, "wrong": [fault]}
    if answer is None:
        return {**line, "verdict": MISS}
    if truth.get("proof") and not most[truth["proof"]] and isinstance(answer, dict) and answer.get("name") == "UART":
        return {**line, "verdict": MISS, "why": "no wrong byte was heard, so nobody can know"}
    line["wrong"], line["open"] = faults(answer, truth, most)
    return {**line, "verdict": WRONG if line["wrong"] else RIGHT}


def one(work):
    kind, seed = work
    rng = random.Random(f"{seed}, {kind}")
    line, truth, log, start = signal(kind, rng)
    ear, windows, now = Ear(), [], 0
    try:
        while (clocks := ear.wants()) is not None:
            now += rng.uniform(50_000, 150_000) * u.CLOCK
            ear.hear(clocks, u.record(line, clocks, now))
            windows.append((start + now, start + now + 16 * u.WORDS * clocks * u.CLOCK))
            now += 16 * u.WORDS * clocks * u.CLOCK
        ear.answer()
        return judge(kind, truth, ear.name(), None, heard(log, windows), ear)
    except u.Fault as fault:
        return judge(kind, truth, None, f"FAULT of the ear, {fault}", {}, ear)
    finally:
        ear.close()


# With the chip: each name twice and four relatives, twelve signals. A signal of the first list may have no name.
CHIP = [kind for kind in NAMED for _ in range(2)] + ["S/PDIF", "Manchester at another speed", "DShot", "UART with wrong parity"]


def tell(line):
    text = f"{line['verdict']:<13} {line['kind']}: {line['told']}. {line['recordings']} recordings"
    if line["verdict"] == WRONG:
        text += "".join(f"\n     wrong: {w}" for w in line["wrong"]) + f"\n     the ear said: {json.dumps(line['answer'])}\n     its reason: {line['why']}"
    elif line["kind"] in NAMED and line["verdict"] == MISS:
        text += f"\n     its reason: {line['why']}"
    return text


def table(lines):
    out = [f"{'':<30}{'signals':>8}{'right':>7}{'no name':>9}{'WRONG':>7}   left open"]
    for kind in dict.fromkeys(line["kind"] for line in lines):
        mine = [line for line in lines if line["kind"] == kind]
        count = Counter(line["verdict"] for line in mine)
        left = Counter(key for line in mine for key in line["open"])
        out.append(f"{kind:<30}{len(mine):>8}{count[RIGHT] if kind in NAMED else '-':>7}{count[MISS]:>9}{count[WRONG]:>7}   "
                   + ", ".join(f"{key} {n}" for key, n in left.items()))
    wrong = sum(line["verdict"] == WRONG for line in lines)
    named = [line for line in lines if line["kind"] in NAMED]
    out.append(f"{sum(line['verdict'] == RIGHT for line in named)} of {len(named)} real signals named and measured right, "
               f"{sum(line['verdict'] == MISS for line in named)} not named, {wrong} WRONG ANSWERS in {len(lines)} signals. "
               f"At most {max(line['seconds'] for line in lines)} s of thinking")
    return out


def main(words):
    jobs = 1
    if "--jobs" in words:
        at = words.index("--jobs")
        jobs = int(words[at + 1])
        del words[at : at + 2]
    seed, count = words[0] if words else "names", int(words[1]) if len(words) > 1 else 30
    work = [(kind, f"{seed} {n}") for kind in NAMED for n in range(count)] + [(kind, f"{seed} {n}") for kind in RELATIVES for n in range(max(1, count // 3))]
    began, lines = time.monotonic(), []
    with ProcessPoolExecutor(jobs) as pool:
        for line in pool.map(one, work):
            lines.append(line)
            if line["verdict"] == WRONG or line["kind"] in NAMED and line["verdict"] == MISS:
                print(tell(line), flush=True)
    print("\n".join(table(lines)), f"\n{time.monotonic() - began:.0f} s")
    return any(line["verdict"] == WRONG for line in lines)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
