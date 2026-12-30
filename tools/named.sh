#!/bin/bash
# The chip records twelve real signals and relatives of them, and the ear names them (test/named.py).
#
#   tools/named.sh [seed]           any text is a seed. The infrared signals are slow: about 20 minutes
#
# Without the chip: python3 test/named.py [seed] [count]
cd "$(dirname "$0")/.." && mkdir -p build/named
python3 -c 'import json, sys; json.dump({"seed": sys.argv[1]}, open("build/named/job.json", "w"))' "${1:-names}" || exit 2
tools/box.sh "cd test && SIM=${SIM:-verilator} timeout ${LIMIT:-3000} make COCOTB_TEST_MODULES=named_chip COCOTB_RESULTS_FILE=../build/named/results.xml 2>&1" > build/named/log 2>&1
grep -E "^%Error|Assertion|Error:|named: |\*\* TESTS" build/named/log | sed 's/^.*named: //' | cut -c1-900
grep -q "FAIL=0" build/named/log
