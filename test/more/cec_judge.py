# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""HDMI-CEC, open drain with external pull-up. One message including header.
wave(message, ack=False, ppm=0, jitter=lambda: 0) -> edges from first fall.
ack=False gives initiator alone, True adds low ACKs (direct address).
read(bus, follower=None) -> (bytes, list of ACK bits, 0 if pulled low).
The result has .cut set if the initiator stopped at the first NACK before EOM.
Optional follower edges (1=released) check who answered and onset delay.
Device(address, missing=False).step(ps, initiator_level) -> 0 or None.
Call on changes and at .due (ps or None). No check sum. Positive ppm faster.
jitter() adds ps per edge. A broadcast succeeds with ACK bits of 1.
"""

from standards import Wrong, need, number

# Public source for HDMI-CEC: ST AN4066 rev 1, sections 1.2 and 1.3,
# figures 1 to 5 (pp. 6-8). Start 3.7/4.5 ms, data 1.5 or 0.6/2.4 ms.
# Up to 14 operands after header and opcode. Address 15 is broadcast.
US = 1_000_000


def wave(message, ack=False, ppm=0, jitter=lambda: 0):
    need(1 <= len(message) <= 16, "CEC needs 1 to 16 blocks")
    scale = US / (1 + ppm / 1e6)
    edges = []

    def pulse(start, width):
        edges.append((round(start * scale + (jitter() if start else 0)), 0))
        edges.append((round((start + width) * scale + jitter()), 1))

    pulse(0, 3700)
    at = 4500
    for i, byte in enumerate(message):
        for bit in number(byte, 8) + [i == len(message) - 1, not ack]:
            pulse(at, 600 if bit else 1500)
            at += 2400
    return edges


def low_bit(duration):
    if 400 * US <= duration <= 800 * US:
        return 1
    need(1300 * US <= duration <= 1700 * US, f"invalid CEC low of {duration} ps")
    return 0


def pulses(trace):
    if trace and trace[0][1] == 1:
        trace = trace[1:]
    need(len(trace) % 2 == 0, "CEC held low")
    result = []
    for (a, low), (b, high) in zip(trace[::2], trace[1::2]):
        need((low, high) == (0, 1) and a < b, "bad CEC pulse")
        need(not result or result[-1][1] < a, "overlapping CEC pulses")
        result.append((a, b))
    return result


class Reading(tuple):
    """Keep the original pair for callers that unpack or compare it."""

    def __new__(cls, message, replies, cut):
        pair = super().__new__(cls, (message, replies))
        pair.cut = cut
        return pair


def read(bus, follower=None):
    marks = pulses(bus)
    need(11 <= len(marks) <= 161 and len(marks) % 10 == 1, "wrong CEC block count or length")
    bits = []
    for i, (a, b) in enumerate(marks):
        if i == 0:
            need(3500 * US <= b - a <= 3900 * US, "wrong CEC start low")
            lo, hi = 4300, 4700
        else:
            bits.append(low_bit(b - a))
            lo, hi = 2050, 2750
        if i + 1 < len(marks):
            need(lo * US <= marks[i + 1][0] - a <= hi * US, f"wrong duration of CEC bit {i}")
    message, replies, lows = bytearray(), [], []
    for i in range(0, len(bits), 10):
        message.append(sum(x << (7 - j) for j, x in enumerate(bits[i:i + 8])))
        eom, ack = bits[i + 8:i + 10]
        need(not eom or i + 10 == len(bits), "misplaced CEC end of message")
        replies.append(ack)
        if not ack:
            lows.append(marks[i + 10])
    # Linux CEC pin error injection, "Transmit Messages", tx-ignore-nack-until-eom:
    # the initiator can finish the message or stop at the first refusal.
    # See also Linux v6.12 drivers/media/cec/core/cec-pin.c, lines 603-619.
    cut = not eom
    if cut:
        nack = 0 if message[0] & 15 == 15 else 1
        need(len(message) < 16 and replies[-1] == nack and nack not in replies[:-1],
             "misplaced CEC end of message")
    if follower is not None:
        answers = pulses(follower)
        need(len(answers) == len(lows), "unexpected or missing follower pulse")
        for (start, end), (a, b) in zip(lows, answers):
            need(0 <= a - start <= 350 * US and b == end, "late or misplaced CEC acknowledge")
    return Reading(bytes(message), replies, cut)


class Device:
    """A follower of directed frames. Broadcast success leaves the line free."""

    def __init__(self, address, missing=False):
        need(0 <= address < 15, "invalid follower address")
        self.address, self.missing = address, missing
        self.last, self.start, self.due = 1, None, None
        self.bits, self.selected = None, False

    def step(self, ps, levels):
        if self.due is not None and ps >= self.due:
            self.due = None
        if levels != self.last:
            self.last = levels
            if not levels:
                if self.bits is not None:
                    lo, hi = (4300, 4700) if self.header and not self.bits else (2050, 2750)
                    if not lo * US <= ps - self.start <= hi * US:
                        self.bits, self.selected = None, False
                self.start = ps
                if self.bits is not None and len(self.bits) == 9 and self.selected:
                    self.due = ps + 1500 * US
            else:
                width = ps - self.start
                if 3500 * US <= width <= 3900 * US:
                    self.bits, self.selected, self.header = [], False, True
                elif self.bits is not None:
                    bit = low_bit(width)
                    if len(self.bits) == 9:
                        need(bit == 1, "CEC initiator must release ACK")
                        self.bits = None if self.bits[8] else []
                        self.header = False
                    else:
                        self.bits.append(bit)
                        if self.header and len(self.bits) == 8:
                            self.selected = not self.missing and self.bits[4:] == number(self.address, 4)
        return 0 if self.due is not None else None
