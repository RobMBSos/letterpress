# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Host-note guarantees at STOP and before repeated START, separate from §3.1.8.

Hold SDA low through the intended transition. A second driver supplies the
only STOP. SDA rises while SCL stays high, so this is a late STOP under
§3.1.4. No rival clocks data here. See i2c_winner for that case.
"""

import random

import cocotb

from core_round import bench_i2c as bench
from core_round.i2c_model import Registers
from core import i2c


async def obstruct(b, count):
    # Join the last ACK while SCL is low, before the target lets SDA go.
    async def clock(level):
        while b.levels()[0] != level:
            await b.dut.bus.value_change

    await clock(0)  # end of START hold
    for _ in range(9 * count):
        await clock(1)
        await clock(0)
    await bench.delay(1000)
    b.drive(1, 0)
    await clock(1)
    rise = bench.now()
    await bench.delay(3 * bench.T.period * 1000)
    bench.expect(b.levels(), (1, 0), "held SDA")
    bench.expect(b.enables(), 0, "controller still driving before external STOP")
    b.drive(1, 1)
    return rise


async def boundary(dut, restart):
    name = "before-Sr" if restart else "during-P"
    rng = random.Random(bench.SEED)
    a = rng.randrange(8, 120)
    data = rng.randbytes(rng.randrange(1, 5))
    count = 1 + len(data)  # include the address
    b = await bench.load(dut, bench.control())
    listing = i2c.order((a, data, int(restart)))
    await b.chip.write(bench.DATA, bench.ORDER, listing)
    tr = bench.Trace(b, name)
    target = cocotb.start_soon(b.device(Registers(a, bytes(256))))
    rival = cocotb.start_soon(obstruct(b, count))
    await b.chip.send(0, bench.ORDER)
    reply = await b.chip.receive(0)
    rise = await rival
    await bench.delay(2 * bench.T.period * 1000)
    target.cancel()
    samples = [(t, oe) for t, _, _, oe, _ in tr.samples if t >= rise]
    expected = (2, (0, count)) if restart else (0, None)
    print(name, "expected", expected, "got", i2c.answer(reply, listing, bench.ORDER),
          "raw", hex(reply), "relative ns and OE", [((t-rise)/1000, oe) for t, oe in samples])
    await tr.verify(bench.transaction(a, data), "controller")
    bench.expect(i2c.answer(reply, listing, bench.ORDER), expected, name + " reply")
    end = [(t - rise, c, d) for t, c, d, _ in tr.edges if t >= rise]
    bench.expect(end, [(0, 1, 0), (3 * bench.T.period * 1000, 1, 1)], name + " late STOP")
    if restart:
        bench.expect(samples[0][1], 0, "release before Sr")
    else:
        bench.expect(samples[0][1], 2, "SDA for STOP setup")
    release = next(t for t, oe in samples if not oe)
    if not restart:
        bench.check(release - rise >= bench.T.stop * 1000, "short STOP setup")
    bench.check(not any(oe for t, oe in samples if t >= release), name + " drive after release")


@cocotb.test(timeout_time=3, timeout_unit="ms")
async def stop(dut):
    await boundary(dut, False)


@cocotb.test(timeout_time=3, timeout_unit="ms")
async def repeated_start(dut):
    await boundary(dut, True)
