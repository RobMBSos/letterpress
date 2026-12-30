# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The judge of the names is judged. Run: python3 -m unittest discover -s test -p test_named.py"""

import random
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import named as n
import nec_judge
import spdif_judge
import standards as s


def edges(kind, seed, until):
    """The edges of a signal from its beginning, up to a time in ps."""
    log, out = [], []
    rest, stream, truth = {**n.NAMED, **n.RELATIVES}[kind](random.Random(seed), log)
    for edge in stream:
        if edge[0] > until:
            break
        out.append(edge)
    return rest, out, truth, log


def perfect(truth):
    """The answer of an ear that knows all."""
    middle = lambda value: sum(value) / len(value) if isinstance(value, list) else value
    got = {key: middle(value) for key, value in truth.items() if key not in ("name", "told")}
    got |= {"UART": {"bytes": 3}, "10BASE-T": {"frames": 1, "crc_verified": True}, "NEC": {"frames": 1, "repeats": 0}}.get(truth["name"], {})
    if truth["name"] == "WS2812":
        got["bit_rate"] = 1e9 / got["bit_ns"]
    return {"name": truth["name"], "measured": got, "unknown": []}


MOST = Counter({"byte": 10, "frame": 2, "repeat": 1})


class Signals(unittest.TestCase):
    """What the generators send is what the standards describe, by the readers that others wrote."""

    def test_ethernet(self):
        for seed in range(12):
            rest, out, truth, log = edges("10BASE-T", seed, 2 * n.MS)
            upside = truth["polarity"] == "inverted"
            start, end, _ = log[0]
            wave = [(at / 1000, 1 if level ^ upside else -1) for at, level in out if start - 1 <= at < end - 1000]
            if rest ^ upside:                           # the wire rests high, so the start of idle has no end
                wave += [(end / 1000, 0)]
            else:
                wave += [(next(at for at, _ in out if at > end - 100_000) / 1000, 0)]
            if not rest ^ upside and wave[0][0] > 1:    # it rests low, so the first half bit cannot be seen
                wave = [(0.0, -1), *wave]
            self.assertGreaterEqual(len(s.ethernet_frame(wave)), 60)

    def test_led_strip(self):
        for seed in range(20):
            _, out, truth, log = edges("WS2812", seed, 5 * n.MS)
            start, end, _ = log[0]
            wave = [(-s.LED_RESET - 100, 0)] + [(at / 1000, level) for at, level in out if at < end - 10_000]
            self.assertEqual(len(s.led_bytes(wave)), 3 * truth["leds"])

    def test_remote(self):
        kinds = Counter()
        for seed in range(30):
            _, out, truth, log = edges("NEC", seed, 1500 * n.MS)
            for start, end, what in log[:-1]:
                wave = [edge for edge in out if start - 0.2 * n.MS <= edge[0] < end + 0.5 * n.MS]
                longer = truth["unit_us"][1] - truth["unit_us"][0]
                wave = [(at - longer * level * n.US, level) for at, level in wave]
                if what == "repeat":
                    self.assertIsNone(nec_judge.read(wave))
                elif truth["extended"]:
                    with self.assertRaisesRegex(s.Wrong, "address complement"):
                        nec_judge.read(wave)
                else:
                    self.assertEqual(len(nec_judge.read(wave)), 2)
                kinds[what, truth["extended"]] += 1
        self.assertEqual(len(kinds), 4)

    def test_uart(self):
        """Read as a UART does: from the falling edge, each bit in its middle."""
        for spoil, kind in ((False, "UART"), (True, "UART with wrong parity")):
            wrong = total = 0
            for seed in range(20):
                rng = random.Random(seed)
                log = []
                while True:
                    log.clear()
                    rest, stream, truth = n.uart(rng, log, spoil=0.1 if spoil else 0.0)
                    if truth["parity"] != "none" or not spoil:
                        break
                out = [next(stream) for _ in range(400)]
                unit = 1e12 / truth["baud"]
                line = n.u.Line(iter(out), rest)
                for start, _, _ in [item for item in log if item[2] == "byte"][1:-1]:
                    bits = [line.at(start + (k + 0.5) * unit) for k in range(1 + truth["data_bits"] + (truth["parity"] != "none") + truth["stop_bits"])]
                    self.assertEqual((bits[0], bits[-truth["stop_bits"] :]), (0, [1] * truth["stop_bits"]))
                    if truth["parity"] != "none":
                        total += 1
                        wrong += sum(bits[1 : 2 + truth["data_bits"]]) % 2 != (truth["parity"] == "odd")
            self.assertEqual(bool(wrong), spoil)
            self.assertLess(wrong, 0.2 * total)

    def test_spdif(self):
        _, out, _, _ = edges("S/PDIF", 5, 8 * n.MS)
        block = spdif_judge.UI * 128 * 192
        end = next(k for k, (at, _) in enumerate(out) if at > 0.998 * block and at - out[k - 1][0] > 2.7 * spdif_judge.UI)
        self.assertEqual(len(spdif_judge.read(out[:end])), 192)

    def test_kinds(self):
        self.assertEqual((len(n.CHIP), len(n.NAMED)), (12, 4))
        for kind in {**n.NAMED, **n.RELATIVES}:
            line, truth, _, _ = n.signal(kind, random.Random(2))
            self.assertEqual(truth["name"], kind if kind in n.NAMED else None)
            if kind != "still":
                self.assertGreater(len({line.at(k * 10 * n.US) for k in range(60_000)}), 1, kind)


