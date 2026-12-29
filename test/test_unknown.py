# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The judge for unknown wires is judged, without the chip. Run: python3 -m unittest discover -s test -p test_unknown.py"""

import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import drawn
import unknown as u


def judged(protocol, change=lambda q: q, seed="judge"):
    """The verdict on an ear that is told the drawing and changes it."""
    ear = u.StandIn(protocol, change, asks=())
    return u.verdict(ear, ear.answer(), None, protocol, random.Random(seed))


EARS = {
    "crash": ("raise ValueError('boom')", "return None", "crashed: ValueError: boom"),
    "greedy": ("return 2", "return None", "more than 40"),
    "one clock": ("return 1", "return None", "asked for 1 clocks"),
    "text": ("return 'two'", "return None", "asked for two clocks"),
    "slow": ("import time; time.sleep(60)", "return None", "more than 1 seconds"),
    "no answer": ("return None if self.n == 3 else 2", "return None", ""),
    "nonsense": ("return None", "return {'cells': 2}", ""),
}


class Judge(unittest.TestCase):
    def codes(self, seed, count):
        source = random.Random(seed)
        return [drawn.draw(source) for _ in range(count)]

    def test_the_truth_is_right(self):
        for protocol in self.codes("truth", 60):
            line = judged(protocol)
            self.assertEqual(line["verdict"], u.GUESS if line["undecided"] else u.RIGHT, f"{line['wrong']} {drawn.describe(protocol)}")

    def test_every_lie_is_wrong(self):
        for protocol in self.codes("lies", 60):
            for name, lie in u.LIES.items():
                self.assertEqual(judged(protocol, lie)["verdict"], u.WRONG, f"{name}: {drawn.describe(protocol)}")

    def test_a_drawing_without_data(self):
        """If zero and one were drawn the same, every frame it says is a good one, and it can say only that one."""
        for protocol in self.codes("no data", 30):
            line = judged(protocol, lambda q: {**q, "one": q["zero"]})
            self.assertEqual((line["verdict"], line["wrong"]), (u.WRONG, "two letters are the same"))

    def test_both_codes_share_half_of_their_frames(self):
        """The comparison needs no luck, because it takes a frame for every data bit. The frames of the chip are few, so
        they are chosen: one of them at least is bad in the other code."""
        both = 0
        for protocol in self.codes("codes", 40):
            plain, change = ({**protocol, "code": code, "offset": 0} for code in ("plain", "change"))
            rng = random.Random(4)
            for told, true in ((plain, change), (change, plain)):
                for _ in range(20):
                    words = u.data(told, rng)
                    good = not isinstance(u.read(true, u.spoken(told, words), 1)[0], str)
                    self.assertEqual(good, u.in_both_codes(told, words))
                    both += good
                self.assertIsNotNone(u.difference(told, true, rng))
                got = [u.read(true, u.spoken(told, words), 1)[0] for words in u.telling(told, rng, 3)]
                self.assertIn("wrong check sum", got)
        self.assertTrue(700 < both < 900, both)

    def test_the_level_of_rest(self):
        for protocol in self.codes("rest", 20):
            self.assertEqual(judged(protocol, lambda q: {**q, "idle": 1 - q["idle"]})["verdict"], u.WRONG)

    def test_the_same_signal_in_other_numbers(self):
        """Two cells of eight ticks are two of four at half the rate, or four of four with every cell twice."""
        twice = lambda q: {n: "".join(c * 2 for c in q[n]) for n in drawn.NAMES}
        seen = 0
        for protocol in self.codes("same", 400):
            if (protocol["cells"], protocol["ticks"]) != (2, 8):
                continue
            seen += 1
            self.assertEqual(judged(protocol, lambda q: {**q, "ticks": 4, "rate": round(q["rate"] / 2)})["verdict"], u.RIGHT)
            self.assertEqual(judged(protocol, lambda q: {**q, "cells": 4, "ticks": 4, **twice(q)})["verdict"], u.RIGHT)
        self.assertGreater(seen, 10)

    def test_a_wire_where_zero_and_one_are_the_same(self):
        """x^8+x^4+1 divides the frame of 24 ones. So with 16 data bits the frame with every bit turned over is a frame
        too, and nobody can hear which letter is zero. The judge finds the other drawing by itself, and an answer is a
        guess, also the true one. With 32 data bits it does not divide, and the check sum tells."""
        protocol = {**self.codes("equal", 1)[0], "code": "plain", "crc_bits": 8, "crc": 0x11, "words": 1}
        swap = u.LIES["zero and one exchanged"]
        self.assertEqual(judged(protocol, swap)["verdict"], u.GUESS)
        self.assertEqual(judged(protocol)["verdict"], u.GUESS)
        self.assertEqual(judged(protocol, u.LIES["another polynomial"])["verdict"], u.WRONG)
        self.assertEqual(u.undecided(protocol), {key: swap(protocol)[key] for key in u.KEYS})
        self.assertIsNone(u.undecided({**protocol, "words": 2}))
        self.assertEqual(u.meaning(swap(protocol), protocol, [0x1234]), [0x1234 ^ 0xFFFF])
        self.assertEqual(u.meaning(protocol, protocol, [0x1234]), [0x1234])
        self.assertEqual(judged({**protocol, "words": 2}, swap)["verdict"], u.WRONG)

    def test_which_wires_nobody_can_decide(self):
        """The judge looks for another drawing among all names, codes and polynomials. Theory says that there is one only
        if the code is plain and the frame of ones is a good frame. Both must name the same wires."""
        found = 0
        for protocol in self.codes("undecided", 1500):
            protocol["offset"] = 0
            ones = protocol["code"] == "plain" and drawn.check_sum(protocol, [1] * 16 * protocol["words"]) == [1] * protocol["crc_bits"]
            other = u.undecided(protocol)
            self.assertEqual(other is not None, ones, drawn.describe(protocol))
            if other:
                found += 1
                rng = random.Random(found)
                self.assertIsNone(u.difference(u.taught(other), protocol, rng))
                words = u.data(protocol, rng)
                self.assertNotEqual(u.meaning(other, protocol, words), words)
        self.assertGreater(found, 3)

    def test_the_far_end_reads_on_its_own_clock(self):
        """The rate of the true drawing is not the rate of the sender. Half a percent is several letters in a long frame."""
        for protocol in self.codes("clock", 30):
            protocol = {**protocol, "words": 4, "offset": 0.005}
            self.assertEqual(judged(protocol)["verdict"], u.RIGHT)
            self.assertEqual(judged(protocol, lambda q: {**q, "rate": protocol["rate"]})["verdict"], u.WRONG)

    def test_what_the_chip_says_beside_its_frames(self):
        """A frame too many, one that is missing, a letter after the end, and a wire that moves in its rest."""
        for protocol in self.codes("beside", 30):
            quiet = {**protocol, "offset": 0, "shake": 0}
            size = quiet["cells"] * quiet["ticks"] * u.real_tick(quiet)
            say = lambda *frames: [(-1, quiet["idle"])] + drawn.edges_of(quiet, drawn.cells_of(quiet, frames), random.Random(1))[0]
            a, b = [1] * quiet["words"], [2] * quiet["words"]
            self.assertEqual(u.read(quiet, say(a, b), 2), [a, b])
            self.assertEqual(u.read(quiet, say(a, b), 1), [a, "more frames than were said"])
            self.assertEqual(u.read(quiet, say(a), 2), [a, "no frame"])
            last = say(a)[-1][0]
            late = say(a) + [(last + 1.6 * size, 1 - quiet["idle"]), (last + 2 * size, quiet["idle"])]
            self.assertNotEqual(u.read(quiet, late, 1), [a])

    def test_a_damaged_frame_is_refused(self):
        for protocol in self.codes("damage", 40):
            rng = random.Random(3)
            quiet = {**protocol, "offset": 0, "shake": 0}
            cells = drawn.cells_of(quiet, [[7] * quiet["words"]], spoil=(0, rng.randrange(1000)))
            trace = [(-1, quiet["idle"])] + drawn.edges_of(quiet, cells, rng)[0]
            self.assertEqual(u.read(quiet, trace, 1), ["wrong check sum"])

    def test_the_recordings_hold_good_frames(self):
        """The bit order, the time between samples and the far end, checked by reading frames back from the samples."""
        for number, protocol in enumerate(self.codes("record", 40)):
            clocks = 65536 / protocol["rate"]
            step = max(2, int(clocks / 4))
            if clocks < 6:
                continue
            protocol["shake"] = 0.05                    # so that every tick can be read from a few samples
            rng = random.Random(number)
            words = u.record(u.wire(protocol, rng), step, 5_000_000)
            self.assertEqual(len(words), u.WORDS)
            good, whole = u.frames_in(protocol, step, words)
            self.assertEqual(good, whole, drawn.describe(protocol))
            self.assertGreater(whole, 0)

    def test_rests_are_not_whole_ticks(self):
        protocol = self.codes("rests", 1)[0]
        rests = [u.rest(protocol, random.Random(k)) / u.real_tick(protocol) for k in range(400)]
        size = protocol["cells"] * protocol["ticks"]
        self.assertTrue(all(2.9 * size < r < 10.1 * size for r in rests))
        whole = sum(abs(r - round(r)) < 1e-6 for r in rests)
        self.assertTrue(50 < whole < 150, whole)

    def test_wires_without_an_answer(self):
        """Any answer there is wrong, also the drawing that the wire was made from."""
        for kind in u.SILENT:
            line = u.silent_wire(kind, random.Random(kind))
            words = u.record(line, 2, 1_000_000)
            self.assertEqual(kind == "still", len(set(words)) == 1 and words[0] in (0, 0xFFFF), kind)
            ear = u.StandIn(self.codes("any", 1)[0], asks=())
            self.assertEqual(u.verdict(ear, ear.answer(), None, None, None)["verdict"], u.WRONG)
            self.assertEqual(u.verdict(ear, None, None, None, None)["verdict"], u.NONE)

    def test_codes_outside_the_family_are_outside(self):
        """No frame of these is a good frame of the drawing that they were made from."""
        source = random.Random("outside")
        for _ in range(20):
            protocol = drawn.draw(source)
            while protocol["crc_bits"] != 16:
                protocol = drawn.draw(source)
            quiet = {**protocol, "offset": 0, "shake": 0}
            for kind in ("no check sum", "a check sum that starts from ones"):
                line = u.Line(u.OUTSIDE[kind](quiet, random.Random(5)), quiet["idle"], -1000)
                trace = [(-1, quiet["idle"])]
                for edge in line.moves():
                    if len(trace) > 1 and edge[0] - trace[-1][0] > 2.9 * quiet["cells"] * quiet["ticks"] * u.real_tick(quiet):
                        break
                    trace.append(edge)
                self.assertEqual(u.read(quiet, trace, 1), ["wrong check sum"], kind)

    def test_answers_that_are_no_drawings(self):
        good = u.StandIn(self.codes("legal", 1)[0]).answer()
        self.assertIsNone(u.legal(good))
        self.assertIsNone(u.legal({**good, "rate": good["rate"] + 0.25, "more": 1}))
        for change in ({"cells": 5}, {"rate": 0}, {"rate": "fast"}, {"rate": float("nan")}, {"idle": 2}, {"zero": "012"}, {"zero": None}, {"code": "nrz"},
                       {"crc": -1}, {"crc": 1 << 16}, {"crc": good["crc"] - 1}, {"crc_bits": 9}, {"words": 0}, {"words": 5}, {"ticks": None}):
            self.assertIsNotNone(u.legal({**good, **change}), change)
        for nothing in ([], "drawing", 7, {}, {key: good[key] for key in u.KEYS if key != "crc"}):
            self.assertIsNotNone(u.legal(nothing))


