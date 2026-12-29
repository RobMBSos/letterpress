# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Run python3 test/more/check_judges_a.py for local checks.
Add --sigrok with sigrok-cli installed (or inside letterpress-sigrok).
"""

from itertools import cycle
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from standards import Wrong, need

import cec_judge as cec
import dshot_judge as dshot
import lin_judge as lin
import mdio_judge as mdio
import nec_judge as nec
import spdif_judge as spdif


def decode(stack, show, rate, *wires):
    """Sample each wire, including idle before and after the transmission."""
    events = sorted((t, i, bit) for i, (idle, edges) in enumerate(wires) for t, bit in edges)
    level = sum(idle << i for i, (idle, _) in enumerate(wires))
    samples = bytearray()
    for t, i, bit in events:
        at = 1 + round(t * rate / 1e12)
        samples.extend(bytes([level]) * (at - len(samples)))
        level = level & ~(1 << i) | bit << i
    samples.extend(bytes([level]) * 10000)
    with tempfile.NamedTemporaryFile() as tape:
        tape.write(samples)
        tape.flush()
        command = ["sigrok-cli", "-I", f"binary:numchannels={len(wires)}:samplerate={rate}",
                   "-i", tape.name, "-P", stack, "-A", show]
        out = subprocess.run(command, capture_output=True, text=True, check=True, timeout=30)
        need(not out.stderr, out.stderr)
    return [line.split(": ", 1)[1] for line in out.stdout.splitlines() if ": " in line]


def outside():
    """Compare fields with fixed examples, including both directions of MDIO."""
    checks = []

    def compare(stack, show, rate, wires, want):
        got = decode(stack, show, rate, *wires)
        need(got == want, f"{stack} read {got}, expected {want}")
        checks.append(stack.split(":")[0])

    # The spdif decoder measures its first pulse from sample zero, so
    # leave only one sample of idle. It uses the first B subframe to lock
    # and needs the next boundary to finish the last parity bit.
    frames = [(0x123450, 0xA56BC0)] * 193
    want = []
    for i in range(1, 2 * len(frames)):
        kind = "W" if i % 2 else "B" if i == 384 else "M"
        want.append("Preamble " + kind)
        if i < 385:
            c = int(i // 2 == 25)
            want.extend(["Audio 0xa56bc0" if i % 2 else "Audio 0x123450", f"C: {c}", f"P: {1 - c}"])
    compare("spdif:data=0", "spdif=preamble:samples:chan_stat:parity", 100_000_000,
            [(0, spdif.wave(frames))], want)
    compare("cec:cec=0", "cec=bytes:ack:nack:frames:warnings", 100_000,
            [(1, cec.wave(b"\x40\x04", True))], ["0x40", "ACK", "0x04", "ACK", "40:04"])
    for op in ("read", "write"):
        clk, data = mdio.wave(op, 3, 5, 0xA65C)
        compare("mdio:mdc=0:mdio=1", "mdio=decode:frame-error:frame", 100_000_000,
                [(0, clk), (1, data)], ["PRE #32", "ST (Clause 22)", "OP: " + op.upper(),
                 "PHYAD: 03", "REGAD: 05", "TA", "DATA: A65C", f"{op.upper() + ':':7}A65C PHYAD: 03 REGAD: 05"])
    compare("uart:rx=0:baudrate=19200,lin:version=2", "lin", 2_000_000,
            [(1, lin.wave(18, b"\x21\x45\xfe"))], ["Break condition", "Sync", "ID: 12 Parity: 2 (ok)",
             "Data: 0x21", "Data: 0x45", "Data: 0xFE", "Checksum: 0x08"])
    for carrier in (False, True):
        for repeat in (False, True):
            stack = "ir_nec:ir=0" + (":polarity=active-high:cd_freq=38000" if carrier else "")
            want = ["Address: 0x59", "Address#: 0xA6", "Command: 0x16", "Command#: 0xE9"]
            compare(stack, "ir_nec=addr:addr-inv:cmd:cmd-inv:repeat-code:warnings", 1_000_000,
                    [(1 - carrier, nec.wave(0x59, 0x16, repeat, carrier))], ["Repeat code"] if repeat else want)
    print(f"sigrok agreed on {len(checks)} readings (spdif, cec, mdio, uart + lin, ir_nec)")


def moved(edges, k, shift):
    changed = list(edges)
    t, level = changed[k]
    changed[k] = t + round(shift), level
    return changed


def stretched(edges, factor):
    return [(round(t * factor), level) for t, level in edges]


def shake(amount):
    return cycle([amount, -amount]).__next__


def refused(judge, *args, **kwargs):
    try:
        judge.read(*args, **kwargs)
    except Wrong as error:
        print(f"  refused {error}")
        return 1
    raise AssertionError(f"{judge.__name__} accepted damaged signal")


def exchange(device, edges):
    """Run a single-wire far end at each edge and each requested deadline."""
    it = iter(edges)
    event = next(it, None)
    sent, bus, reply = 1, [], []
    while event or device.due is not None:
        if event and (device.due is None or event[0] <= device.due):
            t, sent = event
            event = next(it, None)
        else:
            t = device.due
        drive = device.step(t, sent)
        other = 1 if drive is None else drive
        for trace, level in ((bus, sent & other), (reply, other)):
            if (trace[-1][1] if trace else 1) != level:
                trace.append((t, level))
    return bus, reply


def check_spdif():
    frames = [(i * 1001, 0xFFFFFF - i) for i in range(193)]
    for ppm in (-1000, 1000):
        edges = spdif.wave(frames, ppm=ppm, invert=ppm < 0, jitter=shake(20_000))
        need(spdif.read(edges) == frames, "S/PDIF samples changed")
    edges = spdif.wave(frames)
    bad = refused(spdif, spdif.wave(frames, spoil=3))
    bad += refused(spdif, spdif.wave(frames, status=(0, 0)))
    bad += refused(spdif, spdif.wave(frames, ppm=1001))
    bad += refused(spdif, moved(edges, 8, 41_000))
    bad += refused(spdif, moved(edges, 1, -spdif.UI))
    bad += refused(spdif, edges[:-2])
    return bad


def check_dshot():
    # Landa's worked example, throttle 1046 with no telemetry.
    edges = dshot.wave(1046)
    need([b - a > 900_000 for (a, _), (b, _) in zip(edges[::2], edges[1::2])] ==
         [int(c) for c in "1000001011000110"], "wrong published DShot example")
    for value in range(2048):
        for tele in (False, True):
            got = dshot.read(dshot.wave(value, tele, jitter=shake(15_000)))
            need(got == (value, tele), "DShot fields changed")
    for factor in (0.95, 1.05):
        need(dshot.read(dshot.wave(1046, ppm=(1 / factor - 1) * 1e6)) == (1046, False), "DShot timing limit")
    bad = refused(dshot, dshot.wave(1046, spoil=True))
    bad += refused(dshot, moved(edges, 1, 70_000))
    bad += refused(dshot, moved(edges, 3, -40_000))
    bad += refused(dshot, moved(edges, 2, 100_000))
    bad += refused(dshot, edges[:-2])
    bad += refused(dshot, edges + [(30_000_000, 1), (31_250_000, 0)])
    return bad


def check_nec():
    for repeat in (False, True):
        expected = None if repeat else (89, 22)
        for factor in (0.85, 1.15):
            need(nec.read(stretched(nec.wave(89, 22, repeat), factor)) == expected, "NEC envelope")
        for factor in (0.95, 1.05):
            pulses = nec.wave(89, 22, repeat, True, ppm=(1 / factor - 1) * 1e6)
            need(nec.read(pulses, True) == expected, "NEC carrier")
        need(nec.read(nec.wave(89, 22, repeat, True, jitter=shake(100_000)), True) == expected, "NEC jitter")
    edges = nec.wave(89, 22)
    carrier = nec.wave(89, 22, carrier=True)
    bad = refused(nec, nec.wave(89, 22, spoil=True))
    bad += refused(nec, moved(edges, 1, -2e9))
    bad += refused(nec, edges[:2] + [(t + 1_000_000_000, b) for t, b in edges[2:]])
    bad += refused(nec, edges[:-2])
    bad += refused(nec, moved(edges, -1, 120_000_000))
    bad += refused(nec, moved(carrier, 1, 6_000_000), True)
    bad += refused(nec, moved(carrier, 2, 2_000_000), True)
    repeat = nec.wave(repeat=True)
    bad += refused(nec, repeat[:2] + [(t + 500_000_000, b) for t, b in repeat[2:]])
    return bad


def check_cec():
    message = b"\x40\x04"
    edges = cec.wave(message)
    for sign in (-1, 1):
        # Exercise all low and total timing limits together.
        at, test = 0, []
        for i, ((a, _), (b, _)) in enumerate(zip(edges[::2], edges[1::2])):
            test.extend([(at, 0), (at + b - a + sign * 200 * cec.US, 1)])
            at += ((2400 + sign * 350) if i else (4500 + sign * 200)) * cec.US
        need(cec.read(test) == (message, [1, 1]), "CEC timing limit")
    for address, missing, ack in [(0, False, 0), (1, False, 1), (0, True, 1)]:
        bus, follower = exchange(cec.Device(address, missing), cec.wave(message, ppm=5000, jitter=shake(cec.US)))
        need(cec.read(bus, follower) == (message, [ack, ack]), "wrong CEC ACK")
    bus, follower = exchange(cec.Device(0), edges)
    need(cec.read(bus, moved(follower, 0, 350 * cec.US)) == (message, [0, 0]), "CEC ACK limit")
    broadcast = bytes([0x4F, 0x36])
    need(exchange(cec.Device(0), cec.wave(broadcast))[1] == [], "broadcast pulled low")
    bad = refused(cec, moved(edges, 1, -201 * cec.US))
    bad += refused(cec, moved(edges, 2, 201 * cec.US))
    bad += refused(cec, moved(edges, 3, 201 * cec.US))
    bad += refused(cec, moved(edges, 19, -900 * cec.US))
    bad += refused(cec, edges[:-2])
    bad += refused(cec, bus, moved(follower, 0, 351 * cec.US))
    bad += refused(cec, edges[:6] + [(t + 351 * cec.US, b) for t, b in edges[6:]])

    # One start pulse and ten pulses per block. The two traces differ
    # only in the ACK slots. Broadcast reverses the meaning of the bit.
    for data, ack, nack in [(b"\x40\x0f\x12", 0, 1), (b"\x4f\x82\x10", 1, 0)]:
        yes = cec.wave(data, ack=not ack)
        no = cec.wave(data, ack=not nack)
        for blocks in (1, 2):
            start = 2 + 20 * (blocks - 1)
            end = start + 20
            attempt = yes[:start] + no[start:end]
            replies = [ack] * (blocks - 1) + [nack]
            lows = [edge for i, bit in enumerate(replies, 1) if not bit
                    for edge in attempt[20*i:20*i + 2]]
            result = cec.read(attempt, lows)
            need(result.cut and result == (data[:blocks], replies), "CEC cut at first NACK")
            bad += refused(cec, yes[:end])       # stopped after success
            bad += refused(cec, attempt[:-2])   # missing the ACK slot itself
            bad += refused(cec, attempt, [] if lows else attempt[-2:])
        bad += refused(cec, no[:42])            # stopped after a second NACK
        bad += refused(cec, moved(no, 19, -900 * cec.US))  # EOM then more data
        for trace, bit in [(yes, ack), (no, nack)]:
            result = cec.read(trace)
            need(not result.cut and result == (data, [bit] * len(data)), "CEC sent through EOM")
        final = cec.read(yes[:42] + no[42:])
        need(not final.cut and final == (data, [ack, ack, nack]), "CEC NACK on EOM")
    # EOM cannot promise a seventeenth block, even on a refusal.
    longest = cec.wave(bytes(16), ack=True)
    bad += refused(cec, moved(moved(longest, -3, 900 * cec.US), -1, -900 * cec.US))
    return bad


def phy_bus(device, op, phy, reg, data):
    """Use controller bits only. The PHY supplies all read data."""
    clock, line = mdio.wave(op, phy, reg, data)
    limit = 46 * mdio.PERIOD
    changes = {t: b for t, b in line if op == "write" or t < limit}
    changes[limit if op == "read" else clock[-1][0]] = None
    clocks = dict(clock)
    sta, mdc, bus = None, 0, []
    events = sorted(set(changes) | set(clocks), reverse=True)
    while events or device.due is not None:
        if events and (device.due is None or events[-1] <= device.due):
            t = events.pop()
            sta, mdc = changes.get(t, sta), clocks.get(t, mdc)
        else:
            t = device.due
        drive = device.step(t, (mdc, sta))
        need(drive is None or sta is None, "two MDIO drivers")
        level = drive if drive is not None else 1 if sta is None else sta
        if not bus or level != bus[-1][1]:
            bus.append((t, level))
    return clock, bus


def check_mdio():
    for delay in (0, 300_000):
        device = mdio.Device(3, delay=delay)
        for op in ("write", "read"):
            wires = phy_bus(device, op, 3, 5, 0xA65C if op == "write" else 0)
            need(mdio.read(*wires) == (op, 3, 5, 0xA65C), "MDIO register mismatch")
    for ppm in (0, -10000):
        wires = mdio.wave("write", 31, 31, 65535, ppm=ppm)
        need(mdio.read(*wires)[-1] == 65535, "MDC rate limit")
    wires = mdio.wave("write", 3, 5, 1, ppm=-5000, jitter=shake(500))
    need(mdio.read(*wires)[-1] == 1, "MDC jitter")
    clock, line = mdio.wave("write", 3, 5, 0xA65C)
    for sign in (-1, 1):
        duty = [(t + sign * 40_000 * b, b) for t, b in clock]
        need(mdio.read(duty, line)[-1] == 0xA65C,
             "MDC duty limit")
        need(mdio.read(clock, moved(line, 1, sign * 190_000))[-1] == 0xA65C, "MDIO setup/hold limit")
    bad = refused(mdio, *phy_bus(mdio.Device(3, missing=True), "read", 3, 5, 0))
    bad += refused(mdio, *phy_bus(mdio.Device(4), "read", 3, 5, 0))
    bad += refused(mdio, moved(clock, 2, -40_001), line)
    bad += refused(mdio, moved(clock, 3, -1), line)
    bad += refused(mdio, clock, moved(line, 1, 190_001))
    bad += refused(mdio, clock, moved(line, 1, -190_001))
    bad += refused(mdio, clock, moved(line, 1, -400_000))
    bad += refused(mdio, *mdio.wave("read", 3, 5, 0xA65C, delay=300_001))
    bad += refused(mdio, clock[:-2], line)
    bad += refused(mdio, clock, line[:1] + [(300_000, 0), (320_000, 1)] + line[1:])
    return bad


def check_lin():
    data = b"\x21\x45\xfe"
    for identifier in range(60):
        for ppm in (-4999, 4999):
            for reply in (-19999, 19999):
                edges = lin.wave(identifier, data, ppm=ppm, reply_ppm=reply)
                need(lin.read(edges) == (identifier, data), "LIN rate limit")
    header = lin.wave(18)
    edges = lin.wave(18, data)
    need(lin.pid(18) == 0x92 and lin.checksum(0x92, data) == 8, "wrong LIN fields")
    need(lin.read(lin.wave(18, data, jitter=shake(10_000))) == (18, data), "LIN jitter")
    shortest = [(0, 0), (round(13 * lin.BIT), 1)] + [(t - round(2 * lin.BIT), b) for t, b in edges[2:]]
    need(lin.read(shortest) == (18, data), "LIN break limit")
    for ident, missing in ((18, True), (19, False)):
        need(exchange(lin.Device(ident, data, missing), header)[1] == [], "unwanted LIN reply")
    bus, _ = exchange(lin.Device(18, data, ppm=19000), header)
    need(lin.read(bus) == (18, data), "missing LIN reply")
    spoiled, _ = exchange(lin.Device(18, data, spoil=True), header)
    parity = header[:12] + lin.serial([0x12], header[12][0], lin.BIT, lambda: 0)
    need(exchange(lin.Device(18, data), parity)[1] == [], "answered a bad PID")
    bad = refused(lin, spoiled)
    bad += refused(lin, parity, header=True)
    bad += refused(lin, moved(edges, 1, -2 * lin.BIT))
    bad += refused(lin, moved(edges, 1, 1.5 * lin.BIT))
    bad += refused(lin, moved(edges, 5, 0.2 * lin.BIT))
    bad += refused(lin, lin.wave(18, data, ppm=5001))
    bad += refused(lin, lin.wave(18, data, reply_ppm=-30000))
    bad += refused(lin, header)
    bad += refused(lin, header + [(t + round(17 * lin.BIT), b) for t, b in edges[len(header):]])
    return bad


if __name__ == "__main__":
    total = 0
    for check in (check_spdif, check_cec, check_mdio, check_lin, check_nec, check_dshot):
        print(check.__name__)
        count = check()
        need(count >= 5, "too few damaged signals")
        total += count
        print(f"  passed, {count} damaged signals refused")
    print(f"6 judges passed, {total} damaged signals refused")
    if "--sigrok" in sys.argv:
        outside()
    else:
        print("sigrok not run. Use --sigrok to compare with the external decoders.")
