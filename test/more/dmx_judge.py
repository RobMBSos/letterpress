# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""DMX512 at 250 kb/s on one wire. Times are in ps. The level is that of "data +": 1 is the mark (idle), 0 the space.

read(trace, end)         what the chip sent, [(ps, level), ...] from a mark before the first break: a list of Packets.
                         end: when the record stopped. Without it the last packet is not checked for its length
wave(packets)            a right signal of one or more packets, [(ps, level), ...]. A packet is bytes: the START code
                         (0 for dimmers), then up to 512 slots. brk, mab, slot_gap, mbb, period: its times in us.
                         off, shake: errors of the far end. spoil = (packet, slot, "stop", "stop2" or "start")
There is no device: nobody answers. Outside the chip: an RS-485 driver, or a receiver, and the 120 ohm at the end.

Source: ANSI E1.11-2008 (R2018), public at tsp.esta.org. Table 6 is for a transmitter, table 7 for a receiver.
wave can go to the limits of table 7, which are wider. read uses those of table 6, or of table 7 with receiver=True.
"""

import random
import sys
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import need  # noqa: E402

US = 1_000_000
BIT = 4 * US                                               # tables 6 and 7
BIT_LIMITS = (3.92 * US, 4.08 * US)                        # tables 6 and 7
BREAK_TX, BREAK_RX = 92 * US, 88 * US                      # at least, designation 1
MAB_TX, MAB_RX = 12 * US, 8 * US                           # at least, designation 2
SECOND = 1_000_000 * US                                    # designations 2, 9 and 10 stay below it
PERIOD_TX = (1204 * US, SECOND)                            # break to break, designations 11 and 13 of table 6
PERIOD_RX = (1196 * US, 1.25 * SECOND)                     # the same in table 7
SLOTS = 513                                                # with the START code, 8.1
ROUND = 1_000                                              # 1 ns, for times that were rounded on the way

Packet = namedtuple("Packet", "slots brk mab start end")   # slots[0] is the START code. brk and mab in ps


# ---- Speaking ----------------------------------------------------------------------------------

def slot_levels(byte, spoil=None):
    """Table 5: start bit, eight bits with the lowest first, two stop bits."""
    out = [0, *(byte >> k & 1 for k in range(8)), 1, 1]
    if spoil:
        out[{"start": 0, "stop": 9, "stop2": 10}[spoil]] ^= 1
    return out


def most_shake(off=0.0):
    """How far every edge may move so that each bit stays inside 3.92 to 4.08 us, in ps."""
    bit = BIT / (1 + off)
    return min(bit - BIT_LIMITS[0], BIT_LIMITS[1] - bit) / 2


def wave(packets, brk=176, mab=12, slot_gap=0, mbb=0, period=1204, off=0.0, shake=0, lead=100, rng=None, spoil=None, beyond=False):
    """Packets after a mark of `lead` us. off: so much faster, up to about 0.02. shake: every edge of a slot moves by up
    to so many ps, see most_shake. period: the mark before a break grows until break to break takes that long. A receiver has to take 1196."""
    packets = [packets] if isinstance(packets, (bytes, bytearray)) else packets
    times = brk * US >= BREAK_RX and period * US >= PERIOD_RX[0] and MAB_RX <= mab * US < SECOND
    if not beyond and not (
        times and 0 <= slot_gap * US < SECOND and 0 <= mbb * US < SECOND
        and 0 <= shake <= most_shake(off) + 1 and all(1 <= len(p) <= SLOTS for p in packets)
    ):
        raise ValueError("outside of the standard")
    rng = rng or random.Random(0)
    bit, t, out = BIT / (1 + off), lead * US, [(0, 1)]

    def put(ps, level):
        if out[-1][1] != level:
            out.append((round(ps), level))

    for n, packet in enumerate(packets):
        start = t
        put(t, 0)
        t += brk * US
        put(t, 1)
        t += mab * US
        for k, byte in enumerate(packet):
            hurt = spoil[2] if spoil and spoil[:2] == (n, k) else None
            for i, level in enumerate(slot_levels(byte, hurt)):
                put(t + i * bit + rng.uniform(-shake, shake) * (i > 0 or k > 0), level)
            t += 11 * bit + slot_gap * US + (2 * shake if shake else 0)
        put(t, 1)
        t = max(t + mbb * US, start + period * US)
    return out


# ---- Reading -----------------------------------------------------------------------------------

def tidy(trace):
    """The trace without entries that change nothing."""
    return [entry for k, entry in enumerate(trace) if not k or entry[1] != trace[k - 1][1]]


def read(trace, end=None, receiver=False):
    """Every packet in a trace. It must begin with the mark before a break, and nothing else may be on the wire.
    receiver=True takes what a receiver has to take (table 7), not only what a transmitter may send (table 6)."""
    BREAK, MAB, PERIOD = (BREAK_RX, MAB_RX, PERIOD_RX) if receiver else (BREAK_TX, MAB_TX, PERIOD_TX)
    trace = tidy(trace)
    need(trace[0][1] == 1, "the wire must be at mark before the first break")
    need(trace[-1][1] == 1, "the wire stays low at the end")
    stays = [(ps, level, trace[k + 1][0] - ps if k + 1 < len(trace) else None) for k, (ps, level) in enumerate(trace)]
    packets, k = [], 1
    while k < len(stays):
        start, level, low = stays[k]
        need(low >= BREAK - ROUND, f"low for {low / US:.2f} us at {start / US:.1f} us, a break lasts {BREAK // US} at least")
        need(low < SECOND, "a break of a second")
        if packets:
            period, before = start - packets[-1].start, start - packets[-1].end
            need(PERIOD[0] - ROUND <= period <= PERIOD[1], f"{period / US:.1f} us from break to break, at least {PERIOD[0] // US} are asked")
            need(before < SECOND, "a mark before break of a second")
        _, _, mab = stays[k + 1]
        need(mab is not None, "nothing follows the break")
        need(MAB - ROUND <= mab < SECOND, f"a mark after break of {mab / US:.2f} us, {MAB // US} are asked at least")
        slots, k, last = [], k + 2, None
        while k < len(stays) and stays[k][2] < BREAK_RX:   # a slot begins with every low that is no break
            byte, k, begin, stop = slot(stays, k, len(slots))
            slots.append(byte)
            need(last is None or begin - last < SECOND, "a second between two slots")
            need(len(slots) <= SLOTS, "more than 512 slots after the START code")
            last = stop
        packets.append(Packet(bytes(slots), low, mab, start, round(last)))
    need(packets, "no packet")
    if end is not None:
        need(end - packets[-1].start >= PERIOD[0], f"the record stops before the shortest packet is over, {PERIOD[0] // US} us")
    return packets


def slot(stays, k, number):
    """One slot that begins with stay k: (byte, the next stay that begins a slot or a break, its start, its end)."""
    begin, at, levels = stays[k][0], 0, []
    while at < 9:
        ps, level, width = stays[k]
        if level == 1 and (width is None or ps + width - begin >= 9 * BIT_LIMITS[0] - ROUND):
            levels += [1] * (9 - at)                       # high up to the stop bits and over them
            break
        to = ps + width - begin
        need(level == 1 or to <= 9 * BIT_LIMITS[1] + ROUND, f"slot {number}: the first stop bit is low")
        fits = [i for i in range(at + 1, 10) if i * BIT_LIMITS[0] - ROUND <= to <= i * BIT_LIMITS[1] + ROUND]
        need(fits, f"slot {number}: an edge {to / US:.3f} us after its start, a bit has 3.92 to 4.08 us")
        levels += [level] * (fits[0] - at)
        at, k = fits[0], k + 1
    ps, level, width = stays[k]
    need(level == 1, f"slot {number}: the first stop bit is low")
    stop = begin + 11 * BIT_LIMITS[0]
    need(width is None or ps + width >= stop - ROUND, f"slot {number}: less than two stop bits")
    byte = sum(b << i for i, b in enumerate(levels[1:9]))
    return byte, k + 1, begin, min(begin + 11 * BIT, ps + width if width else begin + 11 * BIT)