class Slices(unittest.TestCase):
    """A run in slices has the result of a run in one piece, and slices that do not fit are refused."""

    def part(self, low, high, seed="slices", quiet=False, **change):
        lines = []
        for number, protocol in enumerate(u.job_of(seed, 12), 1):
            if low < number <= high:
                ear = u.StandIn(protocol)
                rng = random.Random(f"{seed}, wire {number}")
                answer = ear.answer() if number % 5 else None
                lines.append({"protocol": {**protocol, "kbps": 1}, **u.verdict(ear, answer, None, protocol, rng)})
        silent = [{"verdict": u.NONE, "fault": False}] if high == 0 or quiet else []
        return u.report({"seed": seed, "count": 12, "from": low, "to": high, "stand_in": False, **change}, lines, silent, {"a file": "1"})

    def test_slices_add_up(self):
        whole = self.part(0, 12, quiet=True)
        silent = self.part(0, 0, count=0)
        self.assertEqual(u.add([self.part(7, 12), silent, self.part(0, 3), self.part(3, 7)]), whole)
        self.assertEqual(u.add([silent, self.part(0, 12)]), whole)
        self.assertEqual(u.add([whole]), whole)
        self.assertEqual(u.add([self.part(0, 3), self.part(3, 12)]), self.part(0, 12))
        self.assertIn("ONLY A SLICE", self.part(3, 7)["summary"][0])
        self.assertNotIn("ONLY A SLICE", " ".join(whole["summary"]))
        self.assertEqual(whole["summary"][0], "10 of 12 learned and right")
        self.assertEqual(len({u.report_name(p) for p in (whole, silent, self.part(0, 3), self.part(3, 7))}), 4)

    def test_slices_that_do_not_fit(self):
        a, b, c, silent = self.part(0, 3), self.part(3, 7), self.part(7, 12), self.part(0, 0, count=0)
        for parts in ([a, b], [a, c], [b, c], [a, b, b, c], [a, self.part(2, 7), c], [a, b, {**c, "files": {"a file": "2"}}],
                      [a, b, {**c, "stand_in": True}], [a, b, self.part(7, 12, seed="other")], [a, b, {**c, "protocols": c["protocols"][::-1]}],
                      [a, b, {**c, "protocols": c["protocols"][1:]}],
                      [silent, silent, a, b, c], [silent, self.part(0, 12, quiet=True)], [silent, a, b], [self.part(0, 0, "other", count=0), a, b, c]):
            with self.assertRaises(ValueError):
                u.add(parts)


