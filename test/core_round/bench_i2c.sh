#!/bin/bash
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
# Run from the repository root. Override CORE_SEED, I2C_KHZ or FILTER to repeat.
# BROKEN=yes expects controller and target failures. GATES=yes selects smoke only.
# RIVAL=yes selects the extra shared-address arbitration tests.
set -eu
cd "$(dirname "$0")/../.."
export CORE_SEED=${CORE_SEED:-core-1} I2C_KHZ=${I2C_KHZ:-400}
export BROKEN=${BROKEN:-no} GATES=${GATES:-no} SHORT=${SHORT:-no}
export FILTER=${FILTER:-} LABEL=${LABEL:-$CORE_SEED-$I2C_KHZ-$BROKEN-$GATES}
export MODULE=core_round.bench_i2c
if [ "${RIVAL:-no}" = yes ]; then
  MODULE=core_round.i2c_rival
  LABEL=$LABEL-rival
fi
dir=build/i2c-$LABEL
mkdir -p "$dir"
: > "$dir/pins.jsonl"
status=0
docker run --rm -v "$PWD":/w -w /w/test -e CORE_SEED -e I2C_KHZ -e BROKEN -e GATES \
  -e SHORT -e FILTER -e MODULE -e COCOTB_RESULTS_FILE="/w/$dir/results.xml" -e I2C_TAPES="/w/$dir/pins.jsonl" --entrypoint /bin/bash \
  hpretl/iic-osic-tools:2026.11 -lc '
    export PATH=/foss/tools/bin:$PATH PDK=ihp-sg13cmos5l PDK_ROOT=/foss/pdks
    sim=verilator
    limit=480
    if [ "$GATES" = yes ]; then sim=icarus; limit=3450; fi
    # Make embeds the filter in a shell command. Keep a regex alternation literal.
    printf -v pattern %q "$FILTER"
    timeout "$limit" make -j1 SIM="$sim" COCOTB_RESULTS_FILE="$COCOTB_RESULTS_FILE" COCOTB_TEST_MODULES="$MODULE" \
      COCOTB_TEST_FILTER="$pattern"
  ' > "$dir/sim.log" 2>&1 || status=$?
grep -E 'TESTS=|FAIL |AssertionError|Wrong:|^I2C|^periods|^write and|^combined|^target |^stretch|^held|^SCL|^arb |^mail-|^only own|^128 |^NACK|^loss SCL|^both lines|^IRQ|^Standard stretched|LOST expected' "$dir/sim.log" || tail -20 "$dir/sim.log"
if [ -s "$dir/pins.jsonl" ]; then
  docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 test/core_round/read_i2c.py \
    "$dir/pins.jsonl" > "$dir/sigrok.log" 2>&1 || status=1
  cat "$dir/sigrok.log"
else
  echo "No complete transactions recorded"
  status=1
fi
exit "$status"
