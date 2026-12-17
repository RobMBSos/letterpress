# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Alphabets: drawings of letters, the spelling table and the margin between letters."""

LEVELS = {"0": 0, "1": 1, "x": 2, "w": 3}
NONE = 15  # a pin field that names no pin


def letter(a, b, length):
    """Four configuration words for one letter. Drawings read left to right in time.

    A drawing shorter than the letter repeats its last tick. Ticks past the end are x.
    """
    words = 0
    for wire, drawing in enumerate((a, b)):
        drawing = drawing.ljust(length, drawing[-1])
        if len(drawing) != length:
            raise ValueError(f"'{drawing}' has {len(drawing)} ticks, the letter has {length}")
        value = sum(LEVELS[c] << 2 * (length - 1 - k) for k, c in enumerate(drawing))
        value |= sum(2 << 2 * k for k in range(length, 16))
        words |= value << 32 * wire
    return [words >> 16 * k & 0xFFFF for k in range(4)]


def distance(p, q, length, mask=0xFFFFFFFF):
    """Ticks in which two letters must differ when one of them is heard as drawn."""
    count = 0
    for wire in (0, 1):
        one, two = (d[wire].ljust(length, d[wire][-1]) for d in (p, q))
        for k in range(length):
            seen = mask >> (16 * wire + length - 1 - k) & 1
            count += seen and one[k] in "01" and two[k] in "01" and one[k] != two[k]
    return count


def margin(letters, length, mask=0xFFFFFFFF, mute=()):
    """Wrong ticks that every audible letter survives: the proof in fv/ uses this number."""
    live = [d for i, d in enumerate(letters) if d and i not in mute]
    gaps = [distance(p, q, length, mask) for i, p in enumerate(live) for q in live[i + 1 :]]
    return (min(gaps) - 1) // 2 if gaps else length


def rate(ticks_per_second, clock=60e6):
    """The rate word: ticks per clock in 1/65536. One tick on every clock is 0."""
    word = round(ticks_per_second / clock * 65536)
    if word >= 65536:
        return 0
    if word < 1:
        raise ValueError("the tick rate is too low")
    return word


def voice(
    length, letters, table, rate=0, most=1, track=True, drain=(False, False), ticks="rate",
    msb=False, crc_inv=False, say=(NONE, NONE), hear=(NONE, NONE), poly=0, residue=0, lag=3,
    tick_pin=0, brk=None, mask=0xFFFFFFFF, mute=(), calm=0,
):  # fmt: skip
    """The 59 configuration words of one voice."""
    m = [0] * 59
    for i in range(8):
        drawn = letters[i] if i < len(letters) and letters[i] else letters[0]
        m[4 * i : 4 * i + 4] = letter(*drawn, length)
    for s, (l0, n0, l1, n1, take) in enumerate(table):
        m[32 + s] = take << 14 | n1 << 10 | l1 << 7 | n0 << 3 | l0
    m[48] = rate
    m[49] = (
        (length - 1) | most << 4 | track << 8 | drain[0] << 9 | drain[1] << 10
        | ("rate", "rise", "fall", "both").index(ticks) << 11 | msb << 13 | crc_inv << 14
    )  # fmt: skip
    m[50] = say[0] | say[1] << 4 | hear[0] << 8 | hear[1] << 12
    m[51], m[52] = poly & 0xFFFF, poly >> 16
    m[53] = tick_pin | lag << 4
    if brk:  # ("rise", pin) or ("edge", pin): an edge of the pin while the tick pin is high
        m[53] |= brk[1] << 10 | 1 << 14 | (brk[0] == "edge") << 15
    m[54], m[55] = residue & 0xFFFF, residue >> 16
    m[56], m[57] = mask & 0xFFFF, mask >> 16
    m[58] = sum(1 << i for i, d in enumerate(letters) if d and i not in mute) | calm << 8
    return m


PLAIN = [(0, 0, 1, 0, 1)]  # letter 0 is a zero, letter 1 is a one


def usb_table():
    """NRZI with a stuffed zero after six ones. State = 8 x level + ones so far."""
    table = [(0, 0, 0, 0, 0)] * 16
    for level in (0, 1):
        for ones in range(7):
            flip = (1 - level, 8 * (1 - level))
            stay = (level, 8 * level + ones + 1)
            table[8 * level + ones] = (*flip, *stay, 1) if ones < 6 else (*flip, *flip, 0)
    return table