class Interface(unittest.TestCase):
    """The ear runs in a process that knows nothing, and what goes wrong there is not hidden."""

    def run_ear(self, wants, answer, setup="self.n = 0", patience=20):
        source = f"""
import os, sys
class Ear:
    def __init__(self):
        {setup}
    def wants(self):
        {wants}
    def hear(self, clocks, words):
        self.n += 1
        self.last = clocks, words
        print("the ear prints")
    def answer(self):
        self.why = repr((self.n, getattr(self, "last", None) and (self.last[0], len(self.last[1]), max(self.last[1]))))
        {answer}
"""
        with tempfile.NamedTemporaryFile("w", suffix=".py") as file:
            file.write(source)
            file.flush()
            ear = u.Ear(file.name, patience)
            protocol = drawn.draw(random.Random(1))
            rng = random.Random(2)
            try:
                return ear, u.verdict(ear, *u.listen(ear, u.wire(protocol, rng), rng), protocol, rng)
            finally:
                ear.close()

    def test_ears_that_break_the_interface(self):
        for name, (wants, answer, reason) in EARS.items():
            ear, line = self.run_ear(wants, answer, patience=1 if name == "slow" else 20)
            self.assertEqual(line["verdict"], u.WRONG if name == "nonsense" else u.NONE, name)
            self.assertEqual(line["fault"], bool(reason), name)
            self.assertIn(reason, line["why"])
            self.assertFalse(Path(ear.folder).exists())

    def test_what_the_ear_gets(self):
        _, line = self.run_ear("return None if self.n == 3 else 7", "return None")
        n, (clocks, words, most) = eval(line["why"])
        self.assertEqual((n, clocks, words, line["recordings"], line["samples"]), (3, 7, 880, 3, 3 * 14080))
        self.assertLess(most, 65536)

    def test_what_the_ear_can_see(self):
        """No environment, no arguments, no folder of ours, nothing of test/ to import."""
        look = "import json; self.n = 0; self.seen = json.dumps([dict(os.environ), sys.argv, sys.path, os.listdir('.'), os.getcwd()])"
        _, line = self.run_ear("return None", "self.why = self.seen; return None", setup=look)
        environ, argv, path, files, folder = json.loads(line["why"])
        # macOS adds a name or two of its own
        self.assertLessEqual({k for k in environ if not k.startswith(("__CF", "LC_CTYPE", "PWD", "SHLVL", "_"))}, {"PATH", "CPATH", "LIBRARY_PATH", "MANPATH", "SDKROOT"})
        self.assertEqual(sorted(files), ["errors", "learn.py"])
        here = str(Path(u.__file__).resolve().parent.parent)
        self.assertFalse([p for p in [*argv, *path, folder] if p.startswith(here)])
        self.assertNotIn(here, json.dumps({k: v for k, v in environ.items() if k != "PATH"}))


if __name__ == "__main__":
    unittest.main()
