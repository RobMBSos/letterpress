# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Ethernet, USB, I2C, CAN, SWD, JTAG, PS/2, 1-Wire and LED strips as their standards describe them.

This file knows nothing about Letterpress. It imports nothing from tools/, model/ or src/,
so a mistake in our alphabets, assembler or model cannot hide here. Every function works on a
trace, a list of (time in ns, level), and raises Wrong when the signal breaks a rule.
test_standards.py damages good signals on purpose and expects each one to be refused.
"""

import zlib


class Wrong(AssertionError):
    pass


def need(condition, text):
    if not condition:
        raise Wrong(text)


def bits_of(data):
    """Ethernet and USB send the least significant bit of every byte first."""
    return [byte >> k & 1 for byte in data for k in range(8)]


def bytes_of(bits):
    need(len(bits) % 8 == 0, f"{len(bits)} bits are not whole bytes")
    return bytes(sum(b << k for k, b in enumerate(bits[i : i + 8])) for i in range(0, len(bits), 8))


# ---- 10BASE-T, IEEE 802.3 clauses 3, 7 and 14 ----------------------------------------------
# The level is the sign of the differential pair: +1, -1, or 0 with nobody driving.
HALF = 50.0                     # half a bit at 10 Mb/s


def ethernet_wave(frame, preamble=7, ppm=0, jitter=lambda: 0.0):
    """The signal of one frame. `frame` has no check sequence, which is added here."""
    body = bytes([0x55] * preamble + [0xD5]) + frame + zlib.crc32(frame).to_bytes(4, "little")
    half, t, wave, last = HALF * (1 + ppm / 1e6), 0.0, [], 0
    for bit in bits_of(body):
        for level in ((-1, 1) if bit else (1, -1)):        # a one rises in the middle of its cell
            if level != last:
                wave.append((t + (jitter() if wave else 0.0), level))
                last = level
            t += half
    if last != 1:
        wave.append((t, 1))
    wave.append((t + 6 * half, 0))                         # start of idle: positive, then silence
    return wave


def ethernet_frame(trace, tolerance=8.0):
    """Checks one transmission and returns the frame without its check sequence."""
    need(len(trace) > 100, f"only {len(trace)} edges")
    need(trace[0][1] == -1, "the first bit of the preamble is a one, which starts low")
    need(trace[-1][1] == 0, "the transmitter never stops")
    halves, held = [], 0.0
    for k, ((t0, level), (t1, _)) in enumerate(zip(trace, trace[1:])):
        need(level != 0, f"the signal stops for a moment at {t0:.0f} ns")
        width = t1 - t0
        if k == len(trace) - 2:
            need(level == 1, "the start of idle must be positive")
            held = width
            break
        count = round(width / HALF)
        need(count in (1, 2) and abs(width - count * HALF) <= tolerance, f"a level of {width:.1f} ns at {t0:.0f} ns")
        halves += [level] * count
    if len(halves) % 2:                                    # the last one ends inside the start of idle
        halves.append(1)
        held -= HALF
    need(held >= 250, f"the start of idle lasts {held:.0f} ns, at least 250 are needed")
    need(held <= 450, f"the start of idle lasts {held:.0f} ns, which is too long")
    bits = []
    for k in range(0, len(halves), 2):
        need(halves[k] != halves[k + 1], f"bit {k // 2} has no edge in the middle")
        bits.append(1 if halves[k + 1] == 1 else 0)
    length = trace[-2][0] - trace[0][0]
    need(abs(length / (len(halves) * HALF) - 1) < 0.003, "the average rate is off")
    need(bits[:64] == [1, 0] * 31 + [1, 1], "wrong preamble or start of frame delimiter")
    body = bytes_of(bits[64:])
    need(len(body) >= 64, f"a frame of {len(body)} bytes is too short")
    need(zlib.crc32(body[:-4]).to_bytes(4, "little") == body[-4:], "wrong frame check sequence")
    return body[:-4]


# ---- USB low speed, USB 2.0 chapters 7 and 8 -------------------------------------------------
# The level is a letter: J (D- high, the idle state at low speed), K (D+ high), 0 (both low).
BIT = 1e9 / 1.5e6
OUT, IN, SETUP, DATA0, DATA1, ACK, NAK, STALL = 0xE1, 0x69, 0x2D, 0xC3, 0x4B, 0xD2, 0x5A, 0x1E


def usb_remainder(bits, width, polynomial):
    """The check sum as the standard defines it: start with ones, send the complement, top bit first."""
    r = (1 << width) - 1
    for b in bits:
        top = r >> width - 1
        r = r << 1 & (1 << width) - 1
        if top != b:
            r ^= polynomial
    return [1 - (r >> k & 1) for k in range(width - 1, -1, -1)]


def usb_token(pid, address, endpoint):
    field = [address >> k & 1 for k in range(7)] + [endpoint >> k & 1 for k in range(4)]
    return bits_of([pid]) + field + usb_remainder(field, 5, 0b00101)


def usb_data(pid, payload):
    return bits_of([pid]) + bits_of(payload) + usb_remainder(bits_of(payload), 16, 0x8005)


def usb_wave(bits, rate=1.0, jitter=lambda: 0.0):
    """Sync, the packet with stuffed zeros and the end of packet. The last entry releases the bus as 'Z'."""
    t, level, wave, ones = 0.0, "J", [], 0
    sent = []
    for b in [0, 0, 0, 0, 0, 0, 0, 1] + bits:
        sent.append(b)
        ones = ones + 1 if b else 0
        if ones == 6:
            sent.append(0)
            ones = 0
    for b in sent:
        if not b:
            level = "K" if level == "J" else "J"
            wave.append((t + (jitter() if wave else 0.0), level))
        t += BIT / rate
    wave += [(t, "0"), (t + 2 * BIT / rate, "J"), (t + 3 * BIT / rate, "Z")]
    return wave


def usb_packet(trace, tolerance=25.0):
    """Checks one packet. The trace starts with the first K and ends with the J after the packet.
    Returns the bits after the sync pattern and the time at which the packet ended."""
    need(trace[0][1] == "K", "a packet starts with K")
    need([level for _, level in trace[-2:]] == ["0", "J"], "a packet ends with both wires low and then J")
    need(all(level in "JK" for _, level in trace[:-2]), "both wires are low inside the packet")
    width = trace[-1][0] - trace[-2][0]
    need(1250 <= width <= 1500, f"the end of packet lasts {width:.0f} ns, the standard allows 1250 to 1500")
    bits, start = [], trace[0][0]
    for (t0, _), (t1, _) in zip(trace, trace[1:-1]):
        count = round((t1 - t0) / BIT)
        need(count >= 1 and abs(t1 - t0 - count * BIT * 1.0) <= tolerance + 0.015 * count * BIT,
             f"an edge after {t1 - t0:.0f} ns")
        bits += [0] + [1] * (count - 1)                    # a change is a zero, no change is a one
    total = trace[-2][0] - start
    need(abs(total / (len(bits) * BIT) - 1) <= 0.015, "the rate is more than 1.5 % off")
    need(bits[:8] == [0, 0, 0, 0, 0, 0, 0, 1], "wrong sync pattern")
    data, ones = [], 1                                     # the last bit of the sync pattern counts
    stuffed = False
    for b in bits[8:]:
        if stuffed:
            need(b == 0, "seven ones without a stuffed zero")
            stuffed, ones = False, 0
            continue
        data.append(b)
        ones = ones + 1 if b else 0
        stuffed = ones == 6
    need(not stuffed, "the stuffed zero at the end is missing")
    return data, trace[-1][0]


def usb_read(bits):
    """Returns (packet identifier, content) and checks the complement and the check sum."""
    need(len(bits) >= 8, "no packet identifier")
    pid = bytes_of(bits[:8])[0]
    need(pid & 15 == ~pid >> 4 & 15, f"the two halves of identifier {pid:02x} do not match")
    rest = bits[8:]
    if pid in (OUT, IN, SETUP):
        need(len(rest) == 16, f"a token has 24 bits, not {len(bits)}")
        need(usb_remainder(rest[:11], 5, 0b00101) == rest[11:], "wrong CRC5")
        return pid, (sum(b << k for k, b in enumerate(rest[:7])), sum(b << k for k, b in enumerate(rest[7:11])))
    if pid in (DATA0, DATA1):
        need(len(rest) >= 16 and len(rest) % 8 == 0, f"a data packet with {len(rest)} bits")
        need(len(rest) <= 16 + 64, "low speed allows 8 bytes")
        need(usb_remainder(rest[:-16], 16, 0x8005) == rest[-16:], "wrong CRC16")
        return pid, bytes_of(rest[:-16])
    need(not rest, "a handshake has nothing after its identifier")
    return pid, None


# ---- I2C fast mode, NXP UM10204 ----------------------------------------------------------------
# The level is (SCL, SDA). Times of table 10 for 400 kHz, in ns.
LOW, HIGH = 1300, 600
HOLD_START, SETUP_START, SETUP_STOP, FREE, SETUP_DATA = 600, 600, 600, 1300, 100
VALID = 900


def i2c_events(trace, controller=True, target=False):
    """Checks the timing of a whole conversation and returns its events: 'S', 'P' and bits.

    The limits on the clock and on start and stop bind the controller. `target` adds the limit
    on how late data may appear, for a trace in which the target answers."""
    events, rise, fall, last_stop, change, started = [], None, None, None, trace[0][0], None
    scl, sda = trace[0][1]
    need((scl, sda) == (1, 1), "the bus must be free at first")
    for t, (c, d) in trace[1:]:
        if c != scl and d != sda:
            need(c == 0, "SDA changes together with the rising edge of SCL")
        if d != sda and scl and c:                         # SDA moves while the clock is high
            if d == 0:
                need(last_stop is None or t - last_stop >= FREE or events[-1] != "P", "start too soon after stop")
                need(rise is None or t - rise >= SETUP_START or events[-1] == "P", f"start only {t - (rise or 0):.0f} ns after SCL")
                if events and events[-1] in (0, 1):
                    events.pop()                           # that high clock was the repeated start, not a bit
                events.append("S")
                started = t
            else:
                need(not controller or t - rise >= SETUP_STOP, f"stop only {t - rise:.0f} ns after SCL")
                if events and events[-1] in (0, 1):
                    events.pop()
                events.append("P")
                last_stop = t
            change = t
        elif d != sda:
            change = t
        if c and not scl:
            need(not controller or fall is None or t - fall >= LOW, f"SCL is low for only {t - (fall or 0):.0f} ns")
            stretched = fall is not None and t - fall > 1.5 * LOW         # then only the setup time counts
            need(not target or fall is None or stretched or change - fall <= VALID, f"data {change - (fall or 0):.0f} ns after SCL falls")
            need(t - change >= SETUP_DATA, f"data changes only {t - change:.0f} ns before SCL")
            rise = t
            events.append(d)
        if scl and not c:
            if started is not None:
                need(not controller or t - started >= HOLD_START, f"SCL falls only {t - started:.0f} ns after start")
                started = None
            elif rise is not None:
                need(not controller or t - rise >= HIGH, f"SCL is high for only {t - rise:.0f} ns")
            fall = t
        scl, sda = c, d
    return events


def i2c_transfers(events):
    """Groups the events: one list of (byte, acknowledged) for every start. The last must stop."""
    need(events and events[0] == "S" and events[-1] == "P", "a conversation goes from a start to a stop")
    transfers, bits = [], []
    for e in events:
        if e in ("S", "P"):
            need(not bits, f"{len(bits)} bits are not a byte and its answer")
            if e == "S":
                transfers.append([])
        else:
            bits.append(e)
            if len(bits) == 9:
                transfers[-1].append((sum(b << 7 - k for k, b in enumerate(bits[:8])), bits[8] == 0))
                bits = []
    return transfers


# ---- LED strip, WS2812B data sheet ---------------------------------------------------------------
# The level is 0 or 1. High and low time of each bit in ns, all of them +-150.
LED = {0: (400, 850), 1: (800, 450)}
LED_RESET = 280_000


def led_bytes(trace):
    """The bytes of one picture, from its first rise. Colours come green, red, blue, top bit first."""
    need(trace[0][1] == 0 and trace[1][0] - trace[0][0] >= LED_RESET, "the strip has not been reset")
    bits = []
    for k in range(1, len(trace), 2):
        need(k + 1 < len(trace), "the wire stays high")
        high = trace[k + 1][0] - trace[k][0]
        found = [bit for bit, (want, _) in LED.items() if abs(high - want) <= 150]
        need(len(found) == 1, f"high for {high:.0f} ns")
        if k + 2 < len(trace):
            low = trace[k + 2][0] - trace[k + 1][0]
            need(abs(low - LED[found[0]][1]) <= 150, f"low for {low:.0f} ns after a {found[0]}")
        bits += found
    need(len(bits) % 24 == 0, f"{len(bits)} bits are not whole lamps")
    return bytes(sum(b << 7 - k for k, b in enumerate(bits[i : i + 8])) for i in range(0, len(bits), 8))


# ---- 1-Wire, DS18B20 data sheet --------------------------------------------------------------------

def one_wire_sum(data):
    """X^8 + X^5 + X^4 + 1, the low bit of every byte first."""
    r = 0
    for bit in bits_of(data):
        r = (r >> 1) ^ (0x8C if (r ^ bit) & 1 else 0)
    return r


# ---- PS/2 ---------------------------------------------------------------------------------------------

def ps2_bits(byte):
    """Start, eight data bits with the low one first, odd parity, stop."""
    data = bits_of([byte])
    return [0, *data, 1 - sum(data) % 2, 1]


# ---- JTAG, IEEE 1149.1 ------------------------------------------------------------------------------
TAP = {                        # state: next state for TMS 0 and 1, figure 6-1 of the standard
    "reset": ("idle", "reset"), "idle": ("idle", "select dr"),
    "select dr": ("capture dr", "select ir"), "capture dr": ("shift dr", "exit1 dr"),
    "shift dr": ("shift dr", "exit1 dr"), "exit1 dr": ("pause dr", "update dr"),
    "pause dr": ("pause dr", "exit2 dr"), "exit2 dr": ("shift dr", "update dr"),
    "update dr": ("idle", "select dr"),
    "select ir": ("capture ir", "reset"), "capture ir": ("shift ir", "exit1 ir"),
    "shift ir": ("shift ir", "exit1 ir"), "exit1 ir": ("pause ir", "update ir"),
    "pause ir": ("pause ir", "exit2 ir"), "exit2 ir": ("shift ir", "update ir"),
    "update ir": ("idle", "select dr"),
}  # fmt: skip


class JtagDevice:
    """A device with a 4 bit instruction: 0001 reads the identity, 1000 an 8 bit register, the rest bypass.
    It acts on the rising edge of TCK and changes TDO on the falling edge, or lets go of it."""

    def __init__(self, identity, secret):
        need(identity & 1 == 1, "bit 0 of an identity is one")
        self.identity, self.register = identity, secret
        self.state, self.instruction, self.shifted, self.length, self.tdo = "idle", 0b1111, 0, 1, None

    def rise(self, tms, tdi):
        now = self.state
        if now == "capture ir":
            self.shifted, self.length = 0b0001, 4          # the two low bits must be 01
        elif now == "capture dr":
            self.shifted, self.length = {
                0b0001: (self.identity, 32), 0b1000: (self.register, 8),
            }.get(self.instruction, (0, 1))  # fmt: skip
        elif now in ("shift ir", "shift dr"):
            self.shifted = self.shifted >> 1 | tdi << self.length - 1
        self.state = TAP[now][tms]
        if self.state == "reset":
            self.instruction = 0b0001

    def fall(self):
        if self.state == "update ir":
            self.instruction = self.shifted
        elif self.state == "update dr" and self.instruction == 0b1000:
            self.register = self.shifted
        self.tdo = self.shifted & 1 if self.state in ("shift ir", "shift dr") else None


# ---- SWD, Arm Debug Interface v5 --------------------------------------------------------------------------

class SwdTarget:
    """A debug port. rise() gets the level of SWDIO at a rising edge of the clock and returns what the
    target drives after it, None when it lets go."""

    OK, WAIT, FAULT = 1, 2, 4

    def __init__(self, registers):
        self.registers, self.writes, self.busy = dict(registers), [], 0
        self.ones, self.mode, self.history, self.drive = 0, "jtag", 0, None
        self.bits, self.plan, self.linked, self.spoil = [], [], False, False

    def rise(self, level):
        need(level is not None, "nobody drives SWDIO")
        self.history = (self.history << 1 | level) & 0xFFFF
        self.ones = self.ones + 1 if level and self.drive is None else 0
        if self.mode == "jtag":                            # the sequence 0xE79E with the low bit first
            if self.history == int(f"{0xE79E:016b}"[::-1], 2):
                self.mode = "lost"
            return None
        if self.ones >= 50:                                # a line reset
            self.mode, self.linked, self.bits, self.plan = "reset", False, [], []
            return None
        if self.mode == "reset":
            if level == 0:
                self.mode, self.bits = "idle", [0]
            return None
        if self.mode == "lost":
            return None
        if self.plan:                                      # in the middle of a transfer
            step = self.plan.pop(0)
            if step == "hear":
                self.bits.append(level)
                if not self.plan:
                    data, parity = self.bits[:32], self.bits[32]
                    if sum(data) % 2 == parity:
                        self.writes.append((self.key, sum(b << k for k, b in enumerate(data))))
                    else:
                        self.writes.append((self.key, "wrong parity"))
                    self.bits = []
                self.drive = None
            else:
                self.drive = step if step in (0, 1) else None
            return self.drive
        if not self.bits or self.bits[0] == 0:             # idle: the request starts with a one
            self.bits = [level]
            return None
        self.bits.append(level)
        if len(self.bits) < 8:
            return None
        _, port, read, a2, a3, parity, stop, park = self.bits
        self.bits = []
        if (port + read + a2 + a3) % 2 != parity or stop or not park:
            self.mode = "lost"                             # a target stays silent until a line reset
            return None
        self.key = port, a2 << 2 | a3 << 3
        if not self.linked and not (read and self.key == (0, 0)):
            self.mode = "lost"                             # the identity must be read first
            return None
        self.linked = True
        ack = self.OK
        if self.busy and self.key != (0, 0):
            self.busy, ack = self.busy - 1, self.WAIT
        # The target drives from the end of the turnaround: each entry follows one rising edge.
        # It lets go after the last bit, and one clock of turnaround passes before the host drives.
        self.plan = [ack >> k & 1 for k in range(3)]
        if ack != self.OK:
            self.plan += ["let go", "turn"]
        elif read:
            word = self.registers.get(self.key, 0)
            data = [word >> k & 1 for k in range(32)]
            self.plan += [*data, sum(data) % 2 ^ self.spoil, "let go", "turn"]
        else:
            self.plan += ["let go", "turn"] + ["hear"] * 33
        return None


# ---- CAN 2.0, ISO 11898-1 -----------------------------------------------------------------------------------
# 0 is dominant and wins over 1.

def can_sum(bits):
    """15 bits, X^15 + X^14 + X^10 + X^8 + X^7 + X^4 + X^3 + 1, as the division of the standard."""
    r = 0
    for bit in bits:
        top = bit ^ r >> 14
        r = r << 1 & 0x7FFF
        if top:
            r ^= 0x4599
    return [r >> k & 1 for k in range(14, -1, -1)]


def number(value, width):
    return [value >> k & 1 for k in range(width - 1, -1, -1)]


def can_body(identifier, data=b"", long=False, remote=0):
    """The bits from the start of the frame to the last data bit, without stuffing."""
    length = remote or len(data)
    if long:
        head = [0, *number(identifier >> 18, 11), 1, 1, *number(identifier & 0x3FFFF, 18), int(bool(remote)), 0, 0]
    else:
        head = [0, *number(identifier, 11), int(bool(remote)), 0, 0]
    return head + number(length, 4) + [b for byte in data for b in number(byte, 8)]


def can_stuff(bits):
    out, run = [], 0
    for bit in bits:
        run = run + 1 if out and out[-1] == bit else 1
        out.append(bit)
        if run == 5:
            out.append(1 - bit)
            run = 1
    return out


class CanError(Exception):
    pass


class CanNode:
    """One node. tick() takes the level of the bus and gives the level that the node sends.

    16 ticks for each bit: the edge is expected in tick 0, the level is taken at the end of tick 12,
    and an edge moves the bit by at most 2 ticks."""

    SAMPLE, TICKS, JUMP = 12, 16, 2

    def __init__(self, acknowledge=True):
        self.q, self.out, self.before, self.synced = 0, 1, 1, False
        self.sampled, self.idle, self.acknowledge = 1, False, acknowledge
        self.waiting, self.heard, self.sent, self.errors = [], [], [], []
        self.life = self.live()
        self.next = next(self.life)

    def tick(self, bus):
        fell, self.before = self.before == 1 and bus == 0, bus
        if fell and self.sampled == 1 and not self.synced:
            self.synced = True
            if self.idle:
                self.q = 0                                 # hard synchronisation
                if self.waiting:
                    self.out = 0                           # start together with the other node
            elif self.q <= self.SAMPLE:
                if self.out == 1:                          # an own dominant bit does not count
                    self.q -= min(self.q, self.JUMP)
            else:
                self.q += min(self.TICKS - self.q, self.JUMP)
        if self.q >= self.TICKS:
            self.begin()
        if self.q == self.SAMPLE:
            self.sampled, self.synced = bus, False
            self.next = self.life.send(bus)
        self.q += 1
        if self.q == self.TICKS:
            self.begin()
        return self.out

    def begin(self):
        self.q, self.out = 0, self.next

    def live(self):
        yield from self.quiet(11)
        while True:
            self.idle = True
            want = 0 if self.waiting else 1
            bus = yield want
            self.idle = False
            if bus == 0:
                try:
                    yield from self.frame()
                except CanError as error:
                    self.errors.append(str(error))
                    for _ in range(6):                     # the error flag
                        yield 0
                    while (yield 1) == 0:                  # flags of other nodes
                        pass
                    yield from self.quiet(7 + 3)           # the rest of the delimiter, and the space between frames
                else:
                    if (yield 1) == 0 or (yield 1) == 0:
                        self.errors.append("the next frame starts too soon")

    def quiet(self, bits):
        seen = 0
        while seen < bits:
            seen = seen + 1 if (yield 1) else 0

    def frame(self):
        """Everything after the start bit. The same steps send and receive."""
        ours = list(self.waiting[0]) if self.waiting else None
        ours = ours and ours[1:] + can_sum(ours)
        decides = 32 if ours and ours[12] else 12          # the last bit of the arbitration: remote
        level, run, bits = 0, 1, [0]

        def bit():
            nonlocal level, run, ours
            while True:
                stuffed = run == 5
                want = 1 if ours is None else 1 - level if stuffed else ours[len(bits) - 1]
                got = yield want
                if ours is not None and got != want:
                    if want == 1 and len(bits) <= decides and not stuffed:
                        ours = None                        # somebody more important is sending
                    else:
                        raise CanError("bit error")
                if stuffed and got == level:
                    raise CanError("six equal bits")
                run = 1 if got != level else run + 1
                level = got
                if not stuffed:
                    bits.append(got)
                    return got

        def field(n):
            value = 0
            for _ in range(n):
                value = value << 1 | (yield from bit())
            return value

        identifier = yield from field(11)
        remote = yield from field(1)
        long = yield from field(1)
        if long:
            identifier = identifier << 18 | (yield from field(18))
            remote = yield from field(1)
            yield from field(1)
        yield from field(1)
        length = yield from field(4)
        data = b""
        for _ in range(0 if remote else min(length, 8)):
            data += bytes([(yield from field(8))])
        want = can_sum(bits)
        for _ in range(15):
            yield from bit()
        good = bits[-15:] == want
        if run == 5:
            if (yield 1 if ours is None else 1 - level) == level:
                raise CanError("six equal bits")
        if (yield 1) == 0:
            raise CanError("no delimiter after the check sum")
        answer = yield 1 if ours is not None or not good or not self.acknowledge else 0
        if ours is not None and answer == 1:
            raise CanError("no acknowledge")
        if (yield 1) == 0:
            raise CanError("no delimiter after the acknowledge")
        if not good:
            raise CanError("wrong check sum")
        for k in range(7):
            if (yield 1) == 0 and not (k == 6 and ours is None):
                raise CanError("no end of frame")
        if ours is not None:
            self.sent.append(self.waiting.pop(0))
        else:
            self.heard.append((identifier, bool(long), bool(remote), length, data))


def can_transmission(trace, rate, count, tolerance=0.1):
    """`count` bits of one frame from the edges of its sender alone, without the stuffed ones.

    The trace starts with the start bit. Every edge must be within `tolerance` of a bit of its place."""
    cell, start = 1e9 / rate, trace[0][0]
    need(trace[0][1] == 0, "a frame starts with a dominant bit")
    levels = []
    for (_, level), (t, _) in zip(trace, trace[1:]):
        place = (t - start) / cell
        need(abs(place - round(place)) <= tolerance, f"an edge at bit {place:.2f}")
        need(round(place) > len(levels), "a level shorter than a bit")
        levels += [level] * (round(place) - len(levels))
    levels += [1] * 12                                     # the trace ends with the last edge
    bits, run, k = [], 0, 0
    while len(bits) < count or run == 5:
        level = levels[k]
        if run == 5:
            need(level != levels[k - 1], f"six equal bits at bit {k}")
            run = 1
        else:
            run = run + 1 if k and level == levels[k - 1] else 1
            bits.append(level)
        k += 1
    need(levels[k] == 1, "no delimiter after the check sum")
    return bits
