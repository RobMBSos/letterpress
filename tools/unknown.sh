#!/bin/bash
# Lets the chip learn wires that nobody described, and judges what it learned (test/unknown.py).
#
#   tools/unknown.sh <seed> [count]                 any text is a seed, 5 protocols if not given
#   tools/unknown.sh drand:<round> [count]          the seed is that round of the public drand beacon
#   tools/unknown.sh --stand-in <seed> [count]      a test of the judge: the ear is told every drawing
#
# The first step judges the judge. The report goes to build/unknown/. Without the chip, and much faster:
# python3 test/unknown.py --offline <seed> [count]
cd "$(dirname "$0")/.." && mkdir -p build/unknown
truth=false
if [[ $1 == --stand-in ]]; then truth=true; shift; fi
if [[ $truth == false && ! -f tools/learn.py ]]; then
  echo "tools/learn.py is not here yet. With --stand-in the judge runs with an ear that is told the drawing."
  exit 2
fi
seed=${1:-rehearsal}
if [[ $seed == drand:* ]]; then
  round=${seed#drand:}
  value=$(curl -s --max-time 30 "https://api.drand.sh/public/$round" | python3 -c 'import json, sys; print(json.load(sys.stdin)["randomness"])' 2>/dev/null)
  if [[ ! $value =~ ^[0-9a-f]{64}$ ]]; then
    echo "round $round of drand has no value yet: it comes out at $(python3 -c "import datetime; print(datetime.datetime.fromtimestamp(1595431050 + 30 * ($round - 1), datetime.timezone.utc))")"
    exit 2
  fi
  seed="drand $round $value"
  echo "seed: $seed"
fi
rm -f build/unknown/silent.json build/unknown.xml
# The seed goes through a file, so that no shell and no make can read anything into it.
python3 -c 'import json, sys; json.dump({"seed": sys.argv[1], "count": int(sys.argv[2]), "stand_in": sys.argv[3] == "true"}, open("build/unknown/job.json", "w"))' \
  "$seed" "${2:-5}" "$truth" || exit 2
tools/box.sh "cd test && SIM=${SIM:-verilator} timeout ${LIMIT:-3000} make COCOTB_TEST_MODULES=unknown_chip COCOTB_RESULTS_FILE=../build/unknown.xml 2>&1" > build/unknown.log 2>&1
grep -E "^%Error|Assertion|Error:|unknown: |\*\* TESTS" build/unknown.log | sed 's/^.*unknown: //' | cut -c1-600
grep -q "FAIL=0" build/unknown.log
