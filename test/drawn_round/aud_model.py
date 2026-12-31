# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""SH7058 Rev. 3.0 sections 20.2-3 and fig. 27.26. Branch trace only.
Samples (ps, AUDCK | /AUDSYNC << 1 | AUDATA << 2). Start and finish idle
with clock low. Integers are destinations. (destination, count) sends only
count nibbles before a new command interrupts that transfer.
"""

from standards import need

IDLE = 3 << 2 | 2
LENGTHS = (1, 2, 4, 8)


def width(previous, address):
    need(0 <= address < 1 << 32, "address out of range")
    return next(n for n in LENGTHS if previous >> (4 * n) == address >> (4 * n))


def wave(branches, period=80_000, high=40_000, delay=20_000):
    symbols = [IDLE]
    previous = 0
    for item in branches:
        address = item if isinstance(item, int) else item[0]
        n = width(previous, address)
        count = n if isinstance(item, int) else item[1]
        need(0 <= count <= n, "bad branch length")
        symbols.append((8 + LENGTHS.index(n)) << 2 | 2)
        symbols.extend(((address >> (4 * i)) & 15) << 2 for i in range(count))
        if count == n:
            previous = address
    symbols.extend([IDLE, IDLE])
    pins = {0: IDLE}
    last = IDLE
    for i, symbol in enumerate(symbols, 1):
        t = i * period
        pins[t] = last | 1
        pins[t + high] = symbol if high >= delay else last
        pins[t + delay] = symbol | int(delay < high)
        last = symbol
    pins[(len(symbols) + 1) * period] = IDLE
    return [(t, pins[t]) for t in sorted(pins)]


def check_clock(rise, fall, end):
    cycle = end - rise
    need(50_000 <= cycle <= 100_000, f"AUDCK period {cycle} ps")
    need(2 * cycle <= 5 * (fall - rise) <= 3 * cycle, "AUDCK duty")


def read(edges):
    """Include observation through the end of the last idle cycle."""
    need(edges and edges[0][1] == IDLE, "expected idle before trace")
    rise = None
    changed = 0
    fall = None
    symbols = []
    for (prev, a), (t, b) in zip(edges, edges[1:]):
        need(prev < t and 0 <= b < 64, "bad AUD sample")
        if (a ^ b) & 1:
            if b & 1:
                if rise is not None:
                    check_clock(rise, fall, t)
                rise = t
                changed = 0
                symbols.append(a >> 1)  # previous value, including at zero delay
            else:
                fall = t
        if (a ^ b) >> 1:
            need(rise is not None and t - rise <= 40_000, f"AUD output delay at {t} ps")
            need(not changed & (a ^ b), "AUD output glitch")
            changed |= (a ^ b) & ~1
    need(edges[-1][1] == IDLE and symbols and symbols[-1] == IDLE >> 1, "cut trace")
    check_clock(rise, fall, edges[-1][0])
    complete = []
    base = n = count = 0
    for symbol in symbols:
        nibble = symbol >> 1
        if symbol & 1:
            if nibble == 3:
                need(count == n, "idle interrupted a branch")
                n = 0
            else:
                need(8 <= nibble <= 11, f"unknown AUD command {nibble}")
                n = LENGTHS[nibble - 8]
            value = count = 0
        else:
            need(count < n, "unexpected address nibble")
            value |= nibble << (4 * count)
            count += 1
            if count == n:
                address = base >> (4 * n) << (4 * n) | value
                need(width(base, address) == n, "wrong address compression")
                complete.append(address)
                base = address
    return complete


def device(edges):
    """Trace probe reporting only fully transferred branch addresses."""
    return read(edges)
