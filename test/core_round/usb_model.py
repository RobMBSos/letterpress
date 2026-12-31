# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""USB 2.0 low-speed packets, an HID mouse and a host. Time in ns."""

from collections import namedtuple
from struct import pack, unpack


class Wrong(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Wrong(message)


# §§8.3–4. A wire packet here includes PID and CRC but excludes SYNC and EOP.
OUT, IN, SETUP = 0xe1, 0x69, 0x2d
DATA = (0xc3, 0x4b)
ACK, NAK, STALL = b'\xd2', b'\x5a', b'\x1e'
J, K, SE0 = 1, 2, 0       # D+ in bit 1, D- in bit 0
BIT = 2000 / 3


def bits(raw):
    for byte in raw:
        for i in range(8):
            yield byte >> i & 1


def crc(stream, width, polynomial):
    mask = (1 << width) - 1
    reg = mask
    for bit in stream:
        reg = (reg >> 1) ^ (polynomial if (reg ^ bit) & 1 else 0)
    return reg ^ mask


def token(pid, address, ep=0):
    require(pid in (SETUP, IN, OUT) and 0 <= address < 128 and 0 <= ep < 16, "token")
    field = ep << 7 | address
    check = crc((field >> i & 1 for i in range(11)), 5, 0x14)
    return pack("<BH", pid, field | check << 11)


def data(toggle, payload=b""):
    require(len(payload) <= 8, "low-speed length")
    return bytes([DATA[toggle]]) + payload + pack("<H", crc(bits(payload), 16, 0xa001))


def parse(raw):
    """Check CRC by the residual after all received bits, including the CRC."""
    require(raw and (raw[0] >> 4 ^ raw[0] & 15) == 15, "PID complement")
    pid = raw[0]
    if pid in (IN, OUT, SETUP):
        require(len(raw) == 3, "token length")
        require(crc(bits(raw[1:]), 5, 0x14) == 0x19, "CRC5")
        return pid, (raw[1] & 127, (raw[2] & 7) * 2 + (raw[1] >> 7))
    if pid in DATA:
        require(3 <= len(raw) <= 11, "data length")
        require(crc(bits(raw[1:]), 16, 0xa001) == 0x4ffe, "CRC16")
        return pid, raw[1:-2]
    require(raw in (ACK, STALL, NAK), "unknown or malformed handshake")
    return pid, b""


def wave(raw, start=0, bit=BIT, se0=None, stuff=True):
    """§§7.1.8–13. Transitions (ns, state), None releases both pins. b'' is keep-alive."""
    t = start
    edges = []
    level = J
    run = 0
    if raw:
        for value in bits(b'\x80' + raw):
            if not value:
                level ^= 3
                edges.append((t, level))
                run = 0
            else:
                run += 1
            t += bit
            if run == 6 and stuff:
                level ^= 3
                edges.append((t, level))
                t += bit
                run = 0
    end = t + (2 * bit if se0 is None else se0)
    return edges + [(t, SE0), (end, J), (end + bit, None)]


def decode(edges, host=False):
    """Check the transmitter at its pins, without hub jitter or EOP dribble."""
    require(len(edges) >= 3 and [v for _, v in edges[-3:]] == [SE0, J, None], "EOP")
    stop, j, release = [t for t, _ in edges[-3:]]
    require(1250 - 1e-5 <= j - stop <= 1500 + 1e-5, "SE0 width")
    jitter = 25 if host else 95
    require(abs(release - j - BIT) <= jitter, "EOP J width")
    if len(edges) == 3:
        return b""
    previous = J
    encoded = []
    for (t, value), (end, _) in zip(edges[:-3], edges[1:]):
        require(value == previous ^ 3, "illegal differential state")
        length = round((end - t) / BIT)
        require(length >= 1 and abs(end - t - length * BIT) <= jitter, "transition time")
        require(length <= 7, "bit stuff error")
        encoded.extend([0] + [1] * (length - 1))
        previous = value
    rate = len(encoded) * BIT / (stop - edges[0][0])
    require(abs(rate - 1) <= (0.0005 if host else 0.015) + 1e-9, "data rate")
    plain = []
    ones = 0
    for value in encoded:
        if ones == 6:
            require(not value, "bit stuff error")
            ones = 0
            continue
        ones = ones + 1 if value else 0
        plain.append(value)
    require(ones != 6, "missing final stuff bit")
    require(len(plain) % 8 == 0, "partial byte")
    raw = bytes(sum(b << i for i, b in enumerate(plain[j:j+8])) for j in range(0, len(plain), 8))
    require(raw[:1] == b'\x80', "SYNC")
    parse(raw[1:])
    return raw[1:]


def gap(previous, following, response="device", bit=BIT):
    """§7.1.18.1. Supply the responder bit time, and None for unrelated packets."""
    require(following[0][0] >= previous[-1][0], "contention")
    delay = (following[0][0] - previous[-2][0]) / bit
    require(delay >= 2 - 1e-9, "short gap")
    if response == "captive":
        require(delay < 7.5 - 1e-9, "late captive reply")
    elif response:
        require(delay <= (7.5 if response == "host" else 6.5) + 1e-9, "late reply")
    return delay


def timeout(bits_waited, host):
    require(bits_waited >= 18 if host else 16 <= bits_waited < 18, "response timeout")


def reset(low_ns, recovery_ns, root=False):
    require(low_ns >= (50 if root else 10) * 1000000, "short reset")
    require(recovery_ns >= 10000000, "short recovery")


def frames(starts, packets):
    """Each frame has traffic or a bare EOP. Pass a final boundary as sentinel."""
    require(len(starts) >= 2, "no frames")
    for start, end in zip(starts, starts[1:]):
        require(abs(end - start - 1000000) <= 500, "frame length")
        require(any(start <= t < end for t in packets), "missing keep-alive")


# HID 1.11 §§6–7. Non-boot mouse with three buttons and signed relative X and Y.
REPORT = bytes.fromhex(
    "05 01 09 02 a1 01 09 01 a1 00 05 09 19 01 29 03 15 00 25 01 "
    "95 03 75 01 81 02 95 01 75 05 81 03 05 01 09 30 09 31 15 81 "
    "25 7f 75 08 95 02 81 06 c0 c0")
DEVICE = bytes.fromhex("12 01 00 02 00 00 00 08 34 12 78 56 00 01 00 00 00 01")
HID = bytes.fromhex("09 21 11 01 00 01 22") + pack("<H", len(REPORT))
CONFIG = (bytes.fromhex("09 02 22 00 01 01 00 80 19 09 04 00 00 01 03 00 00 00")
          + HID + bytes.fromhex("07 05 81 03 03 00 0a"))


class Mouse:
    """One endpoint pair for control, interrupt IN on 1. Call receive per packet."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.address = self.config = self.toggle = 0
        self.pending = self.transaction = self.action = None
        self.stage = "idle"
        self.chunks = []
        self.reports = []
        self.current = bytes(3)
        self.busy = False

    def _setup(self, payload):
        bm, request, value, index, length = unpack("<BBHHH", payload)
        self.stage = "stall"
        self.action = None
        self.chunks = []
        self.control_toggle = 1
        answer = None
        if bm == 0x80 and request == 6 and index == 0:
            answer = {0x100: DEVICE, 0x200: CONFIG}.get(value)
        elif bm == 0x81 and request == 6 and index == 0:
            answer = {0x2100: HID, 0x2200: REPORT}.get(value)
        elif bm == 0x80 and request == 8 and value == index == 0:
            answer = bytes([self.config])
        elif (bm, request, value, index) == (0xa1, 1, 0x100, 0) and self.config:
            answer = self.current
        elif bm == 0 and index == length == 0:
            if request == 5 and value < 128 and not self.config:
                self.action = ("address", value)
            if request == 9 and value in (0, 1) and self.address:
                self.action = ("config", value)
            if self.action:
                self.stage = "status in"
        if answer is not None and length:
            self.chunks = [answer[i:i+8] for i in range(0, min(len(answer), length), 8)]
            if len(answer) < length and len(answer) % 8 == 0:
                self.chunks.append(b"")
            self.chunks[-1] = self.chunks[-1][:length - 8 * (len(self.chunks) - 1)]
            self.stage = "read"

    def _in(self, ep):
        if ep == 1 and self.config:
            if not self.reports:
                return NAK
            self.pending = "report"
            return data(self.toggle, self.reports[0])
        if ep:
            return None
        if self.stage == "stall":
            return STALL
        if self.busy:
            return NAK
        if self.stage == "read":
            self.pending = "read"
            return data(self.control_toggle, self.chunks[0])
        if self.stage == "status in":
            self.pending = "status"
            return data(1)
        return STALL

    def _acked(self, pending):
        if pending == "report":
            self.current = self.reports.pop(0)
            self.toggle ^= 1
        if pending == "read":
            self.chunks.pop(0)
            self.control_toggle ^= 1
            if not self.chunks:
                self.stage = "status out"
        if pending == "status":
            field, value = self.action
            setattr(self, field, value)
            if field == "config":
                self.toggle = 0
            self.stage = "idle"
            self.action = None

    def receive(self, raw):
        transaction, pending = self.transaction, self.pending
        self.transaction = self.pending = None
        if not raw:
            return None
        try:
            pid, body = parse(raw)
        except Wrong:
            return None
        if pid in (IN, OUT, SETUP):
            address, ep = body
            if address != self.address:
                return None
            if pid == IN:
                return self._in(ep)
            if ep == 0:
                self.transaction = pid
        elif raw == ACK and pending:
            self._acked(pending)
        elif transaction == SETUP and pid == DATA[0] and len(body) == 8:
            self._setup(body)
            return ACK
        elif transaction == OUT and pid == DATA[1] and not body:
            if self.stage == "stall":
                return STALL
            # A status OUT also confirms the last IN if its ACK was lost.
            if self.stage in ("status out", "done") or (self.stage == "read" and len(self.chunks) == 1):
                self.stage = "done"
                return ACK
        return None


# Host actions. The adapter supplies reset and idle frame timing, transmits each
# packet and sends the reply (None on timeout or bad signalling) to the generator.
Send = namedtuple("Send", "raw reply")


class Host:
    def __init__(self):
        self.address = 0
        self.ep = None
        self.toggle = 0
        self.retries = 0

    def _out(self, kind, packet):
        for _ in range(8):
            yield Send(token(kind, self.address), False)
            answer = yield Send(packet, True)
            if answer == ACK:
                return
            require(answer != STALL, "STALL")
            self.retries += 1
        raise Wrong("OUT timeout")

    def _in(self, ep, toggle):
        for _ in range(8):
            answer = yield Send(token(IN, self.address, ep), True)
            if answer == NAK and ep:
                return None
            require(answer != STALL, "STALL")
            try:
                pid, payload = parse(answer)
            except Wrong:
                pid = None
            if pid in DATA:
                yield Send(ACK, False)
                if pid == DATA[toggle]:
                    return payload
                if ep:
                    return None  # ACK was lost. Poll again at the next interval.
            self.retries += 1
        raise Wrong("IN timeout")

    def control(self, bm, request, value=0, index=0, length=0):
        setup = pack("<BBHHH", bm, request, value, index, length)
        yield from self._out(SETUP, data(0, setup))
        output = bytearray()
        if length:
            require(bm & 128, "only control reads or no-data requests")
            toggle = 1
            while len(output) < length:
                chunk = yield from self._in(0, toggle)
                output.extend(chunk)
                require(len(output) <= length, "excess control data")
                if len(chunk) < 8:
                    break
                toggle ^= 1
            yield from self._out(OUT, data(1))
        else:
            require((yield from self._in(0, 1)) == b"", "status length")
        return bytes(output)

    def enumerate(self, address):
        """Use on a reset bus. Yield milliseconds of recovery as integers."""
        self.address = self.toggle = 0
        prefix = yield from self.control(0x80, 6, 0x100, length=8)
        require(len(prefix) == 8 and prefix[:2] == b'\x12\x01' and prefix[7] == 8, "EP0")
        yield from self.control(0, 5, address)
        yield 2
        self.address = address
        device = yield from self.control(0x80, 6, 0x100, length=18)
        require(len(device) == 18 and device[:8] == prefix and device[17], "device descriptor")
        head = yield from self.control(0x80, 6, 0x200, length=9)
        require(len(head) == 9 and head[:2] == b'\x09\x02' and head[5], "configuration")
        size = int.from_bytes(head[2:4], "little")
        config = yield from self.control(0x80, 6, 0x200, length=size)
        require(len(config) == size and config[:9] == head, "configuration length")
        cursor = 9
        interface = report_len = self.ep = None
        while cursor < size:
            n = config[cursor]
            require(n >= 2 and cursor + n <= size, "descriptor length")
            desc = config[cursor:cursor+n]
            cursor += n
            if desc[1] == 4:
                require(n == 9 and desc[5] == 3, "HID interface")
                interface = desc[2]
            if desc[1] == 0x21:
                require(n >= 9 and desc[6] == 0x22, "HID descriptor")
                report_len = int.from_bytes(desc[7:9], "little")
            if desc[1] == 5 and n == 7 and desc[2] & 128:
                require(desc[3] == 3 and 1 <= int.from_bytes(desc[4:6], "little") <= 8
                        and desc[6] >= 10, "interrupt endpoint")
                self.ep, self.size, self.interval = desc[2] & 15, desc[4], desc[6]
        require(interface is not None and report_len and self.ep, "missing HID descriptors")
        yield from self.control(0, 9, head[5])
        report = yield from self.control(0x81, 6, 0x2200, interface, report_len)
        require(len(report) == report_len and report[-1] == 0xc0, "report descriptor")
        current = yield from self.control(0xa1, 1, 0x100, interface, self.size)
        require(current, "GET_REPORT")
        return device, config, report, current

    def poll(self):
        yield self.interval
        payload = yield from self._in(self.ep, self.toggle)
        if payload is not None:
            require(len(payload) <= self.size, "report length")
            self.toggle ^= 1
        return payload
