#!/bin/bash
# SEED=draw SEEDS=5 TAPES=yes tools/drawn_astra.sh [name]
# WRONG=yes selects the faulty program. GATES=yes runs a short test.
set -eu
cd "$(dirname "$0")/.."
names="stepper_motor em4100 aud sda2506"
if [ $# -eq 0 ]; then
    failed=0
    for name in $names; do "$0" "$name" || failed=1; done
    exit "$failed"
fi
name=$1
case " $names " in *" $name "*) ;; *) echo "Choose from $names" >&2; exit 2 ;; esac
w=/w
[ "${BOX:-}" != none ] || w=$PWD
sim=verilator
if [ "${GATES:-}" = yes ]; then
    [ -s test/gate_level_netlist.v ] || { echo "Missing gate netlist"; exit 1; }
    sim=icarus
fi
root=build/drawn_astra/$name/$sim
simdir=$root/sim
[ "${WRONG:-}" != yes ] || root=$root/wrong
mkdir -p "$root"
rm -f "$root"/{results.xml,pins.jsonl}
seed=$(printf %q "${SEED:-draw}")
run="cd test && export SEED=$seed SEEDS=${SEEDS:-1} WRONG=${WRONG:-no} TAPES=${TAPES:-no} DRAW_ROOT=$w/$root GATES=${GATES:-no}"
run="$run && timeout ${LIMIT:-3600} make -j1 SIM=$sim SIM_BUILD=$w/$simdir COCOTB_TEST_MODULES=drawn_round.bench_astra COCOTB_TEST_FILTER=$name COCOTB_RESULTS_FILE=$w/$root/results.xml"
status=0
tools/box.sh "$run" >"$root/run.log" 2>&1 || status=1
grep -E 'cocotb.tb |TESTS=|Error:|^%Error|WARNING  cocotb.regression' "$root/run.log" | cut -c1-300 || true
grep -q 'TESTS=1 PASS=1 FAIL=0' "$root/run.log" || status=1
if [ "${TAPES:-}" = yes ] && [ "${WRONG:-}" != yes ]; then
    box=()
    [ "${BOX:-}" = none ] || box=(docker run --rm -v "$PWD:/w" -w /w letterpress-sigrok)
    "${box[@]}" python3 -B test/drawn_round/bench_astra.py "$root" || status=1
fi
exit "$status"
