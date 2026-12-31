# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""FlexRay 2.1A, sections 3.2, 4, 5 and table B-33. Frame peer only.
One frame on an ideal logic channel. Samples (ps, level) with idle before
and a final observation after idle detection. No cluster schedule, clock
correction, startup state machine or analog propagation. dts counts low
bits from FES to a chosen minislot action point, zero for static.
"""

from typing import NamedTuple

from standards import need

TSS = {2_500_000: (3, 5), 5_000_000: (4, 8), 10_000_000: (6, 15)}
SEED = {"A": 0xFEDCBA, "B": 0xABCDEF}


class Frame(NamedTuple):
    identifier: int
    cycle: int
    payload: bytes
    preamble: bool = False
    null: bool = False
    sync: bool = False
    startup: bool = False


def check(frame, dts):
    need(1 <= frame.identifier <= (2047 if dts else 1023), "invalid slot")
    need(0 <= frame.cycle <= 63, "invalid cycle")
    need(len(frame.payload) <= 254 and len(frame.payload) % 2 == 0, "expected 0..127 words")
    need(not frame.startup or frame.sync, "startup without sync")
    need(not frame.null or not (frame.preamble or any(frame.payload)), "nonempty null frame")
    need(not frame.preamble or frame.payload, "missing preamble")
    need(dts >= 0 and not (dts and (frame.null or frame.sync)), "invalid dynamic frame")


def crc(bits, width, polynomial, initial):
    # Section 4.5. Divide the complete polynomial, high bit first.
    remainder = (int(bits, 2) << width) ^ (initial << len(bits))
    generator = (1 << width) | polynomial
    while remainder.bit_length() > width:
        remainder ^= generator << (remainder.bit_length() - width - 1)
    return remainder


def frame_bytes(frame, channel):
    flags = (frame.preamble << 3) | (not frame.null) << 2 | frame.sync << 1 | frame.startup
    prefix = f"{flags:05b}{frame.identifier:011b}{len(frame.payload) // 2:07b}"
    hcrc = crc(prefix[3:], 11, 0x385, 0x1A)
    bits = prefix + f"{hcrc:011b}{frame.cycle:06b}"
    bits += "".join(f"{b:08b}" for b in frame.payload)
    trailer = crc(bits, 24, 0x5D6DCB, SEED[channel])
    return int(bits, 2).to_bytes(len(bits) // 8, "big") + trailer.to_bytes(3, "big")


def wave(frame, channel="A", rate=10_000_000, ppm=0, tss=None, dts=0):
    """ppm is deviation of the bit period. Default TSS is the shortest."""
    need(rate in TSS and channel in SEED and abs(ppm) <= 1500, "bad cluster parameters")
    minimum, maximum = TSS[rate]
    if tss is None:
        tss = minimum
    need(minimum <= tss <= maximum, "TSS out of range")
    check(frame, dts)
    period = (10**12 // rate) * (1 + ppm / 1e6)
    body = "".join(f"10{b:08b}" for b in frame_bytes(frame, channel))
    bits = "1" * 12 + "0" * tss + "1" + body + "01" + "0" * dts + "1" * 12
    return [(round(i * period), int(b)) for i, b in enumerate(bits)
            if not i or bits[i - 1] != b] + [(round(len(bits) * period), 1)]


def read(edges, channel="A", rate=10_000_000, dts=0):
    need(rate in TSS and channel in SEED, "unknown rate or channel")
    need(len(edges) > 3 and edges[0][1] == edges[-1][1] == 1, "expected idle high")
    period = 10**12 // rate
    runs = []
    for (t, level), (end, new) in zip(edges, edges[1:]):
        need(t < end and new in (0, 1), "bad sample")
        if runs and runs[-1][0] == level:
            runs[-1][1] += end - t
        else:
            runs.append([level, end - t])
    need(len(runs) >= 5 and runs[-1][0] == 1, "missing idle or frame")
    # Final high includes the last FES or DTS bit and the idle delimiter.
    need(runs[-1][1] * 10000 >= 12 * period * 9985, "short channel idle")
    data = []
    for level, length in runs[1:-1]:
        count = round(length / period)
        need(count and abs(length - count * period) * 10000 <= 15 * count * period,
             f"out of tolerance run of {length} ps")
        data.append(str(level) * count)
    minimum, maximum = TSS[rate]
    need(minimum <= len(data[0]) <= maximum, "bad TSS")
    bits = "".join(data[1:]) + "1"
    tail = "01" + ("0" * dts + "1" if dts else "")
    need(bits.startswith("1") and bits.endswith(tail), "bad FSS or FES/DTS")
    body = bits[1:-len(tail)]
    need(len(body) >= 80 and len(body) % 10 == 0, "incomplete frame")
    need(all(body[i:i + 2] == "10" for i in range(0, len(body), 10)), "bad BSS")
    raw = "".join(body[i + 2:i + 10] for i in range(0, len(body), 10))
    need(raw[0] == "0", "reserved bit")
    need(len(raw) == 64 + int(raw[16:23], 2) * 16, "wrong word count")
    # A correct codeword, including its check bits, has zero residue.
    need(crc(raw[3:34], 11, 0x385, 0x1A) == 0, "header CRC")
    need(crc(raw, 24, 0x5D6DCB, SEED[channel]) == 0, "frame CRC")
    payload = bytes(int(raw[i:i + 8], 2) for i in range(40, len(raw) - 24, 8))
    frame = Frame(int(raw[5:16], 2), int(raw[34:40], 2), payload, raw[1] == "1",
                  raw[2] == "0", raw[3] == "1", raw[4] == "1")
    check(frame, dts)
    return frame


def device(edges, expected, **settings):
    """Observe one assigned frame, including the slot and cycle."""
    got = read(edges, **settings)
    need(got == expected, f"peer received {got}, expected {expected}")
    return got
