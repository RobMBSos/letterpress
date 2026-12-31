#!/bin/bash
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
# Run from the repository root. BROKEN=yes expects CRC16 failures in both roles.
# SHORT=yes or GATES=yes selects one control read per role with a brief device reset.
# MARGINS=yes samples peer clock tolerance in a separate run.
set -eu
cd "$(dirname "$0")/../.."
export CORE_SEED=${CORE_SEED:-core-1} BROKEN=${BROKEN:-no}
export GATES=${GATES:-no} SHORT=${SHORT:-no} FILTER=${FILTER:-}
export MARGINS=${MARGINS:-no}
export LABEL=${LABEL:-$CORE_SEED-$BROKEN-$GATES-$SHORT}
export MODULE=core_round.usb_device_checks,core_round.usb_host_checks
if [ "$MARGINS" = yes ]; then
  export MODULE=core_round.usb_margins
  LABEL=$LABEL-margins
fi
dir=build/usb-$LABEL
mkdir -p "$dir"
: > "$dir/pins.jsonl"
status=0
docker run --rm -v "$PWD":/w -w /w/test -e CORE_SEED -e BROKEN -e GATES \
  -e SHORT -e FILTER -e MODULE -e COCOTB_RESULTS_FILE="/w/$dir/results.xml" -e USB_TAPES="/w/$dir/pins.jsonl" --entrypoint /bin/bash \
  hpretl/iic-osic-tools:2026.11 -lc '
    export PATH=/foss/tools/bin:$PATH PDK=ihp-sg13cmos5l PDK_ROOT=/foss/pdks
    sim=verilator
    limit=2700
    if [ "$GATES" = yes ]; then sim=icarus; limit=3450; fi
    # Make embeds the filter in a shell command. Keep a regex alternation literal.
    printf -v pattern %q "$FILTER"
    timeout "$limit" make -j1 SIM="$sim" COCOTB_RESULTS_FILE="$COCOTB_RESULTS_FILE" COCOTB_TEST_MODULES="$MODULE" \
      COCOTB_TEST_FILTER="$pattern"
  ' > "$dir/sim.log" 2>&1 || status=$?
grep -E 'TESTS=|FAIL |AssertionError|Wrong:|^USB' "$dir/sim.log" || tail -20 "$dir/sim.log"
if [ -s "$dir/pins.jsonl" ]; then
  docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 test/core_round/read_usb.py \
    "$dir/pins.jsonl" > "$dir/sigrok.log" 2>&1 || status=1
  cat "$dir/sigrok.log"
else
  echo "No complete transactions recorded"
  status=1
fi
exit "$status"
