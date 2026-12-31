# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Sample peer rate margins separately from the fixed limits of USB 2.0."""

from random import Random

import cocotb

from core_round.usb_pins import SEED, expect, load, wait
from core_round.usb_device_checks import Device, setup
from core_round.usb_host_checks import polling
from core_round import usb_model as m


def rates():
    for sign in (-1, 1):
        for magnitude in (1.49, 2, 2.5, 3, 3.5, 4, 4.25, 4.5, 4.75, 4.9, 5, 5.25, 5.5, 6, 6.5, 7):
            yield sign * magnitude


@cocotb.test()
async def host_margin(dut):
    # Hold the third payload of host_rates fixed on either side of nominal.
    rng = Random(SEED)
    for _ in range(3):
        payload = b'\xff\xff' + rng.randbytes(6)
    packet = m.data(0, payload)
    for rate in rates():
        # One poll per fresh chip. There is no shortened repeat interval.
        h = await polling(dut, "host-margin")
        await h.poll()
        await h.query()
        h.b.rate = rate/100
        await h.reply(packet)
        peer = h.b.last
        raw, edges = await h.b.take(2000000)
        if raw == m.ACK:
            m.gap(peer, edges, "host")
        else:
            expect(raw, m.token(m.IN, 0, 1), "retry after missing ACK")
            h.b.rate = 0
            await h.reply(packet)
            await h.tx(m.ACK, True)
        await h.done(0, 8, payload)
        print("USB margin host", SEED, rate, "ACK" if raw == m.ACK else "retry",
              payload.hex(), flush=True)
        await h.finish()


@cocotb.test()
async def device_margin(dut):
    d = Device(await load(dut, False, "device-margin"))
    await d.reset()
    req = setup(0xc0, 0xff, 0xffff, 8)
    for rate in rates():
        d.b.rate = rate/100
        await d.b.send(m.token(m.SETUP, 0))
        await d.b.send(m.data(0, req))
        await wait(25000)
        accepted = bool(d.b.pending)
        if accepted:
            await d.response(m.ACK)
            await d.read_request(req)
        await d.b.quiet(20*m.BIT)
        print("USB margin device", SEED, rate, "ACK" if accepted else "silent",
              req.hex(), flush=True)
    await d.b.finish()
