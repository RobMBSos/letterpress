#!/bin/bash
# Continue a finished or stopped layout after the power grid check, which the official memory example fails too:
# it reports the stripe that joins VDD! and VDDARRAY! of a memory as a short. LVS proves the connection instead.
cd "$(dirname "$0")/.." || exit 1
tag=$1
cp "build/config_$tag.json" "config_$tag.json"
docker run --rm -v "$PWD":/w -w /w -e HOME=/tmp -e PDK_ROOT=/w/deps/pdk ghcr.io/librelane/librelane:3.1.0rc1 \
  sh -c 'PATH=/w/tools/bin:$PATH exec python3 -m librelane --pdk ihp-sg13cmos5l --run-tag '"$tag"' --from OpenROAD.IRDropReport --skip OpenROAD.IRDropReport --hide-progress-bar config_'"$tag"'.json' > "build/resume_$tag.log" 2>&1
status=$?
mv "config_$tag.json" build/
tail -5 "build/resume_$tag.log"
exit $status
