# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""UM10204 rev. 7.0. Open-drain pins use 1 for release. Times in ns."""

from collections import namedtuple


class Wrong(ValueError):
    pass


# Table 11. No rounding to the clock used by either peer.
Timing = namedtuple("Timing", "period low high hold restart stop free setup valid")
TIMES = {
    100: Timing(10000, 4700, 4000, 4000, 4700, 4000, 4700, 250, 3450),
    400: Timing(2500, 1300, 600, 600, 600, 600, 1300, 100, 900),
    1000: Timing(1000, 500, 260, 260, 260, 260, 500, 50, 450),
}


def require(ok, message):
    if not ok:
        raise Wrong(message)


def open_drain(value, enable):
    require(not (value & enable), "actively drove a one")
    return ~enable


class Monitor:
    """Feed resolved edges in order. Include idle before S and notify stretches on SCL rise."""

    def __init__(self, khz, now=0):
        self.t = TIMES[khz]
        self.scl = self.sda = 1
        self.last = self.change = self.rise = self.free = now
        self.start = self.fall = self.period = None
        self.bits = []
        self.events = []
        self.active = False
        self.periods = []

    def edge(self, now, scl, sda, stretched=False):
        def minimum(start, limit, name):
            require(now - start >= limit, f"{name} {now - start} < {limit} ns at {now}")

        t = self.t
        require(now >= self.last, "time went backwards")
        self.last = now
        if scl != self.scl and sda != self.sda:
            # At zero hold, SCL falls first. A simultaneous rise lacks setup.
            require(not scl, "no data setup")
            self.edge(now, 0, self.sda)
        if sda != self.sda:
            self.change = now
            if scl:
                require(self.start is None, "no clock after START")
                if self.active:
                    require(not self.bits and self.events[-1] not in ("S", "Sr"),
                            "incomplete byte or ACK")
                    minimum(self.rise, t.stop if sda else t.restart,
                            "STOP setup" if sda else "Sr setup")
                else:
                    require(not sda, "STOP without START")
                    minimum(self.free, t.free, "bus free")
                self.events.append("P" if sda else "Sr" if self.active else "S")
                self.active = not sda
                self.start = None if sda else now
                self.free = now
                self.period = None
        if scl != self.scl:
            require(self.active, "clock outside transfer")
            if scl:
                minimum(self.fall, t.low, "LOW")
                minimum(self.change, t.setup, "data setup")
                if self.period is not None:
                    minimum(self.period, t.period, "period")
                    self.periods.append(now - self.period)
                self.period = self.rise = now
                self.stretched = stretched
            elif self.start is not None:
                minimum(self.start, t.hold, "START hold")
                self.start = None
            else:
                # A rise followed by START or STOP was a setup phase, not data.
                minimum(self.rise, t.high, "HIGH")
                if not self.stretched:
                    name = "ACK" if len(self.bits) == 8 else "data"
                    require(self.change - self.fall <= t.valid, f"{name} valid late at {now}")
                self.bits.append(sda)
                if len(self.bits) == 9:
                    byte = sum(b << (7 - i) for i, b in enumerate(self.bits[:8]))
                    self.events.append((byte, self.bits[8] == 0))
                    self.bits.clear()
            if not scl:
                self.fall = now
        self.scl, self.sda = scl, sda

    def finish(self):
        require(self.events and not self.active and self.scl and self.sda, "missing STOP")
        return self.events


