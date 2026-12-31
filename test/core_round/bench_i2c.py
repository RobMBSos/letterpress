# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""UM10204 crossed tests. Use bench_i2c.sh. Time on the pins is in ps."""

from decimal import Decimal
import json
import os
import random
from pathlib import Path

import cocotb
from cocotb.triggers import First, ReadOnly, Timer
from cocotb.utils import get_sim_time

from chip import CONTROL, DATA, MAILBOX
from test import power_up
from core import i2c
from core_round.i2c_model import Monitor, Registers, Result, TIMES, Wrong, controller, open_drain

SEED = os.getenv("CORE_SEED", "core-1")
RATE = int(os.getenv("I2C_KHZ", "400"))
T = TIMES[RATE]
BROKEN = os.getenv("BROKEN") == "yes"
SHORT = os.getenv("GATES") == "yes" or os.getenv("SHORT") == "yes"
TAPES = os.getenv("I2C_TAPES")
ORDER = 384
US = 1000000


def now():
    return get_sim_time("ps")


async def delay(ps):
    await Timer(round(ps), "ps")


def check(ok, message):
    if not ok:
        raise AssertionError(f"{message} at {now()/1000:g} ns")


def expect(got, wanted, label):
    check(got == wanted, f"{label} wanted {str(wanted)[:140]}, got {str(got)[:140]}")


class Board:
    """A wired AND. Driver masks contain ones only on lines pulled low."""

    def __init__(self, dut, chip):
        self.dut, self.chip = dut, chip
        self.master = self.slave = 0

    def drive(self, scl, sda, peer=False):
        mask = 3 ^ (scl | sda << 1)
        if peer:
            self.slave = mask
        else:
            self.master = mask
        self.dut.ext_oe.value = self.master | self.slave

    def levels(self):
        value = int(self.dut.bus.value) & 3
        return value & 1, value >> 1

    def enables(self):
        return int(self.dut.uio_oe.value) & 3

    async def device(self, dev):
        # The target changes drive only within LOW. Keep the two physical
        # drivers separate even when both hold the same wire.
        while True:
            await self.dut.bus.value_change
            c, d = self.levels()
            when = now()/1000
            dev.edge(when, c, d)
            if not c and dev.due is not None:
                self.drive(*dev.pins(when), peer=True)
                due = dev.due
                await delay((due - when)*1000)
                self.drive(*dev.pins(due), peer=True)
                if dev.release is not None:
                    await delay(dev.release*1000 - now())
                    self.drive(*dev.pins(dev.release), peer=True)

    async def play(self, master, first=None):
        step = first or next(master)
        while True:
            self.drive(step.scl, step.sda)
            if step.ns == 0:
                # The next drive shares this falling edge (zero data hold).
                step = master.send(self.levels()[1])
                continue
            until = now() + step.ns * 1000
            await delay(1)
            if step.scl and not self.levels()[0]:
                limit = now() + 500*US
                while not self.levels()[0] and now() < limit:
                    await First(self.dut.bus.value_change, Timer(limit-now(), "ps"))
                check(self.levels()[0], "controller still waiting for SCL")
                until = now() + step.ns * 1000
            await delay(until - now())
            try:
                step = master.send(self.levels()[1])
            except StopIteration as done:
                return done.value


async def load(dut, *roles):
    dut.spi.value = 4
    dut.pull.value = 255
    dut.ext_o.value = dut.ext_oe.value = 0
    chip, _ = await power_up(dut)
    dut.peer_rst_n.value = 0
    run = 0
    for role in roles:
        for thread, source, names, data in role:
            for addr, words in data.items():
                await chip.write(DATA, addr, words)
            await chip.load(thread, source, names)
            run |= 1 << thread
    await chip.run(run)
    await delay(20*US)
    board = Board(dut, chip)
    expect(board.enables(), 0, "idle OE")
    print("I2C", RATE, "kHz seed", SEED, "threads", run, "broken", BROKEN, flush=True)
    return board


