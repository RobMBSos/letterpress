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


if __name__ == "__main__":
    unittest.main()
