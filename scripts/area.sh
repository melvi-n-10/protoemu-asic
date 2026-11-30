#!/usr/bin/env bash
# Quick generic-cell count with Yosys. Rough guide only: the real number comes
# from the GitHub gds workflow. Budget: ~32K cells for 8x4 tiles.
# Usage: bash scripts/area.sh
set -euo pipefail
cd "$(dirname "$0")/.."
TOP=$(grep -oP 'top_module:\s*"\K[^"]+' info.yaml)
SRCS=$(grep -oP '^\s*-\s*"\K[^"]+\.s?v' info.yaml | sed 's#^#src/#' | tr '\n' ' ')
yosys -q -p "read_verilog -sv $SRCS; synth -flatten -top $TOP; tee -o /dev/stdout stat" | grep -E 'Number of cells|[$]_'
