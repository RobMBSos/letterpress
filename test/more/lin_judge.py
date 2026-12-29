# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""LIN 2.2A at 19200 baud, logic side of an external LIN transceiver.
wave(identifier, data=None, ppm=0, jitter=lambda: 0, spoil=False, reply_ppm=0)
-> edges from break. None sends header only. reply_ppm relative to commander.
read(bus, header=False) -> (six-bit identifier, bytes or None). Idle high.
Device(identifier, data, missing=False, spoil=False, ppm=0, jitter=lambda: 0)
answers one header. step(ps, commander_level) -> 0/1/None. Call on changes
and at .due (ps or None). Positive ppm faster. jitter() adds ps per edge.
"""

from collections import deque

from standards import Wrong, bits_of, bytes_of, need

# LIN Specification Package 2.2A, 31 Dec 2010. Sections 2.3.1.1-5:
# break, delimiter, sync, PID equations (1)-(2), bytes and checksum.
# Only signal-carrying identifiers. Diagnostic frames use a different sum.
# Section 6.3, tables 6.1 and 6.2: master <0.5%, synced slave <2%.
# The requested 19200 is within the 1 to 20 kbit/s range.
BIT = 1e12 / 19200
# Additional test choice for residual edge jitter relative to a byte start.
SHAKE = BIT * 0.01


def pid(identifier):
    need(0 <= identifier < 60, "expected a LIN signal identifier")
    a, b, c, d, e, f = bits_of([identifier])[:6]
    return identifier | (a ^ b ^ c ^ e) << 6 | (1 ^ b ^ d ^ e ^ f) << 7


def checksum(protected, data):
    total = protected
    for byte in data:
        total += byte
        if total >= 256:
            total -= 255
    return 255 - total


def serial(data, start, bit, jitter):
    edges = []
    level = 1
    for n, byte in enumerate(data):
        for j, b in enumerate([0] + bits_of([byte]) + [1]):
            if b != level:
                edges.append((round(start + (10 * n + j) * bit + (jitter() if edges else 0)), b))
                level = b
    return edges


def answer(identifier, data, start, bit, jitter, spoil):
    need(1 <= len(data) <= 8, "expected 1 to 8 LIN bytes")
    check = checksum(pid(identifier), data) ^ spoil
    return serial([*data, check], start, bit, jitter)


def wave(identifier, data=None, ppm=0, jitter=lambda: 0, spoil=False, reply_ppm=0):
    bit = BIT / (1 + ppm / 1e6)
    # One extra bit each for the break and delimiter so a fast commander
    # still meets both nominal minima. One bit of response space.
    edges = [(0, 0), (round(14 * bit + jitter()), 1)]
    edges += serial([0x55, pid(identifier)], 16 * bit, bit, jitter)
    if data is not None:
        edges += answer(identifier, data, 37 * bit, bit / (1 + reply_ppm / 1e6), jitter, spoil)
    return edges


def read(bus, header=False):
    if bus and bus[0][1] == 1:
        bus = bus[1:]
    need(len(bus) >= 14 and len(bus) % 2 == 0, "short LIN header or missing stop")
    for k, (t, level) in enumerate(bus):
        need(level == k % 2 and (not k or t > bus[k - 1][0]), "invalid LIN edges")
    need(bus[1][0] - bus[0][0] >= 13 * BIT - 1, "short LIN break")
    need(bus[2][0] - bus[1][0] >= BIT - 1, "short break delimiter")
    # Section 6.4.2, measure the five falling edges of sync.
    master = (bus[10][0] - bus[2][0]) / 8
    need(abs(BIT / master - 1) < 0.005, "LIN sync rate outside 0.5 percent")
    index = 2

    def byte(reply=False):
        nonlocal index
        need(index < len(bus) and bus[index][1] == 0, "missing LIN start")
        start = bus[index][0]
        lo, hi = (master / 1.02, master / 0.98) if reply else (master, master)
        cells, prev = [], 1
        while index < len(bus):
            t, level = bus[index]
            delta = t - start
            k = round(delta / master)
            if k >= 10:
                break
            need(k >= len(cells), "LIN glitch inside a bit")
            if k:
                lo = max(lo, (delta - SHAKE) / k)
                hi = min(hi, (delta + SHAKE) / k)
                need(lo <= hi, "LIN edge outside bit timing")
            cells.extend([prev] * (k - len(cells)) + [level])
            prev = level
            index += 1
        need(prev == 1, "missing LIN stop bit")
        cells.extend([prev] * (10 - len(cells)))
        end = start + 10 * lo
        if index < len(bus):
            need(bus[index][0] >= end - SHAKE, "short LIN stop bit")
        return bytes_of(cells[1:9])[0], end

    sync, _ = byte()
    need(sync == 0x55, "wrong LIN sync")
    protected, end = byte()
    identifier = protected & 63
    need(pid(identifier) == protected, "wrong LIN identifier parity")
    # Section 2.3.2, equations (3)-(8), including response and inter-byte spaces.
    need(end - bus[0][0] <= 1.4 * 34 * BIT + 2, "LIN header too long")
    if header:
        need(index == len(bus), "unexpected LIN response")
        return identifier, None
    data = bytearray()
    while index < len(bus):
        value, finish = byte(True)
        data.append(value)
        need(len(data) <= 9, "long LIN response")
    need(len(data) >= 2, "missing LIN data or check sum")
    need(finish - end <= 1.4 * 10 * len(data) * BIT + 2, "LIN response too long")
    check = data.pop()
    need(check == checksum(protected, data), "wrong enhanced LIN check sum")
    return identifier, bytes(data)


class Device:
    """Respond after one bit of space, with the rate measured on sync."""

    def __init__(self, identifier, data, missing=False, spoil=False, ppm=0, jitter=lambda: 0):
        self.identifier, self.data = identifier, data
        self.missing, self.spoil, self.ppm, self.jitter = missing, spoil, ppm, jitter
        self.due, self.drive, self.last = None, None, 1
        self.header, self.pending = [], deque()
        self.done = False

    def step(self, ps, levels):
        if not self.done and levels != self.last:
            self.header.append((ps, levels))
            self.last = levels
            if len(self.header) == 13:                    # start bit of PID
                self.bit = (self.header[10][0] - self.header[2][0]) / 8
                self.due = ps + round(11 * self.bit)
        if not self.done and self.due is not None and ps >= self.due:
            self.done = True
            try:
                identifier, _ = read(self.header, header=True)
            except Wrong:
                identifier = None
            if not self.missing and identifier == self.identifier:
                bit = self.bit / (1 + self.ppm / 1e6)
                self.pending.extend(answer(identifier, self.data, self.due, bit, self.jitter, self.spoil))
                self.pending.append((self.due + round(10 * (len(self.data) + 1) * bit), None))
            self.due = self.pending[0][0] if self.pending else None
        while self.pending and ps >= self.due:
            _, self.drive = self.pending.popleft()
            self.due = self.pending[0][0] if self.pending else None
        return self.drive
