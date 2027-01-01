# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Reads the results of a bench of the core round. `python3 bench_check.py results.xml log [yes]` prints the points of the
scope sheet with their yes and no. Without a mistake every test has to pass. With WRONG=yes the tests in MISTAKES have to
fail, a judge or a comparison has to be the reason, and it has to be the one that the mistake makes."""

import re
import sys
import xml.etree.ElementTree as ElementTree
from collections import OrderedDict

SENDER = "the wire is not high at the start|1 came, 1 were asked, from number 0 on came \\[0\\]"
MISTAKES = {                    # broken=True of uart turns TXD over. Tests that only hear are right with it
    "uart_(formats|rates|any_rate|slow|classic|tolerance|duplex|gaps|damage|glitch|break_out|values|change|note|cts|rts|starts|pace|quiet|half|orders|credit/busy=True|gates|gates_flow|long|long_count)(/.*)?": SENDER,
    # broken=True of spi turns the levels of MOSI, or of all data of the target, over. The memory then reads another command and never answers
    "spi_(ctl_(modes|words|length|times|mixed|clocks|note)|gates_ctl)(/.*)?": "from number 0 on came|wrong words sent, the first is number 0",
    "spi_(tgt_(modes|cut|many|long)|gates_tgt)(/.*)?": r"from number 0 on came|the byte 0 of \d+ on MISO is",
    "spi_tgt_limits/.*": "the clock of the host note, [0-9.]+ MHz, is inside of the limit: right only up to 0 kHz",
    "spi_(mem_(read|write|busy|random|limits)|gates_mem)(/.*)?": "is None, the part gives|BUSY was never seen",
    # and the flash of the model hears another command and answers nothing, or zeros
    "spi_ctl_flash/.*": r"from number 0 on came \[0, 0(, 0)?\], asked \[(239|2),",
    # broken=True of tenbase spoils the check sequence of what is sent. All that is only heard stays right
    "tenbase_(sent|gap|pulses/case=frames|link/case=refused|bursts|turn|many|duplex|defer|collision|preamble|unhit|inside|hits|shared|busy|guard|full/area=(264|0)|nonsense/.*area=(264|900)|changed|move|sixteen|gates|gates_ring)(/.*)?": "wrong check sequence",
}
UNHURT = {                      # points that the mistake must not touch, by the end of their name
    "uart": ", heard",
}


def main(path, log, wrong=""):
    text = open(log).read()
    points, faults = OrderedDict(), []
    for number, name, result in re.findall(r"POINT ([^\s:]+):? (.*?) (yes|no: .*)$", text, re.M):
        points.setdefault(number, []).append((name, result))
    for number, all_of_it in sorted(points.items(), key=lambda pair: (not pair[0].isdigit(), pair[0].zfill(3))):
        good = sum(result == "yes" for _, result in all_of_it)
        print(f"point {number}: {good} of {len(all_of_it)} checks hold")
        for name, result in all_of_it:
            if result != "yes" and not wrong:
                print(f"    {name}: {result}")
            if result != "yes" and wrong and any(name.endswith(end) for end in UNHURT.values()):
                faults.append(f"the mistake is in the sender, but {name} {result}")
    for line in re.findall(r"MEASURED .*", text):
        print(line)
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
            must = next((why for test, why in MISTAKES.items() if re.fullmatch(test, name)), None)
            if must and bad is None:
                faults.append(f"{name} passed, and has to fail with WRONG=yes")
            elif not must and bad is not None and name.startswith("tenbase_"):
                faults.append(f"{name} only hears or looks at the link, and fails")
            elif must and not ("AssertionError" in text and re.search(must, text)):
                faults.append(f"{name} failed, but not by the judge it was made for")
    if not ran:
        faults.append("no test ran")
    for fault in faults:
        print("NOT AS IT SHOULD BE:", fault)
    print(f"{ran} tests ran, {'as they should' if not faults else 'NOT as they should'}{' with the mistakes' if wrong else ''}")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
