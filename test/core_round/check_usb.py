#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Check both roles at their wire limits. Corrupt packets, lose ACKs, reset twice."""

from random import Random
from struct import pack

from usb_model import (
    ACK, BIT, CONFIG, DEVICE, Host, IN, Mouse, NAK, OUT, REPORT, SETUP, STALL, Wrong,
    data, decode, frames, gap, reset, timeout, token, wave,
)


def reject(reason, call, *args):
    try:
        call(*args)
    except Wrong as exc:
        assert reason in str(exc), (reason, exc)
    else:
        raise AssertionError("accepted " + reason)


def flip(raw):
    return raw[:-1] + bytes([raw[-1] ^ 128])


def signal():
    assert token(SETUP, 0) == bytes.fromhex("2d 00 10")
    assert data(1, b'12345678') == bytes.fromhex("4b 31 32 33 34 35 36 37 38 22 c8")
    rng = Random(1977)
    for host, tolerance in ((True, .0005), (False, .015)):
        for sign in (-1, 1):
            bit = BIT / (1 + sign * tolerance)
            for n in range(9):
                raw = data(n % 2, bytes(rng.randrange(256) for _ in range(n)))
                assert decode(wave(raw, bit=bit), host) == raw
            reject("data rate", decode, wave(ACK, bit=BIT / (1 + sign * tolerance * 1.01)), host)
    for duration in (1250, 1500):
        assert decode(wave(b"", se0=duration)) == b""
        reject("SE0 width", decode, wave(ACK, se0=1249 if duration == 1250 else 1501))
    for raw, why in ((ACK, "PID complement"), (token(IN, 2), "CRC5"), (data(0), "CRC16")):
        reject(why, decode, wave(flip(raw)))
    reject("bit stuff", decode, wave(data(0, b'\xff\xff'), stuff=False))
    end_stuff = next(data(0, bytes([i])) for i in range(256)
                     if data(0, bytes([i]))[-1] & 0xfe == 0xfc)
    assert decode(wave(end_stuff)) == end_stuff
    reject("missing final", decode, wave(end_stuff)[:-4] + [(t - BIT, v) for t, v in wave(end_stuff)[-3:]])
    first = wave(token(IN, 2))
    def after(n):
        return wave(ACK, first[-2][0] + n * BIT)
    for role, limit in (("device", 6.5), ("host", 7.5), ("captive", 7.499)):
        gap(first, after(2), role)
        gap(first, after(limit), role)
        reject("short gap", gap, first, after(1.999), role)
        reject("late", gap, first, after(limit + .001), role)
    timeout(16, False)
    timeout(17.999, False)
    timeout(18, True)
    for count, host in ((15.999, False), (18, False), (17.999, True)):
        reject("timeout", timeout, count, host)
    for ms, root in ((10, False), (50, True)):
        reset(ms * 1000000, 10000000, root)
        reject("short reset", reset, ms * 1000000 - 1, 10000000, root)
        reject("short recovery", reset, ms * 1000000, 9999999, root)
    frames([0, 999500, 2000000], [0, 1000000])
    reject("frame length", frames, [0, 999499], [0])
    reject("frame length", frames, [0, 1000501], [0])
    reject("missing keep-alive", frames, [0, 1000000], [])


def exchange(request, mouse, damage=False):
    reply = None
    while True:
        try:
            event = request.send(reply)
        except StopIteration as result:
            return result.value
        if isinstance(event, int):
            for _ in range(event):
                assert mouse.receive(decode(wave(b""), True)) is None
            reply = None
            continue
        tx = wave(event.raw)
        reply = mouse.receive(decode(tx, True))
        if not event.reply:
            assert reply is None
        if reply is not None:
            rx = wave(reply, tx[-2][0] + 2 * BIT)
            gap(tx, rx)
            reply = decode(rx)
            if damage and reply != ACK:
                reply = flip(reply)
                damage = False


def session():
    h, m = Host(), Mouse()
    for addr in (1, 127):
        m.reset()
        assert m.address == m.config == 0
        assert exchange(h.enumerate(addr), m, True) == (DEVICE, CONFIG, REPORT, bytes(3))
        assert h.address == m.address == addr and m.config == 1
        assert exchange(h.poll(), m) is None
        for report in (b'\x05\x01\xff', b'\x00\x06\x07'):
            m.reports.append(report)
            assert exchange(h.poll(), m, True) == report
            assert exchange(h.control(0xa1, 1, 0x100, length=3), m) == report
        assert m.receive(token(IN, 0)) is None
        assert m.receive(flip(token(IN, addr))) is None
        assert m.receive(token(SETUP, addr)) is None
        assert m.receive(flip(data(0, bytes(8)))) is None
        assert m.receive(token(SETUP, addr)) is None
        assert m.receive(data(0, bytes(8))) == ACK
        assert m.receive(token(IN, addr)) == STALL
        assert exchange(h.control(0x80, 6, 0x100, length=7), m) == DEVICE[:7]
        assert m.receive(token(OUT, addr)) is None
        assert m.receive(data(1)) == ACK
        m.reports.extend([b'abc', b'def'])
        first = m.receive(token(IN, addr, 1))
        assert m.receive(flip(ACK)) is None
        assert m.receive(token(IN, addr, 1)) == first
        assert m.receive(ACK) is None
        assert m.receive(token(IN, addr, 1)) == data(1, b'def')
        assert m.receive(ACK) is None
        assert exchange(h.poll(), m) is None
    assert h.retries == 6
    m.reset()
    assert m.receive(token(SETUP, 0)) is None
    assert m.receive(data(0, pack("<BBHHH", 0, 5, 23, 0, 0))) == ACK
    m.busy = True
    assert m.receive(token(IN, 0)) == NAK
    m.busy = False
    assert m.receive(token(IN, 0)) == data(1) and m.address == 0
    assert m.receive(ACK) is None and m.address == 23
    print("HID mouse: two enumerations, addresses 1 and 127,", h.retries,
          "retries, keep-alive, NAK, STALL, duplicate OUT and lost ACK OK")


if __name__ == "__main__":
    signal()
    print("Low speed: clock, gap, EOP, reset, frame and timeout bounds, bad PID/CRC/stuffing OK")
    session()