class Trace:
    def __init__(self, board, name):
        self.board, self.name = board, name
        self.start = now()
        self.edges = []
        self.samples = []
        self.task = cocotb.start_soon(self.watch())

    async def watch(self):
        b = self.board
        while True:
            await ReadOnly()
            oe = b.enables()
            c, d = b.levels()
            high = int(b.dut.uio_out.value) & oe
            self.samples.append((now(), c, d, oe, high))
            if not self.edges or (c, d) != self.edges[-1][1:3]:
                self.edges.append((now(), c, d, oe))
            await First(b.dut.bus.value_change, b.dut.uio_oe.value_change,
                        b.dut.uio_out.value_change)

    async def stop(self):
        self.task.cancel()
        # First has child tasks. Let cancellation settle before test teardown.
        await delay(1)
        for when, _, _, oe, high in self.samples:
            if high:
                print(self.name, "active high at ns", when/1000, "mask", high)
                open_drain(high, oe)
        expect(self.board.enables(), 0, self.name + " final OE")

    async def verify(self, wanted, role, stretch=False):
        await self.stop()
        if TAPES:
            path = Path(TAPES)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a") as out:
                edges = [(t-self.start, c | d << 1) for t, c, d, _ in self.edges]
                edges.append((now()-self.start+US, 3))
                out.write(json.dumps([self.name, edges, wanted]) + "\n")
        m = Monitor(RATE)
        fall = None
        index = 0
        for t, c, d, oe in self.edges:
            ns = Decimal(t-self.start)/1000
            extended = False
            if c != m.scl and not c:
                fall = ns
            if c != m.scl and c:
                low = ns - fall
                # A low exceeding the longest low at the requested rate
                # is an extension. Table 11 still requires the setup time.
                extended = low > T.period - T.high or (stretch and low > T.low)
                if role == "target" and RATE == 100 and stretch and low > T.low:
                    print("Standard stretched ACK setup ns", ns - m.change)
                    check(ns - m.change >= 1250, "table 11 note 4, ACK setup below 1250 ns")
                if index < len(wanted) and isinstance(wanted[index], tuple):
                    ack = len(m.bits) == 8
                    # Check release even when the receiver hides an illegal low.
                    if role == "controller" and (ack != reading):
                        check(not (oe & 2), f"{self.name} held SDA on target bit at {ns} ns")
                    if role == "target" and (ack == reading):
                        check(not (oe & 2), f"{self.name} held SDA on host bit at {ns} ns")
            if c and m.scl and d != m.sda and not d:
                reading = False
            try:
                m.edge(ns, c, d, extended)
            except Wrong as e:
                raise Wrong(f"{self.name} at {ns} ns, LOW began {fall}, "
                            f"last SDA {m.change}, {e}") from e
            if len(m.events) > index:
                if index and m.events[index-1] in ("S", "Sr") and isinstance(m.events[index], tuple):
                    reading = bool(m.events[index][0] & 1)
                index = len(m.events)
        got = m.finish()
        for i, (a, b) in enumerate(zip(got, wanted)):
            expect(a, b, f"{self.name} event {i}")
        expect(len(got), len(wanted), self.name + " number of events")
        return m.periods


def transaction(addr, write=None, data=b''):
    events = ["S"]
    if write is not None:
        events.extend((v, True) for v in bytes([addr*2]) + write)
    if data:
        if write is not None:
            events.append("Sr")
        events.append((addr*2+1, True))
        events.extend((v, i+1 < len(data)) for i, v in enumerate(data))
    return events + ["P"]


def rate(label, periods):
    print(label, "periods", len(periods), "fastest kHz", round(1000000/min(periods), 2),
          "mean kHz", round(1000000*len(periods)/sum(periods), 2), flush=True)


