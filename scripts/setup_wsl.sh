#!/usr/bin/env bash
# One-time setup of the open-source toolchain inside WSL2 (Ubuntu).
# Usage (from the repo root, in WSL):  bash scripts/setup_wsl.sh
set -euo pipefail

sudo apt-get update
sudo apt-get install -y git make python3-venv python3-pip gtkwave wget
# Icarus Verilog 13 (the build Tiny Tapeout's CI uses). Icarus 12 from Ubuntu cannot simulate
# the IHP cell models: their flip-flops use timing-check delayed signals, so every flop stays X.
if ! iverilog -V 2>/dev/null | grep -q "version 13"; then
  wget -q -O /tmp/iverilog13.deb https://github.com/TinyTapeout/iverilog/releases/download/v13.0/iverilog_13.0-1_amd64.deb
  sudo apt-get install -y /tmp/iverilog13.deb
fi

# Python env for cocotb tests (kept outside the Windows drive for speed)
# cocotb 2.0.1 supports Python <= 3.13; uv provides Python 3.11 (same as GitHub CI)
command -v uv >/dev/null 2>&1 || curl -LsSf https://astral.sh/uv/install.sh | sh
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
rm -rf "$HOME/venvs/tt"
"$UV" venv --seed --python 3.11 "$HOME/venvs/tt"
"$HOME/venvs/tt/bin/pip" install -r test/requirements.txt   # plain pip: uv's copy can fail on WSL

cat <<'MSG'

Done. Next steps:
  1. Activate the env in every new shell:   source ~/venvs/tt/bin/activate
  2. Install OSS CAD Suite (Yosys, Verilator, SymbiYosys):
       download the latest linux-x64 .tgz from
       https://github.com/YosysHQ/oss-cad-suite-build/releases
       tar -xzf oss-cad-suite-linux-x64-*.tgz -C ~
       echo 'export PATH="$PATH:$HOME/oss-cad-suite/bin"' >> ~/.bashrc
  3. Run the tests:   cd test && make -B
MSG
