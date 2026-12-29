#!/bin/bash
# Six more protocols against judges of another author: spdif, cec, mdio, lin, nec, dshot (test/more_a.py).
#
#   tools/more_a.sh [name] [make variables]     SEED="any words" changes all contents
#   TAPES=yes tools/more_a.sh [name]            then the sigrok decoders read what the chip said
#   WRONG=yes tools/more_a.sh [name]            a mistake on purpose. test/more_a_mistakes.py lists the names and which tests
#                                               each one has to fail. With "yes" these are all but cec_follower and
#                                               cec_damaged. If one of them passes, this script ends with an error.
#   SHORT=yes tools/more_a.sh [name]            as little content as covers each side, a good and a damaged message
#   GATES=yes tools/more_a.sh name              the short content on test/gate_level_netlist.v. Give a name, because
#                                               nec_both and cec_initiator need many hours. LIMIT is in seconds.
cd "$(dirname "$0")/.." && mkdir -p build
# These protocols are slow, so the simulator is built for speed: optimised, and only the pins can be seen.
fast="SIM_BUILD=sim_build/more EXTRA_ARGS='--no-public-flat-rw --public-depth 1 -CFLAGS -O3'"
[ "${SIM:-verilator}" != verilator ] && fast=
[[ " $* " == *" GATES=yes "* ]] && GATES=yes
if [ "$GATES" = yes ]; then     # Verilator cannot read the delays of the cells
  [ -f test/gate_level_netlist.v ] || { echo "test/gate_level_netlist.v is not there"; exit 1; }
  SIM=icarus fast="GATES=yes SIM_BUILD=sim_build/more_gates" LIMIT=${LIMIT:-7200}
fi
[ "$TAPES" = yes ] && rm -rf test/tapes
tools/box.sh "cd test && export SEED='${SEED:-letterpress}' WRONG=$WRONG SHORT=$SHORT; rm -f sim_build/more_a.xml; SIM=${SIM:-verilator} timeout ${LIMIT:-3000} make COCOTB_TEST_MODULES=more_a COCOTB_RESULTS_FILE=sim_build/more_a.xml ${1:+COCOTB_TEST_FILTER=$1} TAPES=$TAPES $fast ${*:2} 2>&1" > build/more_a.log 2>&1
grep -E "^%Error|Assertion|Wrong|Error:|clash|\*\* |INFO +cocotb.tb" build/more_a.log | grep -v '\*\*\*\*\*' | cut -c1-260
[ -n "$SHORT" ] || { [ "$GATES" = yes ] && SHORT=yes; }
python3 test/more_a_mistakes.py test/sim_build/more_a.xml "$WRONG" "$SHORT" || exit 1
if [ "$TAPES" = yes ]; then
  outside() { docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 -c "import sys; sys.path.insert(0, 'test')
import outside; outside.RATE = $1; sys.argv = ['outside.py', '$2']; outside.main()"; }
  ls test/tapes/*.json > /dev/null 2>&1 && outside 60_000_000 test/tapes
  ls test/tapes/slow/*.json > /dev/null 2>&1 && outside 1_000_000 test/tapes/slow
fi
