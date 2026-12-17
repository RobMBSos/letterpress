# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Ethernet, USB and I2C as their standards describe them.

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