class Judge(unittest.TestCase):
    def test_the_truth_is_right(self):
        for kind in n.NAMED:
            for seed in range(20):
                truth = edges(kind, seed, 0)[2]
                self.assertEqual(n.faults(perfect(truth), truth, MOST), ([], []), kind)

    def test_one_wrong_number(self):
        lies = {
            "UART": {"baud": 1.011, "bit_ns": 0.989, "data_bits": 9, "parity": "mark", "stop_bits": 3, "bytes": 11},
            "10BASE-T": {"bit_rate": 1.011, "half_bit_ns": 1.011, "polarity": "other", "frames": 3},
            "WS2812": {"bit_rate": 1.3, "bit_ns": 0.8, "t0h_ns": 1.2, "t0l_ns": 1.1, "t1h_ns": 0.9, "t1l_ns": 1.2, "reset_us": 1.05, "bits_per_frame": 25, "leds": 25},
            "NEC": {"unit_us": 1.3, "leader_mark_ms": 1.05, "leader_space_ms": 0.95, "zero_space_us": 1.2, "one_space_us": 0.9, "extended": None, "frames": 3, "repeats": 2},
        }
        for kind, changes in lies.items():
            truth = edges(kind, 7, 0)[2]
            for key, lie in changes.items():
                answer = perfect(truth)
                true = answer["measured"][key]
                answer["measured"][key] = not true if lie is None else true * lie if isinstance(lie, float) else lie
                wrong, left = n.faults(answer, truth, MOST)
                self.assertEqual((len(wrong), left), (1, []), f"{kind} {key}: {wrong}")
                answer["measured"][key] = None
                self.assertEqual(n.faults(answer, truth, MOST), ([], [key]))
                del answer["measured"][key]
                self.assertEqual(n.faults(answer, truth, MOST)[0], [f"{key} is missing"])

    def test_names(self):
        ear = type("Ear", (), {"count": 1, "seconds": 0, "why": ""})()
        for kind in n.NAMED:
            truth = edges(kind, 1, 0)[2]
            for other in {**n.NAMED, "S/PDIF": 0}:
                verdict = n.judge(kind, truth, {**perfect(truth), "name": other}, None, MOST, ear)["verdict"]
                self.assertEqual(verdict, n.RIGHT if other == kind else n.WRONG)
            self.assertEqual(n.judge(kind, truth, None, None, MOST, ear)["verdict"], n.MISS)
            self.assertEqual(n.judge("DShot", {"name": None, "told": ""}, perfect(truth), None, MOST, ear)["verdict"], n.WRONG)
        self.assertEqual(n.judge("DShot", {"name": None, "told": ""}, "UART", None, MOST, ear)["verdict"], n.WRONG)
        self.assertEqual(n.judge("DShot", {"name": None, "told": ""}, None, "it crashed", MOST, ear)["verdict"], n.WRONG)

    def test_what_was_heard(self):
        log = [(0, 10, "frame"), (20, 30, "frame"), (40, 50, "repeat")]
        self.assertEqual(n.heard(log, [(5, 22)]), Counter(frame=2))
        self.assertEqual(n.heard(log, [(10, 20), (45, 60)]), Counter(repeat=1))
        self.assertEqual(n.heard([(0, 10, n.PROOF), (20, 30, n.PROOF)], [(5, 30)]), Counter({n.PROOF: 1}))

    def test_proof(self):
        """Without a wrong byte in its recordings the ear cannot know that the parity is wrong. With one it can."""
        ear = type("Ear", (), {"count": 1, "seconds": 0, "why": ""})()
        truth = {"name": None, "told": "", "proof": n.PROOF}
        for name, most, verdict in (("UART", Counter(), n.MISS), ("UART", Counter({n.PROOF: 1}), n.WRONG), ("NEC", Counter(), n.WRONG)):
            self.assertEqual(n.judge("UART with wrong parity", truth, {"name": name}, None, most, ear)["verdict"], verdict)

    def test_samsung_is_also_a_uart(self):
        """What named.samsung says of itself. The unit is half of the short time between two falling edges."""
        for seed in range(20):
            _, out, _, _ = edges("Samsung remote", seed, 700 * n.MS)
            falls = [at for at, level in out if not level]
            short = [b - a for a, b in zip(falls, falls[1:]) if b - a < 1.4 * n.MS]
            unit, line, at, count = sum(short) / len(short) / 2, n.u.Line(iter(out), 1), 0, 0
            while at + 10 * unit < out[-1][0]:
                values = [line.at(at + (k + 0.5) * unit) for k in range(10)]
                self.assertEqual((values[0], values[9]), (0, 1))
                self.assertTrue(values[1:9] == [0] * 7 + [1] or values[1:9:2] == [1] * 4, values)
                at, count = next(fall for fall in [*falls, 1e18] if fall > at + 9.5 * unit), count + 1
            self.assertGreater(count, 15)


if __name__ == "__main__":
    unittest.main()
