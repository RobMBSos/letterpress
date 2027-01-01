#!/bin/bash
# The author's own tests of i2c and usb (own_opus.py).
#   test/core_round/own_opus.sh [name]             SEED="any words" changes all contents
#   TAPES=yes test/core_round/own_opus.sh [name]   then the sigrok decoders read what the wires did
#   MODULE=own_opus_usb                            the tests of usb and not those of i2c
#   WRONG=yes test/core_round/own_opus.sh [name]   the mistakes on purpose: every test has to fail
cd "$(dirname "$0")/../.." && mkdir -p build
module=${MODULE:-own_opus} out=core_$module$SLOT
[ "$TAPES" = yes ] && rm -rf test/tapes
tools/box.sh "cd test && export SEED='${SEED:-letterpress}' WRONG=$WRONG PYTHONPATH=/w/test/core_round; SIM=verilator timeout ${LIMIT:-1500} make COCOTB_TEST_MODULES=$module \
  COCOTB_RESULTS_FILE=/w/build/$out.xml ${1:+COCOTB_TEST_FILTER='$1'} TAPES=$TAPES SIM_BUILD=sim_build/$out EXTRA_ARGS='--no-public-flat-rw --public-depth 1 -CFLAGS -O3' 2>&1" > build/$out.log 2>&1
grep -E "^%Error|Assertion|Error|clash|\*\* |INFO +cocotb.tb" build/$out.log | grep -v '\*\*\*\*\*' | cut -c1-260
if [ "$TAPES" = yes ]; then              # a folder of test/tapes is named after its samples a second
  ls -d test/tapes/*/ > /dev/null 2>&1 || { echo 'no tapes'; bad=1; }
  for folder in $(ls -d test/tapes/*/ 2> /dev/null); do
    docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 -c "import sys; sys.path.insert(0, 'test')
import outside; outside.RATE, outside.CHANNELS = $(basename "$folder"), 32; sys.argv = ['outside.py', '$folder']; outside.main()" || bad=1
  done
fi
exit ${bad:-0}
