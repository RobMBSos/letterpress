#!/bin/bash
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
# Verilator through the pins. SEED=text SEEDS=5 TAPES=yes tools/more_b.sh [name]
# BREAK=yes deliberately damages the chosen alphabet. Expect a failed test.
set -eu
cd "$(dirname "$0")/.."
mkdir -p build
name=${1:-}
[[ "$name" =~ ^[a-z0-9_]*$ && ${SEEDS:-1} =~ ^[1-9][0-9]*$ ]] || exit 2
seed=$(printf %s "${SEED:-letterpress}" | base64 | tr -d '\n')
flags="SEED64=$seed SEEDS=${SEEDS:-1}"
if [[ ${FULL:-no} == yes ]]; then flags="$flags FULL=yes"; fi
if [[ ${BREAK:-no} == yes ]]; then flags="$flags BREAK=yes"; fi
if [[ ${TAPES:-no} == yes ]]; then flags="$flags TAPES=yes"; fi
if [[ ${GATES:-no} == yes ]]; then flags="$flags GATES=yes"; fi
log=build/more_b.log
if ! tools/box.sh "cd test && export $flags && timeout ${LIMIT:-600} make -j1 SIM=verilator COCOTB_TEST_MODULES=more_b ${name:+COCOTB_TEST_FILTER=$name}" >"$log" 2>&1; then
    tail -45 "$log"
    exit 1
fi
grep -E 'INFO +cocotb.tb|TESTS=' "$log"
grep -q 'PASS=[1-9].*FAIL=0' "$log"
if [[ ${TAPES:-no} == yes && "$name" != arinc429 && "$name" != mil1553 ]]; then
    docker run --rm --network none -v "$PWD":/w:ro -w /w letterpress-sigrok python3 test/outside.py test/tapes/more_b
fi
