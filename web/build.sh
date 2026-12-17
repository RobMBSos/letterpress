#!/bin/bash
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
# Turns src/ into WebAssembly and puts it, with the programs, into one page: docs/play.html.
# It needs Docker only. The second image is the official one of Emscripten.
set -e
cd "$(dirname "$0")/.." && mkdir -p build/web
tools/box.sh 'cd build/web && rm -rf v include && verilator --cc --no-timing -O3 -Wno-fatal -Wno-lint -Wno-STMTDLY \
  -DFUNCTIONAL -DSIM --x-initial fast --x-assign fast --top-module tt_um_letterpress --prefix Vchip --Mdir v \
  ../../web/look.vlt ../../test/sram_model/*.v ../../src/{project,host,core,voice,hear,memory}.sv \
  && cp -r $(verilator --getenv VERILATOR_ROOT)/include . && python3 ../../web/programs.py > programs.json' > build/web/log.txt 2>&1 \
  || { cat build/web/log.txt; exit 1; }
image=emscripten/emsdk:4.0.22 && [ "$(uname -m)" = arm64 ] && image=$image-arm64
docker run --rm -u "$(id -u)" -v "$PWD":/w -w /w/build/web $image \
  bash -c 'em++ -O3 -std=c++20 -include cstdint -fno-exceptions -DVL_IGNORE_UNKNOWN_ARCH -Iinclude -Iinclude/vltstd -Iv \
  ../../web/board.cpp v/*.cpp include/verilated.cpp include/verilated_threads.cpp \
  -sSTANDALONE_WASM --no-entry -sINITIAL_MEMORY=16MB -sALLOW_MEMORY_GROWTH=0 -sSTACK_SIZE=1MB -o chip.wasm'
python3 web/page.py
ls -l docs/play.html build/web/chip.wasm | awk '{print $5, $9}'
