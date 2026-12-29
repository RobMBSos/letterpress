# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Mistakes on purpose for more_a.py, chosen with WRONG, and the tests that each one has to fail.

`python3 more_a_mistakes.py results.xml [mistake] [short]` checks a run: without a mistake every test has to pass, with
one the listed tests have to fail, and a judge or a comparison has to be the reason. The other tests may do
what they want: they do not use the part that is wrong, or see the mistake only with some seeds."""

import re
import sys
import xml.etree.ElementTree as ElementTree

SPEAKS = "dshot600 mdio_controller nec_both lin_both spdif_sender spdif_receiver cec_initiator cec_longest"
MISTAKES = {                                    # name: tests that have to fail, in a program with the mistake
    "yes": SPEAKS,                              # one in each protocol. Of the two programs for S/PDIF both have it
    "ears": "nec_both lin_both spdif_receiver cec_follower",   # the receiver of the protocols with two sides
    # HDMI-CEC, when it speaks
    "deaf": "cec_initiator",                    # goes on after a block that nobody acknowledged
    "quits": "cec_initiator cec_longest",       # stops after a block that was acknowledged
    # HDMI-CEC, when it listens: one check of the program less
    "start-short": "cec_damaged",               # a start bit that is too short
    "start-long": "cec_damaged",                # a start bit that is too long
    "bit-shape": "cec_damaged",                 # a bit that is neither zero nor one
    "bit-watch": "cec_damaged cec_follower",    # a bit that does not come
    "ack-missing": "cec_follower",              # the bit for the acknowledge does not come
    "ack-watch": "cec_follower",                # the same, the program waits for it without end
    "all-missing": "cec_follower",              # the same in a message for all
    "all-rejected": "cec_follower",             # somebody rejects a message for all
    "too-many": "cec_longest",                  # more than 16 blocks
}  # fmt: skip
# With SHORT there is less to see. What is not here can pass.
SHORT = {
    "yes": "dshot600 mdio_controller nec_both spdif_sender spdif_receiver cec_initiator",
    "ears": "spdif_receiver",
}
REASONS = ("AssertionError", "Wrong")


def main(path, wrong="", short=""):
    results, faults = {}, []
    for case in ElementTree.parse(path).iter("testcase"):
        if case.find("skipped") is None:
            bad = case.find("failure") if case.find("failure") is not None else case.find("error")
            # the last line of the traceback that begins at the margin has the name of the exception
            lines = [] if bad is None else re.findall(r"^(?:\w+\.)*(\w+)(?::|$)", (bad.text or "") + (bad.get("message") or ""), re.M)
            results[case.get("name")] = None if bad is None else (lines or ["?"])[-1]
    if not results:
        faults.append("no test ran")
    if not wrong:
        faults += [f"{name} failed" for name, reason in results.items() if reason]
    else:
        must = ((SHORT if short else MISTAKES).get(wrong, "")).split()
        ran = [name for name in must if name in results]
        if not ran:
            faults.append(f"no test ran that has to fail with WRONG={wrong}")
        for name in ran:
            if results[name] is None:
                faults.append(f"{name} passed, and has to fail with WRONG={wrong}")
            elif results[name] not in REASONS:
                faults.append(f"{name} failed with {results[name]}, not by a judge or a comparison")
        others = [name for name in results if name not in must]
        print(f"WRONG={wrong}: has to fail: {', '.join(ran)}. The others:",
              ", ".join(f"{name} {'fails' if results[name] else 'passes'}" for name in others) or "none")
    for fault in faults:
        print("NOT AS IT SHOULD BE:", fault)
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
