#!/usr/bin/env bash
# Run the Tiny Tapeout RTL -> GDS flow on this machine (no 6 h limit, all CPU threads).
# Follows https://tinytapeout.com/guides/local-hardening for IHP SG13CMOS5L.
# Usage (WSL Ubuntu with Docker Engine: sudo apt install docker.io; see docs or README):
#   bash scripts/harden_local.sh
# Works on a copy in ~/pe_harden (the Linux filesystem is much faster than /mnt/c),
# then copies the log and a summary back into this folder.
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$HOME/pe_harden"
# LibreLane version used by Tiny Tapeout's ttihp27a GDS action (it picks IHP PDK e73adb40)
export PDK_ROOT="$HOME/ttsetup/pdk" PDK=ihp-sg13cmos5l LIBRELANE_TAG=3.1.0.dev8

command -v docker >/dev/null || { echo "docker not found: sudo apt install -y docker.io && sudo usermod -aG docker \$USER, then reopen Ubuntu."; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker daemon not reachable: sudo systemctl start docker (or sudo service docker start); if 'permission denied', reopen Ubuntu after usermod."; exit 1; }

echo "==> copying project to $WORK"
mkdir -p "$WORK"
rsync -a --delete --exclude runs --exclude tt --exclude 'gds_log*.txt' --exclude harden.log "$SRC/" "$WORK/"
cd "$WORK"
[ -d "$HOME/ttsetup/tt" ] || git clone -q https://github.com/TinyTapeout/tt-support-tools "$HOME/ttsetup/tt"
git -C "$HOME/ttsetup/tt" pull -q || true
ln -sfn "$HOME/ttsetup/tt" tt

echo "==> python env for the flow (separate from the test env)"
if [ ! -x "$HOME/ttsetup/venv/bin/pip" ]; then
  UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
  "$UV" venv --seed --python 3.12 "$HOME/ttsetup/venv"
fi
source "$HOME/ttsetup/venv/bin/activate"
pip install -q -r tt/requirements.txt "librelane==$LIBRELANE_TAG"

echo "==> hardening (this takes a while; progress below)"
./tt/tt_tool.py --pdk "$PDK" --create-user-config
start=$(date +%s)
set +e
./tt/tt_tool.py --pdk "$PDK" --harden 2>&1 | tee harden.log
rc=${PIPESTATUS[0]}
set -e
mins=$(( ($(date +%s) - start) / 60 ))

{
  echo "harden exit code: $rc   runtime: ${mins} min   $(date)"
  echo "--- stages (start times) ---"
  grep -E "^─+ .* ─+$|━━ .* ━━" harden.log | head -80 || true
  echo "--- placement / utilization ---"
  grep -hE "GPL-0019|IFP-0104|Placement target density" harden.log | head -5 || true
  echo "--- global routing congestion ---"
  grep -hA12 "Final congestion report" harden.log | tail -12 || true
  echo "--- detailed routing ---"
  grep -hE "DRT-0199|Number of violations" harden.log | tail -8 || true
  echo "--- warnings ---"
  ./tt/tt_tool.py --pdk "$PDK" --print-warnings 2>&1 | tail -30 || true
  echo "--- metrics ---"
  f=$(ls -t runs/wokwi/final/metrics.csv 2>/dev/null | head -1); [ -n "$f" ] && grep -E "timing__setup__ws|timing__hold__ws|route__drc_errors|design__instance__utilization|design__instance__count|antenna" "$f" || echo "(no final metrics: flow did not finish)"
} > harden_summary.txt 2>&1
cp harden.log harden_summary.txt "$SRC/"
echo "==> done in ${mins} min (exit $rc). Summary: $SRC/harden_summary.txt"
