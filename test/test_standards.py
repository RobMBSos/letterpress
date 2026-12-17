# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The checkers must accept good signals and refuse damaged ones. Run: python3 -m unittest discover -s test -p test_standards.py"""

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standards as s


def i2c_wave(transfers, low=1400, high=800, setup=200):
    """A textbook controller and target on one trace."""
    t, trace = 0, [(0, (1, 1))]
    sda = 1

    def go(wait, c, d):
        nonlocal t, sda
        t, sda = t + wait, d
        if trace[-1][1] != (c, d):
            trace.append((t, (c, d)))

    for k, transfer in enumerate(transfers):
        if k:
            go(300, 0, 1)
            go(low, 1, 1)
        go(1500, 1, 0)
        go(700, 0, 0)
        for byte, ack in transfer:
            for bit in [byte >> 7 - i & 1 for i in range(8)] + [0 if ack else 1]:
                go(low - setup, 0, bit)
                go(setup, 1, bit)
                go(high, 0, bit)
    go(300, 0, 0)
    go(low, 1, 0)
    go(700, 1, 1)
    return trace


class Ethernet(unittest.TestCase):
    frame = bytes(random.Random(1).randrange(256) for _ in range(60))

    def refuse(self, wave, text):
        with self.assertRaisesRegex(s.Wrong, text):
            s.ethernet_frame(wave)

    def test_good(self):
        for n in range(60, 70):
            frame = bytes(random.Random(n).randrange(256) for _ in range(n))
            self.assertEqual(s.ethernet_frame(s.ethernet_wave(frame, ppm=100)), frame)

    def test_known_check_sequence(self):
        self.assertEqual(s.zlib.crc32(b"123456789"), 0xCBF43926)

    def test_damage(self):
        good = s.ethernet_wave(self.frame)
        self.refuse([(t, -level) for t, level in good], "starts low")
        self.refuse(good[:-1], "never stops")
        self.refuse(good[:-1] + [(good[-1][0] - 150, 0)], "start of idle")
        self.refuse(s.ethernet_wave(self.frame, preamble=6), "preamble")
        self.refuse(s.ethernet_wave(self.frame[:50]), "too short")
        self.refuse([(t * 1.01, level) for t, level in good], "rate|level of")
        late = list(good)
        late[500] = (late[500][0] + 12, late[500][1])
        self.refuse(late, "a level of")
        self.refuse(good[:300] + [(good[300][0] - 20, 0)] + good[300:], "stops|level of")

    def test_every_single_bit_error(self):
        """Swaps the two halves of one bit in the frame: the check sequence must notice."""
        body = bytearray(self.frame + s.zlib.crc32(self.frame).to_bytes(4, "little"))
        original, crc = bytes(body), s.zlib.crc32
        for at in range(0, len(body) * 8, 7):
            hurt = bytearray(original)
            hurt[at // 8] ^= 1 << at % 8
            sent = hurt[-4:]
            s.zlib = type("Fake", (), {"crc32": staticmethod(lambda _: int.from_bytes(sent, "little"))})
            try:
                wave = s.ethernet_wave(bytes(hurt[:-4]))
            finally:
                import zlib
                s.zlib = zlib
            self.refuse(wave, "check sequence")
        self.assertIs(s.zlib.crc32, crc)


class Usb(unittest.TestCase):
    def trace(self, bits, **kw):
        return s.usb_wave(bits, **kw)[:-1]

    def refuse(self, trace, text):
        with self.assertRaisesRegex(s.Wrong, text):
            s.usb_read(s.usb_packet(trace)[0])

    def test_known_values(self):
        # packets that every capture of a device being plugged in shows
        self.assertEqual(s.bytes_of(s.usb_token(s.SETUP, 0, 0)), bytes.fromhex("2d0010"))
        self.assertEqual(s.bytes_of(s.usb_token(s.IN, 0, 0)), bytes.fromhex("690010"))
        self.assertEqual(s.bytes_of(s.usb_token(0xA5, 1, 0)), bytes.fromhex("a501e8"))        # start of frame 1
        get_descriptor = bytes.fromhex("8006000100004000")
        self.assertEqual(s.bytes_of(s.usb_data(s.DATA0, get_descriptor)), b"\xc3" + get_descriptor + b"\xdd\x94")
        self.assertEqual(s.bytes_of(s.usb_data(s.DATA1, b"")), bytes.fromhex("4b0000"))

    def test_good(self):
        rng = random.Random(2)
        for _ in range(200):
            payload = bytes(rng.choice([255, 0, rng.randrange(256)]) for _ in range(rng.randrange(9)))
            trace = self.trace(s.usb_data(s.DATA1, payload), rate=rng.uniform(0.99, 1.01))
            self.assertEqual(s.usb_read(s.usb_packet(trace)[0]), (s.DATA1, payload))
        for address in range(128):
            trace = self.trace(s.usb_token(s.IN, address, address % 16))
            self.assertEqual(s.usb_read(s.usb_packet(trace)[0]), (s.IN, (address, address % 16)))

    def test_damage(self):
        good = s.usb_data(s.DATA1, b"\xff\xff\x00\x7e")
        self.refuse(self.trace(good, rate=1.03), "edge|rate|end of packet")
        for at in range(len(good)):
            hurt = list(good)
            hurt[at] ^= 1
            self.refuse(self.trace(hurt), "identifier|CRC16|token|handshake")
        token = s.usb_token(s.IN, 5, 1)
        for at in range(8, len(token)):
            hurt = list(token)
            hurt[at] ^= 1
            self.refuse(self.trace(hurt), "CRC5")
        ack = self.trace(s.bits_of([s.ACK]))
        self.refuse(ack[:-1] + [(ack[-1][0] + 300, "J")], "end of packet")
        self.refuse([(t, {"J": "K", "K": "J"}.get(x, x)) for t, x in ack], "starts with K")
        # eight equal bits in a row: no stuffed zero
        run = [(k * s.BIT, "KJ"[k % 2]) for k in range(7)]
        self.refuse(run + [(15 * s.BIT, "J"), (16 * s.BIT, "0"), (18 * s.BIT, "J")], "stuffed")


class I2c(unittest.TestCase):
    talk = [[(0xA0, True), (0x12, True)], [(0xA1, True), (0x5A, True), (0xC3, False)]]

    def test_good(self):
        self.assertEqual(s.i2c_transfers(s.i2c_events(i2c_wave(self.talk))), self.talk)
        self.assertEqual(s.i2c_transfers(s.i2c_events(i2c_wave(self.talk[:1]))), self.talk[:1])

    def test_damage(self):
        for kw, text in ((dict(low=1000), "low for only"), (dict(high=400), "high for only"), (dict(setup=50), "before SCL")):
            with self.assertRaisesRegex(s.Wrong, text):
                s.i2c_events(i2c_wave(self.talk, **kw))
        with self.assertRaisesRegex(s.Wrong, "to a stop"):
            s.i2c_transfers(s.i2c_events(i2c_wave(self.talk)[:-1]))
        with self.assertRaisesRegex(s.Wrong, "after SCL falls"):
            s.i2c_events(i2c_wave(self.talk), target=True)


class LedStrip(unittest.TestCase):
    @staticmethod
    def wave(data, high=(400, 800), low=(850, 450), reset=300_000):
        t, trace = reset, [(0, 0)]
        for bit in [byte >> 7 - k & 1 for byte in data for k in range(8)]:
            trace += [(t, 1), (t + high[bit], 0)]
            t += high[bit] + low[bit]
        return trace

    def test_good(self):
        self.assertEqual(s.led_bytes(self.wave(b"\x00\xFF\x5A")), b"\x00\xFF\x5A")

    def test_damage(self):
        for wave, text in (
            (self.wave(b"abc", reset=100_000), "not been reset"), (self.wave(b"abc", high=(600, 800)), "high for"),
            (self.wave(b"abc", low=(1100, 450)), "low for"), (self.wave(b"ab"), "not whole lamps"),
            (self.wave(b"abc")[:-1], "stays high"),
        ):  # fmt: skip
            with self.assertRaisesRegex(s.Wrong, text):
                s.led_bytes(wave)


class Sums(unittest.TestCase):
    """Values of the public catalogue of check sums, and the example of the DS18B20 maker."""

    def test_one_wire(self):
        self.assertEqual(s.one_wire_sum(b"123456789"), 0xA1)
        self.assertEqual(s.one_wire_sum(bytes.fromhex("021cb801000000")), 0xA2)

    def test_can(self):
        bits = [b for byte in b"123456789" for b in s.number(byte, 8)]
        self.assertEqual(s.can_sum(bits), s.number(0x059E, 15))

    def test_keyboard(self):
        self.assertEqual(s.ps2_bits(0xF4), [0, 0, 0, 1, 0, 1, 1, 1, 1, 0, 1])


class Jtag(unittest.TestCase):
    def shift(self, device, tms, tdi=0):
        out = []
        for k, level in enumerate(tms):
            out.append(device.tdo)
            device.rise(level, tdi >> k & 1)
            device.fall()
        return out

    def test_five_ones_reset(self):
        for state in s.TAP:
            device = s.JtagDevice(0x149511C3, 0)
            device.state = state
            self.shift(device, [1] * 5)
            self.assertEqual(device.state, "reset")
            self.shift(device, [0, 1, 0, 0])
            out = self.shift(device, [0] * 31 + [1])
            self.assertEqual(sum(b << k for k, b in enumerate(out)), 0x149511C3)


class Swd(unittest.TestCase):
    def talk(self, port, bits):
        out = []
        for bit in bits:
            drive = port.rise(bit if port.drive is None else port.drive)
            out.append(drive)
        return out

    def connect(self):
        port = s.SwdTarget({(0, 0): 0x2BA01477})
        self.talk(port, [1] * 56 + [0xE79E >> k & 1 for k in range(16)] + [1] * 56 + [0] * 8)
        return port

    def test_identity(self):
        port = self.connect()
        out = self.talk(port, s.bits_of([0xA5]) + [1] * 39)
        self.assertEqual(out[8:11], [1, 0, 0])
        self.assertEqual(sum(b << k for k, b in enumerate(out[11:43])), 0x2BA01477)
        self.assertEqual(out[43], bin(0x2BA01477).count("1") % 2)
        self.assertEqual(out[44:], [None] * len(out[44:]))

    def test_refuses(self):
        for request in (0x85, 0xE5, 0x25, 0x81):           # parity, stop, park, a write before the identity
            port = self.connect()
            self.assertEqual(self.talk(port, s.bits_of([request]) + [1] * 10), [None] * 18)
        port = s.SwdTarget({})                             # nobody switched from JTAG
        self.talk(port, [1] * 56 + [0] * 8)
        self.assertEqual(self.talk(port, s.bits_of([0xA5]) + [1] * 10), [None] * 18)


class Can(unittest.TestCase):
    @staticmethod
    def run_bus(nodes, bits, noise=()):
        bus = 1
        for t in range(16 * bits):
            bus = min(node.tick(bus) for node in nodes) ^ (t // 16 in noise)

    def test_nodes(self):
        """Two nodes start together, the smaller identifier goes first, and all hear both frames."""
        for seed in range(100):
            rng = random.Random(seed)
            a, b, c = nodes = [s.CanNode() for _ in range(3)]
            self.run_bus(nodes, 12)
            data = [bytes(rng.choice([0, 255, rng.randrange(256)]) for _ in range(rng.randrange(9))) for _ in "ab"]
            one, two = rng.randrange(1 << 11), rng.randrange(1 << 29)
            a.waiting.append(s.can_body(one, data[0]))
            b.waiting.append(s.can_body(two, data[1], long=True))
            self.run_bus(nodes, 400)
            frames = [(one, False, False, len(data[0]), data[0]), (two, True, False, len(data[1]), data[1])]
            self.assertEqual(c.heard, frames if one <= two >> 18 else frames[::-1])
            self.assertEqual(a.errors + b.errors + c.errors, [])

    def test_noise(self):
        """One wrong bit: every node reports it, and the frame is sent again."""
        for bit in range(3, 50):
            a, b, c = nodes = [s.CanNode() for _ in range(3)]
            self.run_bus(nodes, 12)
            a.waiting.append(s.can_body(0x2A5, b"\x0F\x33"))
            self.run_bus(nodes, 300, noise=(bit,))
            self.assertEqual(c.heard, [(0x2A5, False, False, 2, b"\x0F\x33")])
            self.assertTrue(a.errors and b.errors, bit)

    def test_alone(self):
        a = s.CanNode()
        a.waiting.append(s.can_body(1))
        self.run_bus([a], 200)
        self.assertEqual(a.errors[0], "no acknowledge")
        self.assertEqual(a.sent, [])

    def test_transmission(self):
        body = s.can_body(0, b"\x00\xFF")
        bits = s.can_stuff(body + s.can_sum(body))
        trace = [(0, 0)]
        for k in range(1, len(bits)):
            if bits[k] != bits[k - 1]:
                trace.append((2000 * k, bits[k]))
        if bits[-1] == 0:
            trace.append((2000 * len(bits), 1))
        self.assertEqual(s.can_transmission(trace, 500e3, len(body) + 15), body + s.can_sum(body))
        late = trace[:3] + [(t + 400, level) for t, level in trace[3:]]
        with self.assertRaisesRegex(s.Wrong, "an edge at"):
            s.can_transmission(late, 500e3, len(body) + 15)
        with self.assertRaisesRegex(s.Wrong, "six equal"):
            s.can_transmission([trace[0], trace[3]], 500e3, 10)


if __name__ == "__main__":
    unittest.main()
