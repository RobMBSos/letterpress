# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Additional point 7 cases. Two controllers agree until data or read ACK."""

import random

import cocotb
from cocotb.triggers import First, Timer

from core_round import bench_i2c as bench
from core_round.i2c_model import controller, Registers, Result
from core import i2c


async def follow(board, master):
    # Both controllers start within the hold time. On a shared high phase
    # either controller can end HIGH first (UM10204 section 3.1.7).
    next(master)
    start = master.send(1)
    while board.levels() != (1, 0):
        await board.dut.bus.value_change
    await bench.delay(100000)
    board.drive(start.scl, start.sda)
    while board.levels()[0]:
        await board.dut.bus.value_change
    step = master.send(0)
    earliest = bench.now()
    while True:
        # A synchronized falling edge can truncate our high phase. Preserve
        # Table 11's minimum period when the rival becomes the sole clock.
        if step.scl and bench.now() < earliest:
            await bench.delay(earliest - bench.now())
        board.drive(step.scl, step.sda)
        began = bench.now()
        await bench.delay(1)
        if step.scl:
            while not board.levels()[0]:
                await board.dut.bus.value_change
                began = bench.now()
            earliest = began + bench.T.period*1000
        bit = board.levels()[1]
        end = began + step.ns * 1000
        if step.scl:
            while board.levels()[0] and bench.now() < end:
                bit = board.levels()[1]
                await First(board.dut.bus.value_change, Timer(end - bench.now(), "ps"))
        else:
            await bench.delay(end - bench.now())
        try:
            step = master.send(bit)
        except StopIteration as done:
            return done.value


async def contend(dut, read):
    b = await bench.load(dut, bench.control())
    a = random.Random(bench.SEED).randrange(8, 120)
    name = "read-ack" if read else "write-data"
    write = None if read else b'\x08\x47'
    data = b'\x73\xff' if read else b''
    dev = Registers(a, data or bytes(32))
    order = (a, None, 1) if read else (a, [0x88, 0x47], 0)
    rival = controller(bench.RATE, a, write, len(data), delay=200)
    await b.chip.write(bench.DATA, bench.ORDER, i2c.order(order))
    tr = bench.Trace(b, name)
    slave = cocotb.start_soon(b.device(dev))
    winner = cocotb.start_soon(follow(b, rival))
    await b.chip.send(0, bench.ORDER)
    reply = await b.chip.receive(0)
    result = await winner
    slave.cancel()
    rises = [t for (_, old, *_), (t, c, *_) in zip(tr.edges, tr.edges[1:]) if c and not old]
    lost = rises[17 if read else 9]
    print(name, "LOST expected 2 got", reply >> 12, "winner", result,
          "loss ns", (lost-tr.start)/1000, "relative edges (ns,SCL,SDA,OE)",
          [((t-lost)/1000, c, d, oe) for t, c, d, oe, _ in tr.samples if t >= lost][:12])
    await tr.verify(bench.transaction(a, write, data), "rival")
    bench.expect(reply >> 12, 2, name + " LOST")
    bench.expect(result, Result(None, data), name + " winner")
    bench.check(not any(x[3] & 2 for x in tr.samples if x[0] >= lost), name + " SDA after loss")
    if not read:
        bench.expect(dev.writes, [(8, 0x47)], "winner data")


@cocotb.test(timeout_time=3, timeout_unit="ms")
async def write_data(dut):
    await contend(dut, False)


@cocotb.test(timeout_time=3, timeout_unit="ms")
async def read_ack(dut):
    await contend(dut, True)