class Registers:
    """Target driven only by observed edges and elapsed time.

    On each falling edge, schedule the next data drive and optional SCL hold.
    A stretch map is keyed by clock number from START (first address bit = 1).
    """

    def __init__(self, address, memory, delay=200, stretches=None, nack=None):
        self.address = address
        self.memory = bytearray(memory)
        self.pointer = 0
        self.writes = []
        self.delay = delay
        self.stretches = stretches or {}
        self.nack = nack
        self.scl = self.sda = self.drive = 1
        self.release = self.due = None
        self.phase = "idle"

    def pins(self, now):
        if self.release is not None and now >= self.release:
            self.release = None
        if self.due is not None and now >= self.due:
            self.drive = self.next_bit
            self.due = None
        return int(self.release is None), self.drive

    def edge(self, now, scl, sda):
        if scl and self.scl and sda != self.sda:
            self.phase = "idle" if sda else "address"
            self.count = self.shift = self.clock = self.index = 0
            self.due = None
            self.drive = 1
        elif self.phase != "idle" and scl != self.scl:
            if scl:
                if self.count < 8:
                    self.shift = (self.shift << 1) | sda
                    self.count += 1
                else:
                    self._ack(sda)
                    self.count = self.shift = 0
            else:
                self.clock += 1
                self.next_bit = 1
                if self.phase != "ignore":
                    hold = self.stretches.get(self.clock, 0)
                    if hold:
                        self.release = now + hold
                if self.count == 8:
                    if self.phase == "address":
                        self.next_bit = int(self.address != self.shift >> 1)
                    if self.phase == "write":
                        self.next_bit = int(self.index == self.nack)
                elif self.phase == "read":
                    self.next_bit = self.memory[self.pointer] >> (7 - self.count) & 1
                self.due = now + self.delay
        self.scl, self.sda = scl, sda

    def _ack(self, sda):
        if self.phase == "address":
            if self.address != self.shift >> 1 or sda:
                self.phase = "ignore"
            else:
                self.phase = "read" if self.shift & 1 else "write"
        elif self.phase == "write":
            if sda:
                self.phase = "ignore"
            elif not self.index:
                self.pointer = self.shift % len(self.memory)
            else:
                self.writes.append((self.pointer, self.shift))
                self.memory[self.pointer] = self.shift
                self.pointer = (self.pointer + 1) % len(self.memory)
            self.index += 1
        elif self.phase == "read":
            require(self.shift == self.memory[self.pointer], "read bus contention")
            self.pointer = (self.pointer + 1) % len(self.memory)
            if sda:
                self.phase = "ignore"


# Drive the two lines, wait for SCL high if released, hold for ns, send SDA back.
Drive = namedtuple("Drive", "scl sda ns")
Result = namedtuple("Result", "error data")


def controller(khz, address, write=None, read=0, delay=None, low=None):
    """Write (including b'' probe), read, or combine with repeated START."""
    t = TIMES[khz]
    low = t.low if low is None else low
    high = t.period - low
    delay = t.valid if delay is None else delay
    require(write is not None or read > 0, "empty command")
    require(0 <= address < 128, "address")
    data = bytearray()
    last = 0

    def bit(value):
        nonlocal last
        yield Drive(0, last, delay)
        yield Drive(0, value, low - delay)
        last = value
        return (yield Drive(1, value, high))

    def send(byte):
        for shift in range(7, -1, -1):
            sent = byte >> shift & 1
            if (yield from bit(sent)) != sent:
                raise Wrong("arbitration lost")
        return (yield from bit(1)) == 0

    if not (yield Drive(1, 1, t.free)):
        return Result("busy", b"")
    yield Drive(1, 0, t.hold)
    error = None
    if write is not None:
        if not (yield from send(address << 1)):
            error = "write address"
        else:
            for i, byte in enumerate(write):
                if not (yield from send(byte)):
                    error = i
                    break
    if error is None and read:
        if write is not None:
            yield Drive(0, 1, low)
            yield Drive(1, 1, t.restart)
            yield Drive(1, 0, t.hold)
            last = 0
        if not (yield from send(address << 1 | 1)):
            error = "read address"
        else:
            for i in range(read):
                byte = 0
                for _ in range(8):
                    byte = byte * 2 + (yield from bit(1))
                data.append(byte)
                yield from bit(int(i == read - 1))
    yield Drive(0, last, delay)
    yield Drive(0, 0, low - delay)
    yield Drive(1, 0, t.stop)
    yield Drive(1, 1, t.free)
    return Result(error, bytes(data))
