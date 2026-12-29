# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Clause 22. wave(op, phy, reg, data, ppm=0, jitter=lambda: 0, delay=20000)
-> (mdc, mdio), initial (0,1) then edges. op='read' or 'write', data=16 bits.
read(mdc, mdio) -> (op, phy, reg, data) for one full frame on the pulled-up bus.
Device(phy, registers={}, missing=False, delay=20000).step(ps, (mdc, sta))
-> PHY drive 0/1/None. sta is controller drive, None when released. Call at
edges and .due (ps or None). .registers is a dict. No check sum on this bus.
All times in ps. Positive ppm faster (2.5 MHz max), jitter() adds ps per edge.
"""

from bisect import bisect_left

from standards import Wrong, need, number

# IEEE 802.3 clause 22.2.2 (MDC, MDIO), 22.2.4 (management frame)
# and 22.3.4 (timing). Public frame reference: TI DP83848I section
# 6.4.3.2, table 6-4, figures 6-2 and 6-3. Use the original MDC limits
# even with faster PHYs. The 10 ns setup and hold also appear in TI
# T2.3.2 and T2.3.3. The generic PHY can take up to 300 ns after a rise.
PERIOD, HALF_MIN = 400_000, 160_000
SETUP, HOLD, VALID = 10_000, 10_000, 300_000
# MDC has no minimum rate. Here require the requested speed within 1% on
# average, a bench choice. Capture exactly 32 preamble clocks and 32 more.
OP = {"write": [0, 1], "read": [1, 0]}


def wave(op, phy, reg, data, ppm=0, jitter=lambda: 0, delay=20_000):
    need(op in OP and 0 <= phy < 32 and 0 <= reg < 32 and 0 <= data < 65536, "bad MDIO fields")
    bits = [1] * 32 + [0, 1] + OP[op] + number(phy, 5) + number(reg, 5) + [1, 0] + number(data, 16)
    clock, line = [(0, 0)], [(0, 1)]
    period = PERIOD / (1 + ppm / 1e6)
    for k, bit in enumerate(bits):
        if line[-1][1] != bit:
            at = clock[-2][0] + delay if op == "read" and k >= 47 else k * period
            line.append((round(at + jitter()), bit))
        clock.extend([(round((k + 0.5) * period + jitter()), 1), (round((k + 1) * period + jitter()), 0)])
    if not bits[-1]:
        release = clock[-2][0] + delay if op == "read" else clock[-1][0]
        line.append((round(release + jitter()), 1))
    return clock, line


def fields(bits):
    need(bits[:32] == [1] * 32, "wrong MDIO preamble")
    need(bits[32:34] == [0, 1], "wrong clause 22 start")
    need(bits[34:36] in OP.values(), "invalid MDIO operation")
    return ("read" if bits[34] else "write", value(bits[36:41]), value(bits[41:46]))


def value(bits):
    return sum(bit << k for k, bit in enumerate(reversed(bits)))


def read(mdc, mdio):
    need(len(mdc) == 129, "expected 64 MDC cycles")
    need(mdio and mdio[0][1] == mdio[-1][1] == 1, "MDIO must idle high")
    for wire, first in ((mdc, 0), (mdio, 1)):
        for k, (t, level) in enumerate(wire):
            need(level == (first ^ (k % 2)), "missing or repeated MDIO or MDC edge")
            need(k == 0 or t > wire[k - 1][0], "edges out of order")
    rises = [t for t, _ in mdc[1::2]]
    for (a, _), (b, _) in zip(mdc, mdc[1:]):
        need(b - a >= HALF_MIN, "short MDC high or low")
    for a, b in zip(rises, rises[1:]):
        need(b - a >= PERIOD, "MDC exceeds 2.5 MHz")
    need((rises[-1] - rises[0]) * 0.99 <= 63 * PERIOD + 1, "average MDC rate below test range")
    times = [t for t, _ in mdio]
    need(times[0] <= rises[0], "missing initial MDIO level")
    # Sample immediately before the edge. A PHY with zero delay may
    # already be driving the next bit at that timestamp.
    samples = [bisect_left(times, t, lo=1) for t in rises]
    bits = [mdio[j - 1][1] for j in samples]
    op, phy, reg = fields(bits)
    need(bits[46:48] == [1, 0], "bad turnaround or absent PHY")
    need(samples[0] == 1, "unexpected MDIO pulse before preamble")
    for k, (t, j) in enumerate(zip(rises, samples)):
        after = samples[k + 1] if k < 63 else len(times)
        need(after - j <= 1, "extra MDIO pulse between samples")
        if j > 1:
            need(t - times[j - 1] >= SETUP, "short MDIO setup")
        if op == "read" and k >= 46:
            need(after == j or times[j] - t <= VALID, "late PHY data")
        elif j < len(times):
            need(times[j] - t >= HOLD, "short MDIO hold")
    return op, phy, reg, value(bits[48:])


class Device:
    """One PHY. Launch turnaround, data and release from successive rising edges."""

    def __init__(self, phy, registers=None, missing=False, delay=20_000):
        need(0 <= delay <= VALID, "PHY delay outside clause 22")
        self.phy, self.registers = phy, dict(registers or {})
        self.missing, self.delay = missing, delay
        self.clock, self.bits, self.drive, self.due = 0, [], None, None

    def step(self, ps, levels):
        clock, sta = levels
        if self.due is not None and ps >= self.due:
            self.drive, self.due = self.next, None
        if len(self.bits) >= 47 and self.op == "read":
            need(sta is None, "controller drives during MDIO read")
        if clock and not self.clock:
            self.bits.append(1 if sta is None else sta)
            n = len(self.bits)
            if n == 46:
                self.op, self.address, self.reg = fields(self.bits)
                self.selected = self.address == self.phy and not self.missing
            if n >= 47 and self.op == "read":
                need(sta is None, "controller drives during MDIO read")
                if self.selected:
                    data = self.registers.get(self.reg, 0)
                    self.next = ([0] + number(data, 16) + [None])[n - 47]
                    self.due = ps + self.delay
                    if not self.delay:
                        self.drive, self.due = self.next, None
            if n == 64:
                if self.op == "write":
                    need(self.bits[46:48] == [1, 0], "bad write turnaround")
                    if self.selected:
                        self.registers[self.reg] = value(self.bits[48:])
                self.bits = []
        self.clock = clock
        return self.drive
