#!/bin/bash
# Runs the cocotb tests in Verilator. Arguments: a filter for the test names, then make variables.
cd "$(dirname "$0")/.." && mkdir -p build
tools/box.sh "cd test && export SEEDS=${SEEDS:-1}; SIM=${SIM:-verilator} timeout ${LIMIT:-500} make ${1:+COCOTB_TEST_FILTER=$1} ${*:2} 2>&1" > build/test.log 2>&1
grep -E "^%Error|Assertion|\*\* |Error:|clash|INFO +cocotb.tb" build/test.log | grep -v '\*\*\*\*\*' | cut -c1-230
