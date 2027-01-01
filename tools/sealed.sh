#!/bin/bash
# The sealed round: protocols drawn from a seed, said and heard by the chip (docs/SEALED.md).
#
#   tools/sealed.sh <seed> [count] [make variables]     any text is a seed, 20 protocols if not given
#   tools/sealed.sh drand:<round> [count]               the seed is that round of the public drand beacon
#
# The report goes to test/sealed/. It ends with an error if a test fails, or if none ran.
cd "$(dirname "$0")/.." && mkdir -p build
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
tools/box.sh "cd test && SIM=${SIM:-verilator} timeout ${LIMIT:-3000} make COCOTB_TEST_MODULES=sealed COCOTB_RESULTS_FILE=sealed.xml SEALED='$seed' COUNT=${2:-20} ${*:3} 2>&1" > build/sealed.log 2>&1
status=$?
grep -q "PASS=[1-9]" build/sealed.log || [ $status != 0 ] || status=1      # make says nothing if no test ran
grep -E "^%Error|Assertion|Error:|WRONG|sealed round|\*\* TESTS" build/sealed.log | cut -c1-600
exit $status
