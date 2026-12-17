#!/bin/bash
# Full layout with the official tools. Arguments: run name, then optional KEY=JSON overrides.
# The frame and the settings added here are the ones tt-support-tools adds for an 8x4 project.
cd "$(dirname "$0")/.." && mkdir -p build runs
tag=$1; shift
cp deps/tt-support-tools/tech/ihp-sg13cmos5l/def/tt_block_8x4_pgvdd.def build/
python3 - "$tag" "$@" <<'P'
import json, re, sys
config = json.load(open("src/config.json"))
files = re.findall(r'- "(\S+)"', open("info.yaml").read())
config.update(
    DESIGN_NAME="tt_um_letterpress", VERILOG_FILES=[f"dir::src/{f}" for f in files],
    DIE_AREA=[0, 0, 1724.16, 710.64], FP_DEF_TEMPLATE="dir::build/tt_block_8x4_pgvdd.def",
    VDD_PIN="VPWR", GND_PIN="VGND", RT_MAX_LAYER="Metal4", PDN_CFG="dir::src/pdn_cfg.tcl",
)
for item in sys.argv[2:]:
    key, value = item.split("=", 1)
    config[key] = json.loads(value)
json.dump(config, open(f"build/config_{sys.argv[1]}.json", "w"), indent=2)
P
cp "build/config_$tag.json" "config_$tag.json"
# The exact tool version of the official Tiny Tapeout action; the process kit it names is fetched once into deps/pdk.
mkdir -p deps/pdk
docker run --rm -v "$PWD":/w -w /w -e HOME=/tmp -e PDK_ROOT=/w/deps/pdk ghcr.io/librelane/librelane:3.1.0rc1 \
  sh -c 'PATH=/w/tools/bin:$PATH exec python3 -m librelane --pdk ihp-sg13cmos5l --run-tag '"$tag"' --overwrite --hide-progress-bar config_'"$tag"'.json' > "build/harden_$tag.log" 2>&1
status=$?
mv "config_$tag.json" build/
tail -5 "build/harden_$tag.log"
exit $status