async def issue(b, parts, name, wanted, dev=None, code=0, where=None, data=b'', stretch=False):
    listing = i2c.order(*parts)
    await b.chip.write(DATA, ORDER, listing)
    tr = Trace(b, name)
    task = cocotb.start_soon(b.device(dev)) if dev else None
    try:
        await b.chip.send(0, ORDER)
        reply = await b.chip.receive(0, tries=15000)
        periods = await tr.verify(wanted, "controller", stretch)
        expect(reply >> 12, code, name + " reply")
        if where is not None:
            expect(i2c.answer(reply, listing, ORDER), (code, where), name + " byte")
        if data:
            back = await b.chip.read(DATA, ORDER, len(listing))
            # Read the low octets in the documented host layout.
            i, got = 0, bytearray()
            while listing[i]:
                i += 1 + listing[i]
                length = listing[i]
                got.extend(x & 255 for x in back[i+1:i+1+length])
                i += length + 1
            expect(bytes(got), data, name + " host RAM")
        return periods
    finally:
        if task:
            task.cancel()
        b.drive(1, 1, peer=True)
        await delay(1)


def control(**kw):
    return i2c.controller(speed=RATE*1000, broken=BROKEN, **kw)


@cocotb.test(skip=BROKEN or SHORT)
async def addresses(dut):
    b = await load(dut, control())
    for a in range(128):
        await issue(b, [(a, [], 0)], f"probe-{a}", transaction(a, b''), Registers(a, [0]))
    print("128 address probes with ACK")


@cocotb.test(skip=BROKEN or SHORT)
async def long_orders(dut):
    b = await load(dut, control())
    rng = random.Random(SEED)
    a = rng.randrange(8, 120)
    dev = Registers(a, rng.randbytes(256))
    for n in (1, 2, rng.randrange(3, 70), 256):
        payload = rng.randbytes(n)
        ref = dev.memory.copy()
        p = payload[0]
        for x in payload[1:]:
            ref[p] = x
            p = (p+1) % 256
        periods = await issue(b, [(a, payload, 0)], f"write-{n}", transaction(a, payload), dev)
        expect(dev.memory, ref, "memory after write")
        read = bytes(ref[(p+i) % 256] for i in range(n))
        periods += await issue(b, [(a, None, n)], f"read-{n}", transaction(a, None, read),
                               dev, data=read)
        rate(f"write and read {n}", periods)


@cocotb.test(skip=SHORT)
async def combined(dut):
    rng = random.Random(SEED)
    a, mem = rng.randrange(8, 120), rng.randbytes(256)
    b = await load(dut, control())
    n = 4 if BROKEN else 256
    read = (mem[254:]+mem[:254])[:n]
    periods = await issue(b, [(a, [254], n)], "combined", transaction(a, b'\xfe', read),
                          Registers(a, mem), data=read)
    rate("combined", periods)


class RejectRead(Registers):
    def edge(self, now, scl, sda):
        super().edge(now, scl, sda)
        if not scl and self.phase == "address" and self.count == 8 and self.shift & 1:
            self.next_bit = 1


@cocotb.test(skip=BROKEN or SHORT)
async def nacks(dut):
    b = await load(dut, control())
    a = 0x37
    for w, n, idx, wanted in [
        (b'', 0, 0, ["S", (a*2, False), "P"]),
        (None, 1, 0, ["S", (a*2+1, False), "P"]),
        (b'\x11', 1, 1, ["S", (a*2, True), (17, True), "Sr", (a*2+1, False), "P"]),
    ]:
        await issue(b, [(a, w, n)], f"address-nack-{idx}-{n}", wanted,
                    RejectRead(a, [0]) if idx else None, 1, (idx, 0))
    payload = random.Random(SEED).randbytes(8)
    for i in (0, 3, 7):
        wanted = transaction(a, payload[:i+1])
        wanted[-2] = payload[i], False
        await issue(b, [(a, payload, 4)], f"nack-{i}", wanted, Registers(a, [0], nack=i),
                    1, (0, i+1))
    print("NACK at write address, read address, repeated START and bytes 1, 4, 8")


