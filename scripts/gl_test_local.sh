#!/usr/bin/env bash
# Gate-level test of the locally hardened netlist (after scripts/harden_local.sh).
# Runs test/test.py on runs/wokwi/final/nl/*.nl.v with the IHP cell models, like Tiny
# Tapeout's gl_test CI job. Needs Icarus Verilog 13 (scripts/setup_wsl.sh installs it).
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$HOME/pe_harden"
iverilog -V 2>/dev/null | grep -q "version 13" || { echo "need Icarus Verilog 13: bash scripts/setup_wsl.sh"; exit 1; }
source "$HOME/venvs/tt/bin/activate"
export PDK=ihp-sg13cmos5l
# the PDK version the layout was built with: LibreLane 3.1.0.dev8 uses e73adb40 (dev4 used 89d42ee6)
PDK_VERSION="${PDK_VERSION:-e73adb4045731ddec21634146d536380057f6a26}"
export PDK_ROOT="$HOME/ttsetup/pdk/ciel/ihp-sg13/versions/$PDK_VERSION"
[ -d "$PDK_ROOT/$PDK" ] || { echo "PDK $PDK_VERSION not found under ~/ttsetup/pdk (run the layout build first)"; exit 1; }
# use the latest tests and software from the project folder (the hardened netlist is fixed)
rsync -a --exclude sim_build --exclude results.xml --exclude gate_level_netlist.v \
      --exclude '__pycache__' "$SRC/test/" "$WORK/test/"
rsync -a --exclude '__pycache__' "$SRC/sw/" "$WORK/sw/"
cd "$WORK/test"
cp "$WORK/runs/wokwi/final/nl/tt_um_melvi_n_10_protoemu.nl.v" gate_level_netlist.v
rm -rf sim_build results.xml
make -B GATES=yes 2>&1 | tee gl_test.log | grep -E "\*\* test\.|TESTS="
cp gl_test.log "$SRC/"
python -m cocotb_tools.check_results results.xml
