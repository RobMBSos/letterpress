#!/bin/bash
# Runs the proofs of this folder with the open tools of the design image.
#   fv/run.sh            all of them
#   fv/run.sh voice      one of them
cd "$(dirname "$0")/.." && mkdir -p build/fv
python3 fv/inside.py || exit 1
for job in ${*:-hear voice core}; do
  tools/box.sh "cd fv && timeout ${LIMIT:-3000} sby -f --prefix ../build/fv/$job $job.sby 2>&1" > "build/fv/$job.log"
  # rc=0 means as expected: "early" and "broken" have to fail
  sed -nE "s/^.*build.fv.([a-z0-9_]+)\] DONE \((.*), rc=0\)/  \1: \2, as expected/p; s/^.*build.fv.([a-z0-9_]+)\] DONE \((.*), rc=[1-9].*/  \1: \2, WRONG/p" "build/fv/$job.log"
  grep -q "rc=[1-9]" "build/fv/$job.log" && bad=1
done
exit ${bad:-0}
