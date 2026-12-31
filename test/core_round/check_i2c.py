#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Run the two peers on a wired-AND bus. Move individual edges past the limits."""

from random import Random

from i2c_model import Monitor, Registers, Result, TIMES, Wrong, controller, open_drain


def run(khz, targets, *args, stuck=(1, 1), **kwargs):
    master = controller(khz, *args, **kwargs)
    now = 0
    trace = []
    previous = (1, 1)
    command = next(master)
    while True:
        stretched = False
        end = None
        start = now
        while True:
            scl, sda = command.scl & stuck[0], command.sda & stuck[1]
            for slave in targets:
                c, d = slave.pins(now)
                scl &= c
                sda &= d
            if (scl, sda) != previous:
                trace.append((now, scl, sda, stretched))
                for slave in targets:
                    slave.edge(now, scl, sda)
                previous = scl, sda
            if command.scl and not scl:
                stretched = True
                if now - start >= 100000:
                    return Result("timeout", b""), trace
            elif end is None:
                end = now + command.ns
            if now == end:
                break
            deadlines = [x for t in targets for x in (t.due, t.release) if x is not None]
            now = min(deadlines + [end if end is not None else start + 100000])
        try:
            command = master.send(sda)
        except StopIteration as done:
            return done.value, trace


def decode(rate, trace):
    m = Monitor(rate)
    for edge in trace:
        m.edge(*edge)
    return m.finish()


def reject(reason, call, *args):
    try:
        call(*args)
    except Wrong as exc:
        assert reason in str(exc), (reason, exc)
    else:
        raise AssertionError("accepted " + reason)


def limits(rate, t):
    for delay in (0, t.valid):
        for low in (t.low, t.period - t.high):
            dev = Registers(0x50, [0x33], delay)
            result, trace = run(rate, [dev], 0x50, b'', 1, delay=delay, low=low)
            assert result == Result(None, b'3')
            assert decode(rate, trace) == [
                "S", (0xa0, True), "Sr", (0xa1, True), (0x33, False), "P"]
    # Find specific edges in a clean probe. Offset the suffix, so each
    # shortened phase leaves all following widths untouched.
    _, trace = run(rate, [Registers(0x50, [1], t.valid)], 0x50, b'')

    def cut(index, reason, amount=1):
        changed = trace[:index] + [(n - amount, *pins) for n, *pins in trace[index:]]
        reject(reason, decode, rate, changed)

    cut(0, "bus free")
    cut(1, "START hold")
    cut(3, "LOW")
    cut(4, "period")
    cut(4, "HIGH", t.period - t.low - t.high + 1)
    cut(len(trace) - 1, "STOP setup")
    _, combined = run(rate, [Registers(0x50, [0], t.valid)], 0x50, b'', 1)
    sr = next(i for i, (_, c, d, _) in enumerate(combined[1:], 1)
              if c and not d and combined[i-1][1])
    early = combined.copy()
    early[sr] = early[sr][0] - 1, *early[sr][1:]
    reject("Sr setup", decode, rate, early)
    _, trace = run(rate, [Registers(0x50, [0], t.valid)], 0x50, read=1, low=t.period - t.high)
    ack = next(i for i, e in enumerate(trace) if e[0] == t.free + t.hold + 8 * t.period + t.valid)
    for pos, why in ((2, "data valid"), (ack, "ACK valid")):
        bad = trace.copy()
        n, *pins = bad[pos]
        bad[pos] = n + 1, *pins
        reject(why, decode, rate, bad)
    reject("missing STOP", decode, rate, trace[:-1])
    _, late = run(rate, [Registers(0x50, [0], t.low - t.setup + 1)], 0x50, read=1)
    reject("data setup", decode, rate, late)
    # A stretched ACK can become valid at the setup limit.
    hold = t.low + 5000
    for extra in (0, 1):
        dev = Registers(0x50, [1], t.valid, {9: hold})
        _, edges = run(rate, [dev], 0x50, read=1)
        edges[ack] = edges[ack + 1][0] - t.setup + extra, *edges[ack][1:]
        if extra:
            reject("data setup", decode, rate, edges)
        else:
            assert decode(rate, edges) == ["S", (0xa1, True), (1, False), "P"]


def transfers(rate, rng):
    first = Registers(0x50, bytes(256), stretches={i: 24000 for i in range(1, 29)})
    second = Registers(0x51, bytes(256))
    peers = [first, second]
    for address in range(128):
        result, trace = run(rate, peers, address, b'')
        found = address in (0x50, 0x51)
        assert result.error == (None if found else "write address")
        assert decode(rate, trace) == ["S", (address * 2, found), "P"]
    result, trace = run(rate, peers, 0x50, b'\xff\x55\xaa')
    assert result.error is None and first.writes == [(255, 85), (0, 170)]
    assert decode(rate, trace)[-2] == (170, True)
    payload = bytes(rng.randrange(256) for _ in range(255))
    result, trace = run(rate, peers, 0x51, b'\x01' + payload)
    assert result.error is None and len(second.writes) == 255
    assert decode(rate, trace)[2:-1] == [(b, True) for b in b'\x01' + payload]
    result, trace = run(rate, peers, 0x51, b'\x01', 256)
    assert result == Result(None, payload + b'\x00')
    assert decode(rate, trace)[5:-1] == [(b, True) for b in payload] + [(0, False)]
    result, trace = run(rate, peers, 0x50, b'\xff', 2)
    assert result == Result(None, b'\x55\xaa')
    assert decode(rate, trace)[-3:] == [(85, True), (170, False), "P"]
    result, trace = run(rate, peers, 0x52, read=2)
    assert result.error == "read address" and decode(rate, trace)[1] == (0xa5, False)
    first.nack = 1
    result, trace = run(rate, peers, 0x50, b'\x00\x01\x02')
    assert result.error == 1 and decode(rate, trace)[-2:] == [(1, False), "P"]
    assert run(rate, [], 0x50, b'', stuck=(1, 0))[0].error == "busy"
    assert run(rate, [], 0x50, b'', stuck=(0, 1))[0].error == "timeout"


if __name__ == "__main__":
    reject("actively drove", open_drain, 1, 1)
    for rate, limits_ns in TIMES.items():
        limits(rate, limits_ns)
        transfers(rate, Random(rate))
        print(rate, "kHz: timing limits and corruptions, 128 probes, two targets,"
              " 256-byte transfers, stretch, NACK, stuck lines OK")