@cocotb.test(skip=BROKEN or SHORT)
async def stretching(dut):
    b = await load(dut, control(limit=0.0087))
    hold = T.period*2
    dev = Registers(0x43, [0x73, 0xa2], stretches={i: hold for i in range(1, 28)})
    await issue(b, [(0x43, [1], 2)], "all-low", transaction(0x43, b'\x01', b'\xa2\x73'),
                dev, data=b'\xa2\x73', stretch=True)
    hold = 8700000 - 9*T.period - 15000
    dev = Registers(0x43, [0], stretches={9: hold})
    before = now()
    await issue(b, [(0x43, [], 0)], "near-watchdog", transaction(0x43, b''), dev, stretch=True)
    check(now()-before >= hold*1000, "ignored stretch")
    print("stretch on every bit and ACK, near-limit ACK hold ns", hold)


@cocotb.test(skip=BROKEN or SHORT)
async def timeout_recovery(dut):
    b = await load(dut, control(limit=0.00055, patience=0.0005))
    await b.chip.write(DATA, ORDER, i2c.order((0x55, [], 0)))
    for c, d in ((0, 1), (1, 0), (0, 0)):
        b.drive(c, d)
        await delay(20*US)
        tr = Trace(b, f"busy-{c}{d}")
        await b.chip.send(0, ORDER)
        start = now()
        reply = await b.chip.receive(0)
        await tr.stop()
        elapsed = (now()-start)/US
        print("held", c, d, "reply", reply >> 12, "after us", elapsed)
        expect(reply >> 12, 4, "BUSY")
        check(490 <= elapsed <= 570, "500 us patience with polling and SPI overhead")
        check(not any(x[3] for x in tr.samples), "drove occupied bus")
        b.drive(1, 1)
        await delay(20*US)
    dev = Registers(0x55, [0], stretches={4: 850000})
    slave = cocotb.start_soon(b.device(dev))
    tr = Trace(b, "stuck")
    await b.chip.send(0, ORDER)
    start = now()
    reply = await b.chip.receive(0)
    elapsed = (now()-start)/US
    await tr.stop()
    print("SCL stuck in address, reply", reply >> 12, "after us", elapsed)
    expect(reply >> 12, 3, "STUCK")
    check(540 <= elapsed <= 650, "550 us watchdog with START and SPI overhead")
    await delay(400*US)
    slave.cancel()
    b.drive(1, 1, peer=True)
    await issue(b, [(0x55, [], 0)], "recovered", transaction(0x55, b''), Registers(0x55, [0]))


@cocotb.test(skip=BROKEN or SHORT)
async def traffic(dut):
    b = await load(dut, control(patience=0.002))
    await b.chip.write(DATA, ORDER, i2c.order((0x38, [], 0)))
    tr = Trace(b, "wait-for-stop")
    other = cocotb.start_soon(b.play(controller(RATE, 0x5a, b'')))
    # Start the host request in the middle of unaddressed traffic.
    await delay((T.free + T.hold + T.period)*1000)
    await b.chip.send(0, ORDER)
    result = await other
    expect(result, Result("write address", b''), "other traffic")
    reply = await b.chip.receive(0)
    await tr.verify(["S", (0xb4, False), "P", "S", (0x70, False), "P"], "controller")
    expect(reply >> 12, 1, "wait for other STOP then NACK")


