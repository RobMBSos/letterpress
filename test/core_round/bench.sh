#!/bin/bash
# The programs of the core round against the models of another author (bench_uart.py, bench_spi.py, bench_tenbase.py).
#
#   test/core_round/bench.sh uart [name]              SEED="any words" changes all contents. The name is a pattern for tests
#   TAPES=yes test/core_round/bench.sh uart [name]    then the sigrok decoders read the pins
#   WRONG=yes test/core_round/bench.sh uart [name]    the programs with a mistake. An error if one passes or fails for another reason
#   LONG=yes test/core_round/bench.sh uart 'uart_long.*'        the tests with a long wire
#   GATES=yes test/core_round/bench.sh uart 'uart_gates.*'      on test/gate_level_netlist.v, with Icarus
#
# LIMIT is in seconds. SLOT=2 lets a second one run beside the first, but only one of them with TAPES.
cd "$(dirname "$0")/../.." && mkdir -p build
bench=${1:?uart, spi or tenbase} filter=$2
name=${filter:-all} && name=${name//[^a-z0-9_]/_}
root=build/core_bench/${bench}_$name sim=build/core_bench/sim${SLOT:-1}
settings="SIM=verilator EXTRA_ARGS='--no-public-flat-rw --public-depth 1 -CFLAGS -O3'"
if [ "$GATES" = yes ]; then
  [ -s test/gate_level_netlist.v ] || { echo "test/gate_level_netlist.v is not there"; exit 1; }
  root=${root}_gates sim=${sim}_gates settings="SIM=icarus GATES=yes" LIMIT=${LIMIT:-14400}
  netlist=$(shasum test/gate_level_netlist.v | cut -d' ' -f1)
fi
[ "$WRONG" = yes ] && root=${root}_wrong
root=$root/${SEED:-letterpress} && root=${root// /_}
mkdir -p "$root" "$sim" && rm -f "$root/results.xml" "$root/sigrok.log"
[ "$TAPES" = yes ] && rm -rf test/tapes
wake=$(($(echo "${SEED:-letterpress}" | cksum | cut -d' ' -f1) % 1000000 + 1))      # the words in memory and registers before the reset
tools/box.sh "cd test && export SEED='${SEED:-letterpress}' WRONG=$WRONG LONG=$LONG WAKE=$wake PYTHONPATH=/w/test/core_round; timeout ${LIMIT:-6000} env $settings \
  make COCOTB_TEST_MODULES=bench_$bench COCOTB_RESULTS_FILE=/w/$root/results.xml ${filter:+COCOTB_TEST_FILTER='$filter'} TAPES=$TAPES SIM_BUILD=/w/$sim 2>&1" > "$root/run.log" 2>&1
{
  [ "$GATES" = yes ] && echo "netlist sha1 $netlist"
  grep -E "^%Error|Error:|clash" "$root/run.log" | grep -v POINT | cut -c1-220
  python3 test/core_round/bench_check.py "$root/results.xml" "$root/run.log" "$WRONG" || bad=1
  if [ "$TAPES" = yes ]; then              # a folder of test/tapes is named after its samples a second
    for folder in $(ls -d test/tapes/*/ 2> /dev/null); do
      docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 test/core_round/bench_sigrok.py "${folder%/}" >> "$root/sigrok.log" || bad=1
    done
    grep -v "^ok" "$root/sigrok.log"
  fi
  exit ${bad:-0}
} 2>&1 | tee "$root/verdict.txt"
[ "${PIPESTATUS[0]}" = 0 ] || exit 1                     # what bench_check.py and sigrok say
# A MEASURED line only tells a number, and may say that something does NOT keep up: it is no failure. What it measures is judged by points
said=$(grep -v "^MEASURED " "$root/verdict.txt")
# the judges that refuse what has the mistake are an AssertionError, and only that one may be there
[ "$WRONG" = yes ] && said=$(grep -v "AssertionError" <<< "$said")
! grep -qE "NOT|WRONG|Error" <<< "$said"
