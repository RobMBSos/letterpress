# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""A second controller continues with a zero where the chip intends P or Sr.

These are host promises. UM10204 §3.1.8 does not define a winner when a
STOP or repeated START races a data bit. Require an actual falling SCL
with SDA low, the entire extra payload and a single STOP from the rival.
"""

import random

import cocotb

from core_round import bench_i2c as bench
from core_round.i2c_model import Registers, Result, controller
from core_round.i2c_rival import follow
from core import i2c


async def continued_write(dut, restart):
    name = "continue-before-Sr" if restart else "continue-during-P"
    rng = random.Random(bench.SEED)
    a = rng.randrange(8, 120)
    prefix = bytes([rng.randrange(8, 32)])
    payload = bytes([rng.randrange(128)]) + rng.randbytes(2)
    chip_order = i2c.order((a, prefix, int(restart)))
    rival = controller(bench.RATE, a, prefix + payload, delay=200)
    dev = Registers(a, bytes(256))
    b = await bench.load(dut, bench.control())
    await b.chip.write(bench.DATA, bench.ORDER, chip_order)
    tr = bench.Trace(b, name)
    target = cocotb.start_soon(b.device(dev))
    winner = cocotb.start_soon(follow(b, rival))
    await b.chip.send(0, bench.ORDER)
    reply = await b.chip.receive(0)
    result = await winner
    target.cancel()
    rises = [t for (_, old, *_), (t, c, *_) in zip(tr.edges, tr.edges[1:]) if c and not old]
    rise = rises[18]  # address and pointer, each with ACK, then winner's zero
    samples = [((t-rise)/1000, c, d, oe) for t, c, d, oe, _ in tr.samples if t >= rise]
    print(name, "expected LOST (0, 2) got", i2c.answer(reply, chip_order, bench.ORDER),
          "raw", hex(reply), "winner", result, "extra bytes", payload.hex(),
          "ns SCL SDA OE", samples[:10], flush=True)
    await tr.verify(bench.transaction(a, prefix + payload), "rival")
    bench.expect(result, Result(None, b''), name + " rival")
    bench.expect(dev.writes, list(enumerate(payload, prefix[0])), name + " register writes")
    bench.expect(samples[0][1:3], (1, 0), name + " first zero")
    fall = next(i for i, (_, c, _, _) in enumerate(samples) if not c)
    bench.check(not any(d for _, _, d, _ in samples[:fall+1]), name + " SDA through fall")
    bench.check(samples[fall][0] >= bench.T.high, name + " short HIGH")
    release = next(i for i, (_, _, _, oe) in enumerate(samples) if not oe)
    bench.check(release <= fall, name + " still driving after winner clock")
    bench.check(not any(oe for _, _, _, oe in samples[release:]), name + " drove after release")
    bench.expect(i2c.answer(reply, chip_order, bench.ORDER), (2, (0, 2)), name + " LOST")


@cocotb.test(timeout_time=3, timeout_unit="ms")
async def stop(dut):
    await continued_write(dut, False)


@cocotb.test(timeout_time=3, timeout_unit="ms")
async def repeated_start(dut):
    await continued_write(dut, True)