@cocotb.test(skip=BROKEN or SHORT)
async def arbitration(dut):
    b = await load(dut, control())
    await b.chip.write(DATA, ORDER, i2c.order((0x59, [0x23], 0)))
    tr = Trace(b, "winner")
    rival = controller(RATE, 0x19, b'\x08\x47', delay=200)
    next(rival)
    start = rival.send(1)
    dev = Registers(0x19, bytes(32))
    slave = cocotb.start_soon(b.device(dev))

    async def win():
        while b.levels() != (1, 0):
            await b.dut.bus.value_change
        await delay(100000)
        b.drive(start.scl, start.sda)
        while b.levels()[0]:
            await b.dut.bus.value_change
        return await b.play(rival, rival.send(0))

    other = cocotb.start_soon(win())
    await b.chip.send(0, ORDER)
    reply = await b.chip.receive(0)
    result = await other
    slave.cancel()
    print("arb reply", reply >> 12, "winner", result, "writes", dev.writes)
    await tr.verify(transaction(0x19, b'\x08\x47'), "rival")
    expect(result, Result(None, b''), "arbitration winner")
    expect(dev.writes, [(8, 0x47)], "winner data")
    expect(reply >> 12, 2, "LOST")
    rising = [t for (_, old, *_), (t, c, *_) in zip(tr.edges, tr.edges[1:]) if c and not old]
    falling = [t for (_, old, *_), (t, c, *_) in zip(tr.edges, tr.edges[1:]) if old and not c]
    lost = rising[0]
    print("loss SCL rise ns", lost/1000, "pins after loss (ns, SCL, SDA, OE)",
          [((t-lost)/1000, c, d, oe) for t, c, d, oe, _ in tr.samples if t >= lost][:12])
    # UM10204 3.1.8 explicitly permits SCL pulses to finish this byte.
    print("both lines released throughout after loss",
          not any(x[3] for x in tr.samples if x[0] >= lost))
    check(not any(x[3] & 2 for x in tr.samples if x[0] >= lost), "drove SDA after loss")
    check(not any(x[3] for x in tr.samples if x[0] >= rising[8]), "drove into ACK after loss")
    check(not any(x[3] & 1 for x in tr.samples if falling[8] < x[0] < rising[8]),
          "clocked into ACK after loss")


@cocotb.test(skip=BROKEN or SHORT)
async def ten_bit(dut):
    b = await load(dut, control())
    a = random.Random(SEED).randrange(256, 1024)
    header = 0x78 | a >> 8
    low = a & 255
    mem = random.Random(SEED).randbytes(256)
    dev = Registers(header, mem)
    # The low address byte selects a register in this 10-bit fixture.
    await issue(b, [(1024+a, b'\x43\x82', 0)], "ten-write",
                transaction(header, bytes([low, 0x43, 0x82])), dev)
    expect(dev.writes, [(low, 0x43), ((low+1) % 256, 0x82)], "ten-bit write")
    read = bytes(dev.memory[(low+i) % 256] for i in range(3))
    await issue(b, [(1024+a, None, 3)], "ten-read",
                transaction(header, bytes([low]), read), dev, data=read)


async def target_order(b, name, addr, write=None, read=b'', missing=False, peer=None,
                       stretch=False, delay_ns=None, low=None):
    tr = Trace(b, name)
    task = cocotb.start_soon(b.device(peer)) if peer else None
    try:
        result = await b.play(controller(RATE, addr, write, len(read), delay_ns, low))
        wanted = transaction(addr, write, read)
        if missing:
            wanted = ["S", (addr*2 + int(write is None), False), "P"]
        periods = await tr.verify(wanted, "target" if not peer else "peer", stretch)
        if missing or peer:
            check(not any(x[3] for x in tr.samples), f"{name} interfered with another target")
        pulls = [x for x in tr.samples if x[3] & 1]
        expect(bool(pulls), stretch, name + " stretched")
        if pulls:
            print(name, "SCL held from ns", pulls[0][0]/1000, "last held", pulls[-1][0]/1000)
        error = ("read address" if write is None else "write address") if missing else None
        expect(result, Result(error, b'' if missing else read), name + " controller result")
        return periods
    finally:
        if task:
            task.cancel()
        b.drive(1, 1, peer=True)
        await delay(1)


SKIP_TARGET = RATE == 1000 or SHORT


@cocotb.test(skip=SKIP_TARGET)
async def target_address(dut):
    a = random.Random(SEED).randrange(8, 120)
    b = await load(dut, i2c.target(a, broken=BROKEN))
    failures = []
    for other in range(128):
        try:
            await target_order(b, f"listen-{other}", other, b'', missing=other != a)
        except (Wrong, AssertionError) as err:
            failures.append(str(err))
    check(not failures, f"address scan, own {a:#04x}, errors {failures}")
    new = a ^ 1
    await b.chip.write(DATA, 64+59, i2c.own(new))
    await target_order(b, "old", a, b'', missing=True)
    await target_order(b, "new", new, b'')
    print("only own address", a, "ACKed and changed to", new)


