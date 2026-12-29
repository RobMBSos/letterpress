#!/bin/bash
# Runs a command inside the open chip design image, with this repository at /w.
# BOX=none runs it here, without Docker, with the tools that are installed. The CI does that.
here=$(cd "$(dirname "$0")/.." && pwd)
[ "$BOX" = none ] && cd "$here" && exec bash -c "$*"
exec docker run --rm -v "$here":/w -w /w --entrypoint /bin/bash hpretl/iic-osic-tools:2026.11 \
  -lc "export PATH=/foss/tools/bin:\$PATH PDK=ihp-sg13cmos5l PDKPATH=/foss/pdks/ihp-sg13cmos5l STD_CELL_LIBRARY=sg13cmos5l_stdcell; $*"
