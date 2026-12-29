# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""ARINC 429 on two wires, A and B. Times are in ps. (1, 0) is a one, (0, 1) a zero and (0, 0) the null between them.

read(a, b, rate)         what the chip sent on each wire, [(ps, level), ...]: a list of Words, or Wrong
wave(values, rate)       a right signal of 32 bit words, a trace for A and one for B. off, shake: errors of the far end.
                         gap: bits of null between words, 4 or more. spoil = (number of the word, "parity", ...)
word(label, data, ...)   the 32 bits of a word. Bit k of ARINC (1 to 32) is bit k - 1 here, and bit 1 is sent first
rate is 100_000 or 12_500, or any speed from 12_000 to 14_500. There is no device: nobody answers on this bus.
Outside the chip: a line driver that makes +10, 0 and -10 V from A and B, and a line receiver that gives A and B back.

ARINC Specification 429 is not public. The numbers come from these public sources, which quote it:
[AEA] Avionics News, July 2008, page 49, figure 2 "ARINC 429 Output Signal Tolerances" (Aircraft Electronics Association)
[CORE] Microsemi HB0088, Core429 v3.13 handbook, sections 3.1.2 and 3.1.3. [HS] Renesas HS-3282, FN2964 rev 2.02
"""

import random
import sys
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import need  # noqa: E402

HIGH_SPEED, LOW_SPEED = 100_000, 12_500  # [CORE] 3.1.2
LOW_RANGE = (12_000, 14_500)             # [AEA]
RATE = 0.01                              # +-1 %, [AEA]. For the low speed we ask the same of the chosen speed
CELL = 0.025                             # +-2.5 % for each bit, "full pulse cycle" of [AEA]
PULSE = 0.05                             # +-5 % for the pulse, which is half a bit, "1st half of pulse" of [AEA]
NULLS = 4                                # bits of null between two words, [CORE] 3.1.2, [HS] page 8
ROUND = 1_000                            # 1 ns, for times that were rounded on the way
GAP_ROOM = 0.01                          # tGAP of [HS] page 10 is 39.6 to 40.4 us at 100 kb/s


class Word(namedtuple("Word", "value start end")):
    """32 bits, the time of its first edge and the end of its last bit."""

    label = property(lambda self: int(f"{self.value & 255:08b}"[::-1], 2))     # its first bit is the highest
    sdi = property(lambda self: self.value >> 8 & 3)
    data = property(lambda self: self.value >> 10 & 0x7FFFF)
    ssm = property(lambda self: self.value >> 29 & 3)


def parity(value):
    """Bit 32 makes the number of ones odd."""
    return 1 - bin(value & 0x7FFFFFFF).count("1") % 2


def word(label, data=0, sdi=0, ssm=0):
    """Label (bits 1 to 8, written in octal like 0o310, its highest digit first on the wire), source or destination
    (9, 10), data (11 to 29, the lowest bit first), sign and status (30, 31) and parity (32). [CORE] 3.1.2 and 3.1.3."""
    if not (0 <= label < 256 and 0 <= sdi < 4 and 0 <= data < 1 << 19 and 0 <= ssm < 4):
        raise ValueError("a field is too large")
    value = int(f"{label:08b}"[::-1], 2) | sdi << 8 | data << 10 | ssm << 29
    return value | parity(value) << 31


def check_rate(rate):
    if rate != HIGH_SPEED and not LOW_RANGE[0] <= rate <= LOW_RANGE[1]:
        raise ValueError("the speed is 100 kb/s or 12 to 14.5 kb/s")
    return 1e12 / rate


def most_shake(rate, off=0.0):
    """How far every edge may move so that each bit and each pulse stays inside its limits, in ps."""
    return min((CELL - abs(off)) * 1e12 / rate, (PULSE - abs(off)) * 0.5e12 / rate) / 2


# ---- Speaking ----------------------------------------------------------------------------------

def wave(values, rate=HIGH_SPEED, off=0.0, shake=0, gap=NULLS, lead=None, rng=None, spoil=None, beyond=False):
    """Words after a silence of `lead` ps. off: so much faster, up to 0.01. shake: every edge moves by up to so many
    ps, see most_shake. The parity bit is sent as it is in the values.

    spoil: "parity", "short" (31 bits), "long" (33 bits), "no null" (a bit that does not return to zero), "both" (A and B
    high at once), "gap" (one bit of null after that word) or "narrow" (a pulse of a quarter of a bit)."""
    cell = check_rate(rate) / (1 + off)
    if not beyond and not (abs(off) <= RATE and 0 <= shake <= most_shake(rate, off) + 1 and gap >= NULLS):
        raise ValueError("outside of the specification")
    rng = rng or random.Random(0)
    move = lambda: rng.uniform(-shake, shake)
    t = 10 * cell if lead is None else lead
    a, b = [(0, 0)], [(0, 0)]
    for n, value in enumerate(values):
        wrong = spoil[1] if spoil and spoil[0] == n else None
        bits = [value >> k & 1 for k in range(32)]
        if wrong == "parity":
            bits[31] ^= 1
        bits = bits[:31] if wrong == "short" else bits + [0] if wrong == "long" else bits
        for k, bit in enumerate(bits):
            wire, other = (a, b) if bit else (b, a)
            width = {"narrow": 0.25, "no null": 1.0}.get(wrong if k == 9 else None, 0.5)
            up, down = round(t + move()), round(t + width * cell + (0 if width == 1 else move()))
            wire += [(up, 1), (down, 0)]
            if wrong == "both" and k == 9:
                other += [(up, 1), (down, 0)]
            t += cell
        rest = cell * gap if beyond else max(cell * gap, NULLS * (1 - GAP_ROOM) * 1e12 / rate + abs(1e12 / rate - cell) + 2 * shake + 1)
        t += cell if wrong == "gap" else rest              # a fast sender still leaves the 4 bits of null
    return a, b


# ---- Reading -----------------------------------------------------------------------------------

def pulses(a, b):
    """[(start, end, bit), ...] from the traces of both wires."""
    found = []
    for bit, trace in ((1, a), (0, b)):
        need(trace[0][1] == 0, "a wire is high before the first word")
        need(trace[-1][1] == 0, "a wire stays high after the last word")
        rises = [ps for (ps, level), (_, before) in zip(trace[1:], trace) if level and not before]
        falls = [ps for (ps, level), (_, before) in zip(trace[1:], trace) if before and not level]
        found += [(up, down, bit) for up, down in zip(rises, falls)]
    found.sort()
    for (_, end, _), (start, _, _) in zip(found, found[1:]):
        need(start >= end, f"both wires are high at {start / 1e6:.2f} us")
        need(start > end, f"no null between two bits at {start / 1e6:.2f} us")
    return found


def read(a, b, rate=HIGH_SPEED, odd=True):
    """Every word in the traces. odd=False leaves out the parity check, for words whose bit 32 is data."""
    cell = check_rate(rate)
    groups = []
    for pulse in pulses(a, b):
        start, end, _ = pulse
        need(abs(end - start - cell / 2) <= PULSE * cell / 2 + ROUND,
             f"a pulse of {(end - start) / 1e6:.3f} us at {start / 1e6:.2f} us, {cell / 2e6:.3f} +-5 % is asked")
        since = start - groups[-1][-1][0] if groups else None
        if since is None or since > 1.5 * cell:
            if groups:
                null = (since - cell) / cell
                need(null >= NULLS * (1 - GAP_ROOM), f"{null:.2f} bits of null at {start / 1e6:.2f} us, 4 are asked between words")
            groups.append([pulse])
        else:
            need(abs(since - cell) <= CELL * cell + ROUND,
                 f"a bit of {since / 1e6:.3f} us at {start / 1e6:.2f} us, {cell / 1e6:.3f} +-2.5 % is asked")
            groups[-1].append(pulse)
    words = []
    for group in groups:
        need(len(group) == 32, f"a word of {len(group)} bits")
        mean = (group[-1][0] - group[0][0]) / 31
        room = RATE + CELL / 31                            # both ends of the word may move as far as one bit allows
        need(abs(cell / mean - 1) <= room, f"{1e9 / mean:.2f} kb/s is more than 1 % off")
        value = sum(bit << k for k, (_, _, bit) in enumerate(group))
        need(not odd or value >> 31 == parity(value), f"word {len(words)} ({value:08x}) has even parity")
        words.append(Word(value, group[0][0], round(group[-1][0] + mean)))
    return words
