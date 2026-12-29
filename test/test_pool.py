# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The pool of the public draw is what docs/DRAWN.md says. Run: python3 -m unittest discover -s test -p test_pool.py

The comparison with sigrok itself needs its image:
docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 test/pool.py --check"""

import re
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pool

DOC = (HERE.parent / "docs" / "DRAWN.md").read_text()


class Pool(unittest.TestCase):
    def test_every_decoder_has_a_verdict(self):
        self.assertEqual(len(pool.TABLE), 111)
        self.assertEqual(list(pool.TABLE), sorted(pool.TABLE))
        for name, (verdict, long, note) in pool.TABLE.items():
            self.assertIn(verdict, {**pool.OUT, **pool.EXPECT}, name)
            self.assertTrue(long, name)
            self.assertTrue(note or verdict not in ("part", "no", "content", "helper", "copy"), f"{name} says nothing")

    def test_the_text_agrees_with_the_table(self):
        count = Counter(verdict for verdict, _, _ in pool.TABLE.values())
        rows = [int(n) for n in re.findall(r"\| (\d+) \|$", DOC, re.M)]
        self.assertEqual(rows, [count[k] for k in ("content", "spoken", "begun", "helper", "copy")])
        listed = re.search(r"^> (.*)$", DOC, re.M)[1]
        self.assertEqual(re.findall(r"`(\w+)`", listed), pool.POOL)
        self.assertIn(f"The other {len(pool.POOL)} are the pool", DOC)
        self.assertIn(f"For the other {count['open']} we see no limit", DOC)
        said = dict(re.findall(r"^\| `(\w+)` \| (Does not fit|A part at best) \|", DOC, re.M))
        self.assertEqual(said, {n: {"no": "Does not fit", "part": "A part at best"}[v] for n, (v, _, _) in pool.TABLE.items() if v in ("no", "part")})

    def test_the_order_is_fixed(self):
        """These ten came from printf, shasum and sort, not from Python."""
        ten = "flexray ac97 am230x mcs48 maple_bus tdm_audio sdcard_sd dsi iec i2s".split()
        self.assertEqual(pool.draw("demo"), ten)
        self.assertEqual(pool.draw("demo", 3), ten[:3])
        whole = pool.draw("demo", 1000)
        self.assertEqual(sorted(whole), sorted(pool.POOL))

    def test_the_order_does_not_depend_on_the_process(self):
        """Not on the seed of Python's own hashes, and not on the order of the table."""
        for hashes in ("0", "1", "77"):
            out = subprocess.run([sys.executable, "-B", str(HERE / "pool.py"), "demo", "10"], capture_output=True, text=True, env={"PYTHONHASHSEED": hashes, "PYTHONUTF8": "1"})
            self.assertEqual([line.split()[1] for line in out.stdout.splitlines()], pool.draw("demo"))
        before = list(pool.POOL)
        try:
            pool.POOL.reverse()
            self.assertEqual(pool.draw("demo")[0], "flexray")
        finally:
            pool.POOL[:] = before

    def test_every_entry_can_be_drawn(self):
        """Over many seeds each entry comes as often as the others: 10 of 36."""
        seeds = 3000
        times = Counter(name for k in range(seeds) for name in pool.draw(f"fair {k}"))
        share = 10 / len(pool.POOL)
        for name in pool.POOL:
            self.assertLess(abs(times[name] / seeds - share), 0.045, name)      # five times the spread of chance


if __name__ == "__main__":
    unittest.main()
