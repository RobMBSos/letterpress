#!/bin/bash
# Lets the chip learn wires that nobody described, and judges what it learned (docs/UNKNOWN.md).
#
#   tools/unknown.sh <seed> [count]                 any text is a seed, 5 wires if not given
#   tools/unknown.sh drand:<round> [count]          the seed is that round of the public drand beacon
#   tools/unknown.sh --silent <seed>                the four wires that must give no answer, ten minutes
#   FROM=64 TO=128 tools/unknown.sh <seed> 256      a slice: the wires 65 to 128 of those 256
#   tools/unknown.sh --stand-in <seed> [count]      a test of the judge: the ear is told every drawing
#   python3 test/unknown.py --add <reports>         adds the reports of slices and silent wires up to one
#
# A run that begins at wire 1 judges the judge first. Parts may run at the same time. The reports go to
# build/unknown/. Without the chip, and much faster: python3 test/unknown.py --offline <seed> [count]
cd "$(dirname "$0")/.." && mkdir -p build/unknown
kind=ear
if [[ $1 == --stand-in || $1 == --silent ]]; then kind=${1#--}; shift; fi
if [[ $kind != stand-in && ! -f tools/learn.py ]]; then
  echo "tools/learn.py is not here yet. With --stand-in the judge runs with an ear that is told the drawing."
  exit 2
fi
asked=${1:-rehearsal}
seed=$asked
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
# The seed goes through a file, so that no shell and no make can read anything into it. The name of that file is safe.
read -r name silent < <(python3 -B -c '
import json, sys
sys.path.insert(0, "test")
import unknown
seed, kind, *numbers = sys.argv[1:]
count, low, high = (0, 0, 0) if kind == "silent" else map(int, numbers)
if kind != "silent" and not 0 <= low < high <= count:
    sys.exit(f"there is no slice from {low} to {high} of {count} wires")
job = {"seed": seed, "count": count, "from": low, "to": high, "stand_in": kind == "stand-in"}
name = unknown.report_name(job)[:-5]
(unknown.FOLDER / f"{name}.job").write_text(json.dumps(job))
print(name, unknown.report_name({**job, "from": 0, "to": 0}))
' "$seed" "$kind" "${2:-5}" "${FROM:-0}" "${TO:-${2:-5}}")
[[ -n $name ]] || exit 2
base=build/unknown/$name
rm -f "$base.json" "$base.xml"
# Two parts that start together must not build the same simulator at the same time.
SIM=${SIM:-verilator}
if [[ $SIM == verilator ]]; then
  for (( waited = 0; waited < 600; waited++ )); do mkdir build/unknown/building 2> /dev/null && break; sleep 1; done
  trap 'rmdir build/unknown/building 2> /dev/null' EXIT
  tools/box.sh "cd test && make SIM=verilator sim_build/rtl_verilator/Vtop 2>&1" > "$base.log" 2>&1
  rmdir build/unknown/building; trap - EXIT
fi
tools/box.sh "cd test && SIM=$SIM timeout ${LIMIT:-3000} make COCOTB_TEST_MODULES=unknown_chip COCOTB_RESULTS_FILE=../$base.xml JOB=$name.job 2>&1" >> "$base.log" 2>&1
grep -E "^%Error|Assertion|Error:|unknown: |\*\* TESTS" "$base.log" | sed 's/^.*unknown: //' | cut -c1-600
if [[ $kind == ear && -f $base.json && ! -f build/unknown/$silent ]]; then
  echo "Not run: the wires that must give no answer. They take about ten minutes: tools/unknown.sh --silent \"$asked\""
fi
grep -q "FAIL=0" "$base.log"
