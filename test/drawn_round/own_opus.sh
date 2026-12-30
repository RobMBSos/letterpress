#!/bin/bash
# The author's own tests of stepper_motor, em4100, aud, sda2506 and flexray (own_opus.py).
#   test/drawn_round/own_opus.sh [name]             SEED="any words" changes all contents
#   TAPES=yes test/drawn_round/own_opus.sh [name]   then the sigrok decoders read what the wires did
#   WRONG=yes test/drawn_round/own_opus.sh [name]   the mistakes on purpose. Every test but aud_rest and flexray_symbols has to fail
cd "$(dirname "$0")/../.." && mkdir -p build
[ "$TAPES" = yes ] && rm -rf test/tapes
tools/box.sh "cd test && export SEED='${SEED:-letterpress}' WRONG=$WRONG PYTHONPATH=/w/test/drawn_round; SIM=verilator timeout ${LIMIT:-900} make COCOTB_TEST_MODULES=own_opus \
  COCOTB_RESULTS_FILE=/w/build/own_opus.xml ${1:+COCOTB_TEST_FILTER='$1'} TAPES=$TAPES SIM_BUILD=sim_build/own EXTRA_ARGS='--no-public-flat-rw --public-depth 1 -CFLAGS -O3' 2>&1" > build/own_opus.log 2>&1
grep -E "^%Error|Assertion|Error|clash|\*\* |INFO +cocotb.tb" build/own_opus.log | grep -v '\*\*\*\*\*' | cut -c1-260
if [ "$TAPES" = yes ]; then              # a folder of test/tapes is named after its samples a second
  for folder in $(ls -d test/tapes/*/ 2> /dev/null); do
    docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 -c "import sys; sys.path.insert(0, 'test')
import outside; outside.RATE, outside.CHANNELS = $(basename "$folder"), 32; sys.argv = ['outside.py', '$folder']; outside.main()" || bad=1
  done
fi
exit ${bad:-0}
