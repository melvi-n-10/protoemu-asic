#!/usr/bin/env bash
# Copy the logs of a failed global-placement step out of ~/pe_harden into this folder (diag/).
SRC="$(cd "$(dirname "$0")/.." && pwd)"; RUN="$HOME/pe_harden/runs/wokwi"; OUT="$SRC/diag"
mkdir -p "$OUT"
ls "$RUN" > "$OUT/steps.txt"
gpl=$(ls -d "$RUN"/*-openroad-globalplacement 2>/dev/null | grep -v skipio | tail -1)
echo "gpl step: $gpl" | tee "$OUT/info.txt"
cp "$gpl"/*.log "$OUT/" 2>/dev/null
cp "$gpl"/config.json "$OUT/gpl_config.json" 2>/dev/null
skip=$(ls -d "$RUN"/*globalplacementskipio* 2>/dev/null | tail -1); cp "$skip"/*.log "$OUT/" 2>/dev/null
syn=$(ls -d "$RUN"/*-yosys-synthesis 2>/dev/null | tail -1)
nl=$(ls "$syn"/*.nl.v 2>/dev/null | head -1)
{ echo "synth netlist: $nl"; grep -n -B2 -A8 " _32314_ " "$nl"; } >> "$OUT/info.txt" 2>&1
grep -h "Chip area\|Number of cells" "$syn"/*.log 2>/dev/null | tail -3 >> "$OUT/info.txt"
docker images | grep -i librelane >> "$OUT/info.txt" 2>&1
echo "copied to $OUT:"; ls -la "$OUT"
