#!/bin/bash
# The official Tiny Tapeout precheck on the result of a layout. Argument: run name.
cd "$(dirname "$0")/.." || exit 1
tag=$1; out=build/precheck_$tag; top=tt_um_letterpress
pdk=$(cd deps/pdk/ciel/ihp-sg13/versions && ls -d */ | head -1)
mkdir -p "$out" build/precheck_python
cp "runs/$tag/final/gds/$top.gds" "runs/$tag/final/lef/$top.lef" info.yaml "$out/" && cp "runs/$tag/final/pnl/$top.pnl.v" "$out/$top.v" || exit 1
docker run --rm -v "$PWD":/w -w /w/deps/tt-support-tools/precheck --entrypoint /bin/bash hpretl/iic-osic-tools:2026.11 -lc "
  export PATH=/foss/tools/bin:\$PATH PYTHONPATH=/w/build/precheck_python PDK_ROOT=/w/deps/pdk/ciel/ihp-sg13/versions/${pdk%/} PDK=ihp-sg13cmos5l
  [ -d /w/build/precheck_python/gdstk ] || python3 -m pip install -q --break-system-packages --target /w/build/precheck_python gdstk==0.9.52 'klayout>=0.30.8,<0.31.0' pyyaml==6.0.1 yowasp-yosys==0.63.0.0.post1107
  python3 precheck.py --gds /w/$out/$top.gds --tech ihp-sg13cmos5l" > "build/precheck_$tag.log" 2>&1
status=$?
cp deps/tt-support-tools/precheck/reports/*.* "$out/" 2>/dev/null
tail -30 "build/precheck_$tag.log"
exit $status
