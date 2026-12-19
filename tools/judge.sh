#!/bin/bash
# Lets decoders that are not ours judge the wires of the chip. It runs the tests with the tapes on,
# then gives every tape to the sigrok decoders (test/outside.py). Arguments: as for tools/test.sh.
cd "$(dirname "$0")/.." || exit 1
rm -rf test/tapes
tools/test.sh "${1:-}" TAPES=yes "${@:2}" | grep -E "TESTS=|FAIL|Error" | tail -3
docker image inspect letterpress-sigrok > /dev/null 2>&1 || docker build -q -t letterpress-sigrok -f tools/sigrok.Dockerfile tools
docker run --rm -v "$PWD":/w -w /w letterpress-sigrok python3 test/outside.py
