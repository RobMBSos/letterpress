# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""USB Power Delivery on the CC wire. Times are in ps. A level is 0, 1 or None when nobody drives.

read(trace)              one transmission of the chip, [(ps, level), ...] from the rest before it: a Message, or Wrong
transmissions(trace)     cuts a long record at the silences. Give each part to read
wave(header, objects)    a right signal, [(ps, level), ...]. off, shake, drift: errors of the far end. spoil: a wrong one
header(kind, ...)        the 16 bits of a header. check_answer(message, answer): GoodCRC in time. check_gap(a, b)
Port(...)                the far end: step(ps, level the chip drives or None) gives what the port drives, None for nothing.
                         Call it at every change of the chip and when `due` (ps) comes. It answers with GoodCRC. send()
                         queues its own message. heard, sent, failed and errors tell what happened. silent=n, spoil=n
Outside the chip: a driver of 0 to 1.125 V with slow edges and a comparator at about 0.55 V.

Source: USB Power Delivery Specification, Revision 3.0, Version 1.1 (USB-IF, 2017-01-12). "5.8.4" is a section of it.
If the record shows None while CC is released, the start and the end of the driving are checked too. A record that
has only 0 and 1 works as well, but then nobody checks when the chip let go of the wire.
Not covered: extended messages that are not chunked, Fast Role Swap, BIST carrier, the voltages and slopes of the masks.
"""

import random
import sys
import zlib
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import Wrong, need  # noqa: E402

US = 1_000_000
UI = 1e12 / 300e3                       # one bit at 300 kb/s, table 5-17
SLOWEST, FASTEST = 270e3, 330e3         # fBitRate, table 5-17
DRIFT = 0.0025                          # pBitRate, table 5-18 and section 5.8.5.3
EDGE_TX = 0.015                         # of a bit: X1Tx, X7Tx, X8Tx and X14Tx of table 5-14
EDGE_RX = 0.07                          # of a bit: X1Rx, X4Rx, X5Rx and X8Rx of table 5-16
HOLD_LOW = 1 * US                       # tHoldLowBMC, at least, table 5-18
END_DRIVE = 23 * US                     # tEndDriveBMC, at most, table 5-18
START_DRIVE = 1 * US                    # tStartDrive, before or after the first bit, table 5-18
FRAME_GAP = 25 * US                     # tInterFrameGap, at least, table 5-18
IDLE = 12 * US                          # tTransitionWindow, at least, table 5-19 and section 5.8.6.1
TRANSMIT = 195 * US                     # tTransmit, at most, table 6-53 and section 6.6.1
RECEIVE = (900 * US, 1100 * US)         # tReceive, table 6-53 and section 6.6.1
RETRY = 75 * US                         # tRetry, at most, table 6-53 and section 6.6.1
ROUND = 1_000                           # 1 ns, for times that were rounded on the way
RETRIES = 2                             # nRetryCount, table 6-55

HEX = [0b11110, 0b01001, 0b10100, 0b10101, 0b01010, 0b01011, 0b01110, 0b01111,
       0b10010, 0b10011, 0b10110, 0b10111, 0b11010, 0b11011, 0b11100, 0b11101]      # table 5-1  # fmt: skip
SYNC1, SYNC2, SYNC3, RST1, RST2, EOP = 0b11000, 0b10001, 0b00110, 0b00111, 0b11001, 0b01101
SETS = {                                                   # tables 5-5 to 5-9, 5-11 and section 5.6.5
    "SOP": (SYNC1, SYNC1, SYNC1, SYNC2), "SOP'": (SYNC1, SYNC1, SYNC3, SYNC3), "SOP''": (SYNC1, SYNC3, SYNC1, SYNC3),
    "SOP'_Debug": (SYNC1, RST2, RST2, SYNC3), "SOP''_Debug": (SYNC1, RST2, SYNC3, SYNC2),
    "Hard Reset": (RST1, RST1, RST1, RST2), "Cable Reset": (RST1, SYNC1, RST1, SYNC3),
}  # fmt: skip
RESETS = ("Hard Reset", "Cable Reset")
PREAMBLE = [0, 1] * 32                                     # section 5.6.1.1

# Message types of tables 6-5 and 6-6. Control messages have no data objects.
GOOD_CRC, ACCEPT, REJECT, PS_RDY, GET_SOURCE_CAP, SOFT_RESET = 1, 3, 4, 6, 7, 13
SOURCE_CAPABILITIES, REQUEST, SINK_CAPABILITIES, VENDOR_DEFINED = 1, 2, 4, 15


class Message(namedtuple("Message", "sop header objects start end bit")):
    """What one transmission held. start and end: of its first and last bit. bit: the mean length of a bit."""

    kind = property(lambda self: self.header & 31)
    count = property(lambda self: self.header >> 12 & 7)
    id = property(lambda self: self.header >> 9 & 7)
    is_good_crc = property(lambda self: self.header is not None and self.header & 0xF01F == GOOD_CRC)


def header(kind, count=0, id=0, source=0, dfp=0, revision=2):
    """Table 6-1. source and dfp are the roles of the port that sends. revision 1 is 2.0 and 2 is 3.0."""
    return count << 12 | id << 9 | source << 8 | revision << 6 | dfp << 5 | kind


def payload(head, objects=()):
    """The bytes under the check sum, the low byte of every number first (section 5.5)."""
    return head.to_bytes(2, "little") + b"".join(o.to_bytes(4, "little") for o in objects)


def crc(data):
    """Section 5.6.2: polynomial 04C11DB7, start with ones, bit 0 of each byte first, complemented."""
    return zlib.crc32(data).to_bytes(4, "little")


def symbols_of(data):
    return [HEX[nibble] for byte in data for nibble in (byte & 15, byte >> 4)]


def symbol_bits(symbols):
    return [s >> k & 1 for s in symbols for k in range(5)]


# ---- Speaking ----------------------------------------------------------------------------------

def frame_bits(head, objects=(), sop="SOP", spoil=None):
    """All bits of a transmission. spoil: "crc", "symbol", "eop", "sop", "preamble" or "count"."""
    preamble = PREAMBLE[4:] if spoil == "preamble" else PREAMBLE
    start = (SYNC1, SYNC2, SYNC1, SYNC1) if spoil == "sop" else SETS[sop]
    if sop in RESETS:
        return preamble + symbol_bits(start)
    data = payload(head, objects)
    if spoil == "count":                                   # the header promises one more data object
        data = payload((head & ~0x7000) | (len(objects) + 1) << 12, objects)
    tail = crc(data)
    if spoil == "crc":
        tail = bytes([tail[0] ^ 1]) + tail[1:]
    body = symbols_of(data + tail)
    if spoil == "symbol":
        body[1] = 0b00001                                  # reserved in table 5-1
    return preamble + symbol_bits([*start, *body, *([] if spoil == "eop" else [EOP])])


def wave(head, objects=(), sop="SOP", off=0.0, shake=0.0, drift=0.0, lead=50 * US, early=0, rng=None, spoil=None, beyond=False):
    """A transmission as the standard wants it, after `lead` of silence.

    off: the bit rate is so much higher, up to 0.1. shake: every edge moves by up to that part of a bit,
    0.015 for a transmitter and 0.07 at a receiver. drift: the rate changes slowly by that part after the
    preamble, up to 0.0025 less shake / 8, because moved edges change the mean of 32 bits too. early: the
    wire is driven that long before the first bit. beyond=True lifts the limits."""
    steady = abs(off) <= 0.1 + 1e-9 and abs(drift) + min(shake, EDGE_TX) / 8 <= DRIFT
    if not beyond and not (steady and 0 <= shake <= EDGE_RX and abs(early) <= START_DRIVE):
        raise ValueError("outside of the standard")
    return wave_of_bits(frame_bits(head, objects, sop, spoil), off, shake, drift, lead, early, rng)


def wave_of_bits(bits, off=0.0, shake=0.0, drift=0.0, lead=50 * US, early=0, rng=None):
    rng = rng or random.Random(0)
    move = lambda: rng.uniform(-shake, shake) * bit
    bit, t, level, out = UI / (1 + off), float(lead), 0, [(0, None), (round(lead - early), 0)]
    last = 0
    for k, b in enumerate(bits):
        if k:                                              # an edge starts every bit, section 5.8
            level ^= 1
            out.append((round(t + move()), level))
        if b:
            level ^= 1
            out.append((round(t + bit / 2 + move()), level))
        t += bit / (1 + drift * max(0, k - 63) / max(1, len(bits) - 64))
        last = t
    level ^= 1                                             # the edge that ends the last bit, section 5.8.1
    out.append((round(last), level))
    if level:
        out.append((round(last + bit), 0))
    out.append((round(last + bit * level + 5 * US), None))
    return out


# ---- Reading -----------------------------------------------------------------------------------

def tidy(trace):
    """The trace without entries that change nothing."""
    return [entry for k, entry in enumerate(trace) if not k or entry[1] != trace[k - 1][1]]


def transmissions(trace):
    """Cuts a record where no edge comes for tTransitionWindow. Each part begins with the rest before it."""
    trace = tidy(trace)
    parts, now = [], [trace[0]]
    for k in range(1, len(trace)):
        quiet = trace[k][0] - trace[k - 1][0] >= IDLE and trace[k][1] is not None
        if quiet and len(now) > 1:
            parts.append(now)
            now = [trace[k - 1]]
        elif quiet:
            now = [trace[k - 1]]
        now.append(trace[k])
    return parts + [now] if len(now) > 1 else parts


def decode(trace, edge=EDGE_TX):
    """The bits, the time at which each begins, and what comes after them: (Message, rest of the trace)."""
    levels = [level for _, level in trace]
    need(len(trace) > 100, f"only {len(trace)} edges")
    first = 1                                              # the entry with the first level of the frame
    if levels[0] == 1:
        need(levels[1] == 0, "the preamble starts with a low level")
        lost = False
    elif levels[0] is None:
        need(levels[1] == 0, "the transmitter must start by driving a low level")
        lost = True                                        # the driving may begin up to 1 us early or late
    else:
        first, lost = 0, True                              # the first edge cannot be seen, 5.8.1 allows that
    one = first + 1                                        # the edge that begins the second bit, a one
    guess = (trace[one + 93][0] - trace[one][0]) / 62      # 31 times one and zero: three edges for two bits
    need(1e12 / FASTEST * (1 - 2 * edge / 62) <= guess <= 1e12 / SLOWEST * (1 + 2 * edge / 62),
         f"{1e9 / guess:.1f} kb/s in the preamble, 270 to 330 are allowed (or this is no preamble)")
    if not lost:
        width = trace[one][0] - trace[first][0]
        need(abs(width - guess) <= 2 * edge * guess, f"the first bit lasts {width / US:.2f} us")
    elif levels[0] is None:
        late = trace[first][0] - (trace[one][0] - guess)
        need(abs(late) <= START_DRIVE + edge * guess, f"driven from {late / US:.2f} us after the first bit begins, 1 us is allowed")

    bits, begin, k, bit, message = [0], [trace[one][0] - guess], one, guess, None

    def stay(k):
        need(k + 1 < len(trace), f"the signal stops in bit {len(bits)}, before an end of packet")
        need(trace[k][1] is not None, f"nobody drives the wire in bit {len(bits)}")
        return trace[k + 1][0] - trace[k][0]

    def take(count):
        nonlocal k
        for _ in range(count):
            begin.append(trace[k][0])
            width = stay(k)
            room = 2 * edge * bit + DRIFT * bit            # both ends of a stay may move
            if abs(width - bit) <= room:
                bits.append(0)
                k += 1
                continue
            need(abs(width - bit / 2) <= room, f"a level of {width / US:.3f} us in bit {len(bits)}, a bit is {bit / US:.3f}")
            need(abs(stay(k + 1) - bit / 2) <= room, f"half a one in bit {len(bits)}")
            bits.append(1)
            k += 2

    def symbol():
        take(5)
        return sum(b << i for i, b in enumerate(bits[-5:]))

    take(63)
    need(bits == PREAMBLE, "the preamble is not 64 bits of zero and one in turn")
    bit = (trace[k][0] - begin[32]) / 32                   # the reference of section 5.8.5.3
    start = tuple(symbol() for _ in range(4))
    names = [name for name, codes in SETS.items() if codes == start]
    need(names, f"no ordered set: {' '.join(f'{s:05b}' for s in start)} (or a preamble that is not 64 bits long)")
    head, objects = None, ()
    if names[0] not in RESETS:
        nibbles = []
        while (s := symbol()) != EOP:
            need(s in HEX, f"symbol {s:05b} is not data and not the end of the packet")
            nibbles.append(HEX.index(s))
            need(len(nibbles) <= 2 * (2 + 28 + 4), "no end of packet after seven data objects")
        need(len(nibbles) % 2 == 0, "half a byte before the end of the packet")
        data = bytes(a | b << 4 for a, b in zip(nibbles[::2], nibbles[1::2]))
        need(len(data) >= 6, f"a packet of {len(data)} bytes")
        need(crc(data[:-4]) == data[-4:], "wrong CRC-32")
        head = int.from_bytes(data[:2], "little")
        need(len(data) == 6 + 4 * (head >> 12 & 7), f"{len(data) - 6} bytes of data, the header says {head >> 12 & 7} objects")
        need(head >> 6 & 3 != 3, "specification revision 3 is reserved (6.2.1.1.5)")
        objects = tuple(int.from_bytes(data[i : i + 4], "little") for i in range(2, len(data) - 4, 4))
    begin.append(trace[k][0])
    for i in range(65, len(begin)):
        mean = (begin[i] - begin[i - 32]) / 32
        room = DRIFT + 4 * max(0, edge - EDGE_TX) / 32
        need(abs(bit / mean - 1) <= room, f"the bit rate moved by {100 * abs(bit / mean - 1):.2f} % at bit {i}, 0.25 is allowed")
    message = Message(names[0], head, objects, round(begin[0]), begin[-1], (begin[-1] - begin[1]) / (len(bits) - 1))
    return message, trace[k:]


def check_end(message, rest):
    """Section 5.8.1: after the last edge high for one bit, if it went high, then low, then released."""
    end, level = rest[0]
    if level:
        need(len(rest) > 1, "the wire stays high after the packet")
        need(rest[1][1] == 0, "the wire must go low before it is released")
        high = rest[1][0] - end
        need(1e12 / FASTEST - ROUND <= high <= 1e12 / SLOWEST + ROUND, f"high for {high / US:.2f} us after the last bit, one bit is asked")
        rest = rest[1:]
    if len(rest) == 1:
        return                                             # the record ends, or does not show the release
    if rest[1][1] is None:
        need(rest[1][0] - rest[0][0] >= HOLD_LOW, f"low for only {(rest[1][0] - rest[0][0]) / US:.2f} us at the end, tHoldLowBMC is 1")
        need(rest[1][0] - end <= END_DRIVE, f"driven for {(rest[1][0] - end) / US:.1f} us after the last bit, tEndDriveBMC is 23")
        need(len(rest) == 2, "the wire is driven again right after the release")
    else:
        need(rest[1][0] - rest[0][0] >= HOLD_LOW and len(rest) == 2, "edges after the end of the packet")


def read(trace, edge=EDGE_TX):
    """Checks one transmission, from the rest before it to its release, and gives its Message.
    edge: how far an edge may be from its place, in bits. EDGE_TX is for the pins of a transmitter."""
    message, rest = decode(tidy(trace), edge)
    check_end(message, rest)
    return message


def check_gap(before, after):
    gap = after.start - before.end
    need(gap >= FRAME_GAP, f"{gap / US:.1f} us between two packets, tInterFrameGap is 25")


def check_answer(message, answer):
    """The answer to a good message (sections 6.3.1 and 6.6.1). Gives the time between them in ps."""
    need(answer.is_good_crc, "the answer is not a GoodCRC message")
    need(not answer.header >> 15, "GoodCRC with the extended bit")
    need(answer.sop == message.sop, f"the message came with {message.sop} and the answer with {answer.sop}")
    need(answer.id == message.id, f"GoodCRC for message {answer.id}, not {message.id}")
    check_gap(message, answer)
    need(answer.start - message.end <= TRANSMIT, f"GoodCRC after {(answer.start - message.end) / US:.1f} us, tTransmit is 195")
    return answer.start - message.end


# ---- The far end -------------------------------------------------------------------------------

class Port:
    """A port partner: physical and protocol layer of sections 5.8, 6.6.1 and 6.7.1.

    source, dfp: its roles. wait: ps from the end of a message to its GoodCRC. off, shake: its clock and edges.
    silent: so many good messages get no answer. spoil: so many answers have a wrong check sum.
    heard: Messages of the chip, without repeats. repeats: the repeated ones. answers: GoodCRC of the chip.
    sent, failed: its own (header, objects). errors: what the chip did wrong, in words."""

    def __init__(self, source=1, dfp=1, wait=60 * US, off=0.0, shake=0.0, rng=None, silent=0, spoil=0):
        if not FRAME_GAP <= wait <= TRANSMIT:
            raise ValueError("an answer comes after 25 to 195 us")
        self.source, self.dfp, self.wait, self.off, self.shake = source, dfp, wait, off, shake
        self.rng, self.silent, self.spoil = rng or random.Random(0), silent, spoil
        self.heard, self.repeats, self.answers, self.sent, self.failed, self.errors = [], [], [], [], [], []
        self.trace, self.level, self.edge, self.out, self.plan = [(0, None)], None, 0, None, []
        self.queue, self.tries, self.next_id, self.last_id = [], 0, 0, None
        self.free, self.expect, self.owed, self.holds = 50 * US, None, -US, None

    def send(self, kind, objects=(), spoil=None):
        """Queues a message of its own. Its number is filled in when it goes out."""
        self.queue.append((kind, tuple(objects), spoil))

    @property
    def due(self):
        """When step() has something to do even if no wire changes, or None."""
        times = [self.plan[0][0]] if self.plan else []
        if len(self.trace) > 1:
            times.append(self.edge + IDLE)
        elif not self.plan:
            if self.expect:
                times.append(self.expect[1])
            elif self.queue:
                times.append(self.free)
        if self.holds is not None:
            times.append(self.holds + END_DRIVE + 1)
        return min(times) if times else None

    def step(self, ps, level):
        if level != self.level:
            if self.out is not None and level is not None:
                self.errors.append(f"{ps}: the chip drives while the port sends")
            if self.holds is not None and level is None:
                self.holds = None
            elif self.out is None:
                self.trace.append((ps, level))
                self.edge = ps
            self.level = level
        if self.holds is not None and ps > self.holds + END_DRIVE:
            self.errors.append(f"{ps}: the chip still drives 23 us after its packet")
            self.holds = None
        if len(self.trace) > 1 and ps - self.edge >= IDLE:
            self.finish()
        if not self.plan and len(self.trace) == 1:
            if self.expect and ps >= self.expect[1]:       # CRCReceiveTimer
                self.expect = None
                self.retry()
            if self.queue and not self.expect and ps >= self.free:
                self.talk(ps)
        while self.plan and self.plan[0][0] <= ps:
            self.out = self.plan.pop(0)[1]
        return self.out

    def finish(self):
        """The wire is quiet: judges what the chip sent and answers it."""
        trace, self.trace = self.trace, [(self.edge, self.level)]
        if not any(level is not None for _, level in trace[1:]):
            return
        self.free = max(self.free, self.edge + FRAME_GAP)
        try:
            message, rest = decode(trace)
            self.free = max(self.free, message.end + FRAME_GAP)
            if self.level is not None:                     # the release is still to come
                self.holds = message.end
            check_end(message, rest)
            need(message.start >= self.owed, "the chip starts less than 25 us after the packet before, see tInterFrameGap")
        except Wrong as wrong:
            self.errors.append(f"{trace[1][0]}: {wrong}")
            return
        if message.sop in RESETS:
            self.next_id, self.last_id, self.expect, self.tries = 0, None, None, 0
            self.heard.append(message)
        elif message.sop != "SOP":
            self.heard.append(message)                     # for a cable plug: a port does not answer
        elif message.is_good_crc:
            self.answers.append(message)
            if not self.expect:
                self.errors.append(f"{message.start}: a GoodCRC that nobody waits for")
                return
            try:
                check_answer(self.expect[0], message)
            except Wrong as wrong:
                self.errors.append(f"{message.start}: {wrong}")
                return
            self.expect, self.tries, self.next_id = None, 0, (self.next_id + 1) % 8
            self.sent.append(self.queue.pop(0)[:2])
        else:
            if message.kind == SOFT_RESET and not message.count:
                self.next_id, self.last_id = 0, None
            again = message.id == self.last_id             # section 6.7.1.2
            (self.repeats if again else self.heard).append(message)
            self.last_id = message.id
            if self.silent:
                self.silent -= 1
                return
            head = header(GOOD_CRC, 0, message.id, self.source, self.dfp, 0)
            wrong, self.spoil = ("crc" if self.spoil else None), max(0, self.spoil - 1)
            self.play(max(message.end + self.wait, self.edge + IDLE), head, (), wrong)

    def play(self, start, head, objects, spoil):
        made = wave(head, objects, off=self.off, shake=self.shake, rng=self.rng, lead=0, spoil=spoil, beyond=True)[1:]
        self.plan = [(round(start) + ps, level) for ps, level in made]
        end = self.plan[-1][0]
        last = self.plan[-2] if self.plan[-3][1] == 0 else self.plan[-3]       # the edge that ends the last bit
        self.owed = last[0] + FRAME_GAP                    # nobody may start before that
        self.free = max(end, self.owed)
        return Message("SOP", head, tuple(objects), round(start), last[0], UI)

    def talk(self, ps):
        kind, objects, spoil = self.queue[0]
        mine = self.play(ps, header(kind, len(objects), self.next_id, self.source, self.dfp), objects, spoil)
        self.tries += 1
        self.expect = mine, mine.end + (RECEIVE[0] + RECEIVE[1]) // 2

    def retry(self):
        if self.tries > RETRIES:
            self.failed.append(self.queue.pop(0)[:2])
            self.tries, self.next_id = 0, (self.next_id + 1) % 8
