#!/usr/bin/env bash
# Copy a signed-off local layout into the repo for Tiny Tapeout's custom GDS submission.
# The design takes longer than GitHub Actions' 6 h limit, so it is hardened locally
# (scripts/harden_local.sh) and the results are committed; .github/workflows/gds.yaml then
# runs the custom_gds action, the precheck and the gate-level test on GitHub.
# Usage: bash scripts/stage_submission.sh [final_dir]   (default: ~/signoff_2026-12-05_final)
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
FINAL="${1:-$HOME/signoff_2026-12-05_final}"
TOP=tt_um_melvi_n_10_protoemu
for f in "gds/$TOP.gds" "lef/$TOP.lef" "nl/$TOP.nl.v" metrics.csv; do
  [ -f "$FINAL/$f" ] || { echo "missing $FINAL/$f"; exit 1; }
done
if grep -q IOPad "$FINAL/nl/$TOP.nl.v"; then echo "netlist contains pad cells: wrong run?"; exit 1; fi
mkdir -p "$SRC/gds" "$SRC/lef" "$SRC/netlist"
cp "$FINAL/gds/$TOP.gds"  "$SRC/gds/"
cp "$FINAL/lef/$TOP.lef"  "$SRC/lef/"
cp "$FINAL/nl/$TOP.nl.v"  "$SRC/netlist/"
cp "$FINAL/metrics.csv"   "$SRC/gds/metrics.csv"
echo "from: $FINAL" > "$SRC/gds/SOURCE.txt"
grep -E "^(timing__setup__ws|timing__hold__ws|route__drc_errors|design__max_slew_violation__count|design__max_cap_violation__count|design__instance__utilization)," \
     "$FINAL/metrics.csv" >> "$SRC/gds/SOURCE.txt" || true
ls -la "$SRC/gds" "$SRC/lef" "$SRC/netlist"
cat "$SRC/gds/SOURCE.txt"
