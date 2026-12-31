# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Siemens SDA 2506-5, June 1994, pp. 16-17, 21, 23-24.

Trace samples (ps, CLK | D << 1 | /CE << 2 | controller drives D << 3).
D is the bus including pull-up. A controller may release to send a one.
Device.step(ps, clk, ce, drive) takes drive 0, 1 or None for release.
Call on changes and at .due. It returns 0 or None (open drain).
Memory is a 128-byte iterable, erased if omitted. Transactions are
(operation, address, byte), with None as the erase byte. For wave(),
use ("read", address, None) or ("both", address, byte) for a read or
an erase then write without reloading. All times are in ps.
"""

from standards import need

US = 1_000_000
HD = 2_500_000
CE = 5 * US
ERASED = bytes([255]) * 128


class Device:
    def __init__(self, initial=ERASED):
        self.memory = bytearray(initial)
        need(len(self.memory) == 128, "expected 128 bytes")
        self.transactions = []
        self.command = []
        self.retained = None
        self.clk, self.ce, self.drive = 0, 1, None
        self.time = self.clock_time = self.select_time = self.data_time = None
        self.due = self.output = None
        self.mode = None

    def select(self, d):
        if self.command:
            n = len(self.command)
            need(n in (8, 16), f"command has {n} bits")
            value = sum(b << i for i, b in enumerate(self.command))
            self.byte = value & 255 if n == 16 else None
            self.address = value >> (n - 8) & 127
            program = self.command[-1]
            need(program or n == 8, "long read command")
        else:
            need(self.retained is not None and not d, "missing command")
            self.address, self.byte = self.retained
            program = True
        self.retained = None
        self.command.clear()
        self.mode = ("erase" if d else "write") if program else "read"
        need(self.mode != "write" or self.byte is not None, "write missing data")
        self.count = 0

    def finish(self, t):
        if self.mode == "read":
            need(self.count == 8 and self.due is None, "incomplete read")
            data = self.memory[self.address]
            self.output = None
        else:
            need(self.count == 1, "expected one program pulse")
            need(10_000 * US <= t - self.clock_time <= 20_000 * US, "program duration")
            if self.mode == "erase":
                self.memory[self.address] = 255
                if self.byte is not None:
                    self.retained = self.address, self.byte
                data = None
            else:
                self.memory[self.address] &= self.byte
                data = self.byte
        self.transactions.append((self.mode, self.address, data))
        self.mode = None

    def step(self, ps, clk, ce, drive):
        need(clk in (0, 1) and ce in (0, 1) and drive in (None, 0, 1), "bad EEPROM pins")
        first = self.time is None
        if first:
            need(not clk and ce, "expected deselected, clock low")
            self.clock_time = self.select_time = self.data_time = ps
        else:
            need(ps > self.time, "samples out of order")
        self.time = ps
        if self.due is not None:
            need(ps <= self.due, "missed data delay")
            if ps == self.due:
                bit = self.memory[self.address] >> (self.count - 1) & 1
                self.output = None if bit else 0
                self.due = None
        d = int(drive != 0)
        if d != int(self.drive != 0):
            if not first:
                need(ps - self.select_time >= HD, "D hold after CE")
                if self.ce or self.mode != "read":
                    need(ps - self.clock_time >= HD, "D hold after clock")
            need(not (self.ce and self.clk), "data changed during high")
            if self.mode in ("erase", "write"):
                need(self.count, "program selection changed before start pulse")
            self.data_time = ps
        if ce != self.ce:
            need(not clk and not self.clk and ps - self.clock_time >= CE, "CE to clock")
            need(ps - self.data_time >= HD, "D setup before CE")
            self.select_time = ps
            if ce:
                self.finish(ps)
            else:
                self.select(d)
        if clk != self.clk:
            need(ps - self.select_time >= CE, "clock to CE")
            width = ps - self.clock_time
            if clk:
                need(width >= 5 * US, "short low")
            else:
                need(HD <= width <= 60 * US, "clock high duration")
            if ce:
                # The table and drawing differ. Check the specified
                # falling edge and the command sampled on the rise.
                need(ps - self.data_time >= HD, "D setup before clock")
                if not clk:
                    self.command.append(d)
            elif not clk:
                self.count += 1
                if self.mode == "read":
                    need(self.count <= 8, "extra read clock")
                    self.due = ps + HD
                else:
                    need(self.count == 1, "extra program clock")
            self.clock_time = ps
        if self.mode == "read" and self.count:
            need(drive is None, "controller driving during read")
        self.clk, self.ce, self.drive = clk, ce, drive
        return self.output


def device(initial=ERASED):
    return Device(initial)


def read(edges, initial=ERASED):
    chip = Device(initial)
    for t, pins in edges:
        need(0 <= pins < 16, "bad pins")
        d = pins >> 1 & 1
        drive = d if pins & 8 else None
        while chip.due is not None and chip.due < t:
            output = chip.step(chip.due, chip.clk, chip.ce, chip.drive)
            need(previous == int(output is None), "missing EEPROM edge")
        output = chip.step(t, pins & 1, pins >> 2 & 1, drive)
        need(d == int(output is None and drive != 0), f"wrong data at {t} ps")
        previous = d
    need(chip.transactions and chip.ce and not chip.clk and not chip.command, "cut transaction")
    return chip.transactions


def wave(operations, initial=ERASED, high=5 * US, low=5 * US, program=10_000 * US):
    memory = bytearray(initial)
    edges = [(0, 6)]
    t = 0

    def emit(at, value):
        if value != edges[-1][1]:
            edges.append((at, value))

    for op, address, byte in operations:
        need(0 <= address < 128 and op in ("read", "erase", "write", "both"), "bad request")
        data = [byte] if op in ("write", "both") else []
        for field in data + [address | (op != "read") << 7]:
            for i in range(8):
                pins = 12 | ((field >> i & 1) << 1)
                emit(t + HD, pins)
                emit(t + low, pins | 1)
                t += low + high
                emit(t, pins)
        for action in (("erase", "write") if op == "both" else (op,)):
            pins = {"read": 2, "erase": 10, "write": 8}[action]
            emit(t + HD, pins | 4)
            t += CE
            emit(t, pins)
            if action == "read":
                for i in range(8):
                    emit(t + low, pins | 1)
                    t += low + high
                    emit(t, pins)
                    pins = (memory[address] >> i & 1) << 1
                    emit(t + HD, pins)
                t += CE
                emit(t, 6)
            else:
                emit(t + CE, pins | 1)
                t += CE + high
                emit(t, pins)
                t += program
                emit(t, pins | 4)
                if action == "erase":
                    memory[address] = 255
                else:
                    memory[address] &= byte
    return edges + [(t + CE, edges[-1][1])]
