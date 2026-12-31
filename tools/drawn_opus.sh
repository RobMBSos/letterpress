#!/bin/bash
# The programs for graycode, dcf77, tdm_audio, avr_pdi and lpc against the models of another author (test/drawn_round/bench_opus.py).
#
#   tools/drawn_opus.sh [name]              SEED="any words" changes all contents. The name is the start of a test
#                                           dcf77_sender, dcf77_clock and dcf77_damage need a run each: after 9000 s of
#                                           time in the simulator the numbers of its clock are too long, and it stands still
#   TAPES=yes tools/drawn_opus.sh [name]    then the sigrok decoders read the pins
#   WRONG=yes tools/drawn_opus.sh [name]    the programs with a mistake. An error if one passes or fails for another reason
#   SHORT=yes tools/drawn_opus.sh [name]    little content
#   GATES=yes tools/drawn_opus.sh name      the short content on test/gate_level_netlist.v, with Icarus. LIMIT is in seconds
#                                           avr_pdi_programmer, avr_pdi_silent and avr_pdi_target need a run each there
cd "$(dirname "$0")/.." && mkdir -p build
name=${1:-all} && name=${name//[^a-z0-9_]/_}
root=build/drawn_opus/$name settings="SIM=verilator EXTRA_ARGS='--no-public-flat-rw --public-depth 1 -CFLAGS -O3'"
if [ "$GATES" = yes ]; then
  [ -s test/gate_level_netlist.v ] || { echo "test/gate_level_netlist.v is not there"; exit 1; }
  root=${root}_gates settings="SIM=icarus GATES=yes" LIMIT=${LIMIT:-14400}
fi
mkdir -p "$root" && rm -f "$root/results.xml"
[ "$TAPES" = yes ] && rm -rf test/tapes
tools/box.sh "cd test && export SEED='${SEED:-letterpress}' WRONG=$WRONG SHORT=$SHORT PYTHONPATH=/w/test/drawn_round; timeout ${LIMIT:-1800} env $settings \
  make COCOTB_TEST_MODULES=bench_opus COCOTB_RESULTS_FILE=/w/$root/results.xml ${1:+COCOTB_TEST_FILTER='$1.*'} TAPES=$TAPES SIM_BUILD=/w/$root 2>&1" > "$root/run.log" 2>&1
grep -E "^%Error|Error:|clash|\*\* |INFO +cocotb.tb" "$root/run.log" | grep -v '\*\*\*\*\*\|POINT' | cut -c1-220
python3 test/drawn_round/bench_opus_check.py "$root/results.xml" "$root/run.log" "$WRONG" || bad=1
if [ "$TAPES" = yes ]; then              # a folder of test/tapes is named after its samples a second
  for folder in $(ls -d test/tapes/*/ 2> /dev/null); do
    docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 -c "import sys; sys.path.insert(0, 'test')
import outside; outside.RATE, outside.CHANNELS = $(basename "$folder"), 32; sys.argv = ['outside.py', '$folder']; outside.main()" || bad=1
  done
fi
exit ${bad:-0}
