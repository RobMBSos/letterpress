#!/bin/bash
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
# UART, SPI controller and I2C controller at once, bench_together.py. One part after the other, each with its own verdict.
#
#   test/core_round/bench_together.sh                     all parts on the RTL. SEED="any words" changes all contents
#   test/core_round/bench_together.sh tape change         only these parts
#   PAIR=two test/core_round/bench_together.sh            the host waits between the two words for the UART sender, see together_verdict.md
#   PAIR=order test/core_round/bench_together.sh          for correction 2 of the UART: the order is in data memory
#   test/core_round/bench_together.sh gates               the short run on test/gate_level_netlist.v, with Icarus
cd "$(dirname "$0")/../.." || exit 1
root=build/core_bench/together bad=0
mkdir -p $root && echo "${PAIR:-one}" > $root/pair          # bench.sh hands on only its own settings
for part in ${*:-tape mixed change edges rates limit slow_host plain order_phase late_word pair pair_at}; do
  log=$root/${SEED:-letterpress}_$part${PAIR:+_pair_$PAIR}.txt && log=${log// /_}
  echo "== $part, seed ${SEED:-letterpress}"
  case $part in
    tape) TAPES=yes test/core_round/bench.sh together "together_tape.*" ;;
    gates) GATES=yes test/core_round/bench.sh together "together_gates.*" ;;
    *) test/core_round/bench.sh together "together_$part/.*" ;;
  esac > "$log" 2>&1 || bad=1
  if [ "$part" = tape ]; then
    docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 test/core_round/bench_together_sigrok.py test/tapes/60000000 >> "$log" 2>&1 || bad=1
  fi
  cat "$log"
done
exit $bad
