#!/bin/bash
# The check that a visitor can run in less than a minute. It needs Node 18 or later and Python 3.9
# or later, and nothing else: no Docker, no simulator, no network. The chip is the Verilog of src/ as
# docs/play.html holds it (web/build.sh makes that page).
#
#   tools/five.sh            a seed from the clock
#   tools/five.sh 4          the same run as anybody else who says 4
#
# From the seed it draws an alphabet that nobody chose, lets the chip say bytes with it and hear
# itself on clean wires and on damaged ones, sends one frame of 10BASE-T, and records every pin at
# every clock. Then the model gets the same pins and the report says where the two differ. The pins
# stay in build/five/<seed>, so python3 model/replay.py build/five/<seed> clean runs one of them again.
cd "$(dirname "$0")/.." || exit 1
seed="${1:-$(date +%s)}"
folder="build/five/$seed"
python3 -B tools/frame.py make "$seed" "$folder" || exit 1
node web/five.mjs "$seed" "$folder" > /dev/null || exit 1
python3 -B tools/five.py "$folder"
