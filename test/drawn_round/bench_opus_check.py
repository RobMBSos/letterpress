# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Reads the results of bench_opus.py. `python3 bench_opus_check.py results.xml log [yes]` prints the points of the scope
sheets with their yes and no. Without a mistake every test has to pass. With WRONG=yes the tests in MISTAKES have to fail,
and a judge or a comparison has to be the reason."""

import re
import sys
import xml.etree.ElementTree as ElementTree
from collections import OrderedDict

MISTAKES = {                    # tests that speak with the program of the host note that has a mistake
    "graycode_source.*": "path|wires|no step|state",
    "graycode_counter.*": "the host gets",
    "dcf77_clock/.*": "the host gets",
    "avr_pdi_target.*": "parity",
    "dcf77_sender.*": "a mark of",
    "tdm_audio_roles/role=0.*": "but the first: .* frames, asked were",      # a right master has a no in its first frame too
    "tdm_audio_roles/role=1.*": "of them right",
    "avr_pdi_programmer/case=[0-689]": "wrong parity",
    "lpc_cycles/.*": "turn-around|1111",
}


def main(path, log, wrong=""):
    points, faults = OrderedDict(), []
    for number, name, result in re.findall(r"POINT (\S+) (.*?) (yes|no: .*)$", open(log).read(), re.M):
        points.setdefault(number, []).append((name, result))
    for number, all_of_it in points.items():
        good = sum(result == "yes" for _, result in all_of_it)
        print(f"point {number}: {good} of {len(all_of_it)} checks hold")
        for name, result in all_of_it:
            if result != "yes" and not wrong:
                print(f"    {name}: {result}")
    ran = 0
    for case in ElementTree.parse(path).iter("testcase"):
        if case.find("skipped") is not None:
            continue
        ran += 1
        name, bad = case.get("name"), case.find("failure") if case.find("failure") is not None else case.find("error")
        text = "" if bad is None else (bad.get("message") or "") + (bad.text or "")
        if not wrong:
            if bad is not None:
                faults.append(f"{name} failed" if "points do not hold" in text else f"{name} STOPPED OUTSIDE ITS POINTS, so some were not judged")
        else:
            must = next((text for test, text in MISTAKES.items() if re.fullmatch(test, name)), None)
            if must and bad is None:
                faults.append(f"{name} passed, and has to fail with WRONG=yes")
            elif must and not (("AssertionError" in text or "Wrong" in text) and re.search(must, text)):
                faults.append(f"{name} failed, but not by the judge it was made for")
    if not ran:
        faults.append("no test ran")
    for fault in faults:
        print("NOT AS IT SHOULD BE:", fault)
    print(f"{ran} tests ran, {'as they should' if not faults else 'NOT as they should'}{' with the mistakes' if wrong else ''}")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
