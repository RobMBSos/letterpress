#!/bin/bash
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
# Separate host guarantees added after the original I2C verdict.
set -eu
cd "$(dirname "$0")/../.."
export CORE_SEED=${CORE_SEED:-core-1} I2C_KHZ=${I2C_KHZ:-400}
kind=boundary
if [ "${WINNER:-no}" = yes ]; then kind=winner; fi
dir=build/i2c-${LABEL:-$CORE_SEED-$I2C_KHZ}-$kind
mkdir -p "$dir"
: > "$dir/pins.jsonl"
status=0
docker run --rm -v "$PWD":/w -w /w/test -e CORE_SEED -e I2C_KHZ -e MODULE="core_round.i2c_$kind" \
  -e COCOTB_RESULTS_FILE="/w/$dir/results.xml" -e I2C_TAPES="/w/$dir/pins.jsonl" \
  --entrypoint /bin/bash hpretl/iic-osic-tools:2026.11 -lc '
    export PATH=/foss/tools/bin:$PATH
    timeout 120 make -j1 SIM=verilator COCOTB_RESULTS_FILE="$COCOTB_RESULTS_FILE" \
      COCOTB_TEST_MODULES="$MODULE"
  ' > "$dir/sim.log" 2>&1 || status=$?
grep -E 'TESTS=|FAIL |AssertionError|Wrong:|^I2C|expected .*got' "$dir/sim.log" || tail -20 "$dir/sim.log"
if [ -s "$dir/pins.jsonl" ]; then
  docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 test/core_round/read_i2c.py \
    "$dir/pins.jsonl" > "$dir/sigrok.log" 2>&1 || status=1
  cat "$dir/sigrok.log"
else
  echo "No complete transactions recorded"
  status=1
fi
exit "$status"
