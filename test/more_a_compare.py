# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Compares two files that more_a.py wrote with TRACE, from the RTL and from the gates, with the same SEED and SHORT:

    python3 more_a_compare.py rtl.txt gates.txt [ps]

The files have the settled states of all output pins. The gates may be later by up to `ps` (200), because their
flip-flops have a delay of 100 ps. Every other difference is printed: another state, or one that only one side has."""

import sys


def load(path):
    return [(int(line.split()[0]), line.split()[1:]) for line in open(path)]


def main(one, two, most=200):
    a, b, most = load(one), load(two), int(most)
    late = [y[0] - x[0] for x, y in zip(a, b)]
    wrong = [k for k, (x, y) in enumerate(zip(a, b)) if x[1] != y[1] or not 0 <= late[k] <= most]
    print(f"{len(a)} and {len(b)} states, until {a[-1][0] / 1e6:.1f} and {b[-1][0] / 1e6:.1f} us")
    if not wrong and abs(len(a) - len(b)) <= 1:                          # one can stop just before the last change
        print(f"the same states, the second later by {min(late)} to {max(late)} ps")
        return 0
    first = wrong[0] if wrong else min(len(a), len(b))
    print(f"{len(wrong)} differences, the first is state {first}")
    for k in range(max(0, first - 2), first + 4):
        print("  ", *(f"{x[k][0]} {' '.join(x[k][1])}" if k < len(x) else "-" for x in (a, b)), sep="   ")
    return 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