@cocotb.test(skip=SKIP_TARGET or BROKEN)
async def target_memory(dut):
    rng = random.Random(SEED)
    a, mem = rng.randrange(8, 120), rng.randbytes(256)
    b = await load(dut, i2c.target(a, registers=mem))
    periods = await target_order(b, "wrap", a, b'\xfe', mem[-2:]+mem[:2])
    rate("target", periods)
    await target_order(b, "pointer", a, read=mem[2:6], delay_ns=0, low=T.period-T.high)
    await target_order(b, "set", a, b'\x07')
    await target_order(b, "after-stop", a, read=mem[7:8])
    await b.chip.write(DATA, 256+8, [0x3900])
    await target_order(b, "host-change", a, read=b'\x39')
    other = a ^ 1
    peer = Registers(other, mem)
    await target_order(b, "other-write", other, bytes([21, a*2, a*2+1]), peer=peer)
    await target_order(b, "other-read", other, b'\x15', bytes([a*2, a*2+1]), peer=peer)
    expect(peer.writes, [(21, a*2), (22, a*2+1)], "second target")
    await target_order(b, "still-here", a, read=mem[9:11])
    expect((await b.chip.status())["out"] & 2, 0, "no spurious writes")


@cocotb.test(skip=SKIP_TARGET or BROKEN)
async def target_mail(dut):
    rng = random.Random(SEED)
    a = rng.randrange(8, 120)
    b = await load(dut, i2c.target(a))
    for slow in (False, True):
        data = rng.randbytes(7)
        async def service():
            if slow:
                await delay((T.free + T.hold + 36*T.period)*1000 + 30*US)
            return [await b.chip.receive(1) for _ in data]

        messages = cocotb.start_soon(service())
        await target_order(b, f"mail-{slow}", a, b'\xfd'+data, stretch=slow)
        expect(await messages, [v*256+((253+i) % 256) for i, v in enumerate(data)], "mailbox")
        regs = await b.chip.read(DATA, 256, 256)
        expect(bytes(regs[(253+i) % 256] >> 8 for i in range(7)), data, "register writes")
        await target_order(b, f"verify-{slow}", a, b'\xfd', data)


@cocotb.test(skip=SKIP_TARGET or BROKEN or RATE != 400, timeout_time=1500, timeout_unit="us")
async def target_service(dut):
    # The IRQ interval includes actual consumption over SPI, not just
    # the time to the start of the host read.
    a = 0x4b
    b = await load(dut, i2c.target(a))
    await b.chip.write(CONTROL, 2, [2])
    data = random.Random(SEED).randbytes(4)

    async def consume():
        for i, v in enumerate(data):
            while not int(dut.uo_out.value) & 2:
                await dut.uo_out.value_change
            start = now()
            await delay(16250000)
            read = cocotb.start_soon(b.chip.read(MAILBOX, 1))
            while int(dut.uo_out.value) & 2:
                await dut.uo_out.value_change
            elapsed = (now()-start)/US
            print("IRQ to mailbox consumption us", elapsed)
            check(19 <= elapsed < 20, "service fixture outside 19..20 us")
            expect(await read, [v*256+i], "IRQ service")

    service = cocotb.start_soon(consume())
    await target_order(b, "near-service", a, bytes([0])+data)
    await service


@cocotb.test(skip=not SHORT)
async def smoke(dut):
    a, mem = 0x35, random.Random(SEED).randbytes(8)
    b = await load(dut, control())
    await issue(b, [(a, [3], 1)], "smoke-controller", transaction(a, b'\x03', mem[3:4]),
                Registers(a, mem), data=mem[3:4])
    b = await load(dut, i2c.target(a, size=8, registers=mem))
    await target_order(b, "smoke-target", a, b'\x07', mem[7:]+mem[:1])
    await target_order(b, "smoke-write", a, b'\x00\x63')
    expect(await b.chip.receive(1), 0x6300, "gate write report")
