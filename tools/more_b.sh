#!/bin/bash
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
# Verilator RTL or GATES=yes for Icarus with test/gate_level_netlist.v.
# Gates shorten ARINC at 12500, DALI and Modbus at 19200. SHORT=no restores
# the long cases. SHORT=yes runs the same short cases on RTL.
# SEED=text SEEDS=5 TAPES=yes tools/more_b.sh [name]
# BREAK=yes deliberately damages the chosen alphabet. Expect a failed test.
set -eu
cd "$(dirname "$0")/.."
mkdir -p build
w=/w; [[ ${BOX:-} == none ]] && w=$PWD          # where box.sh has this folder
name=${1:-}
[[ "$name" =~ ^[a-z0-9_]*$ && ${SEEDS:-1} =~ ^[1-9][0-9]*$ ]] || exit 2
seed=$(printf %s "${SEED:-letterpress}" | base64 | tr -d '\n')
flags="SEED64=$seed SEEDS=${SEEDS:-1}"
if [[ ${FULL:-no} == yes ]]; then flags="$flags FULL=yes"; fi
if [[ ${BREAK:-no} == yes ]]; then flags="$flags BREAK=yes"; fi
if [[ ${TAPES:-no} == yes ]]; then flags="$flags TAPES=yes"; fi
sim=verilator
limit=${LIMIT:-600}
log=build/more_b.log
if [[ ${GATES:-no} == yes ]]; then
    [[ -s test/gate_level_netlist.v ]] || { echo "Missing test/gate_level_netlist.v" >&2; exit 1; }
    root="build/more_b_gates/${name:-all}"
    mkdir -p "$root"
    log="$root/gate.log"
    sim="icarus SIM_BUILD=$w/$root COCOTB_RESULTS_FILE=$w/$root/results.xml"
    flags="$flags GATES=yes"
    limit=${LIMIT:-43200}
fi
if [[ -n ${SHORT:-} ]]; then
    [[ $SHORT == yes || $SHORT == no ]] || exit 2
    flags="$flags SHORT=$SHORT"
fi
if ! tools/box.sh "cd test && export $flags && timeout $limit make -j1 SIM=$sim COCOTB_TEST_MODULES=more_b ${name:+COCOTB_TEST_FILTER=$name}" >"$log" 2>&1; then
    tail -45 "$log"
    exit 1
fi
grep -E 'INFO +cocotb.tb|TESTS=' "$log"
grep -q 'PASS=[1-9].*FAIL=0' "$log"
if [[ ${TAPES:-no} == yes && "$name" != arinc429 && "$name" != mil1553 ]]; then
    sigrok="docker run --rm --network none -v $PWD:/w:ro -w /w letterpress-sigrok"
    [[ ${BOX:-} == none ]] && sigrok=
    $sigrok python3 test/outside.py test/tapes/more_b
fi
