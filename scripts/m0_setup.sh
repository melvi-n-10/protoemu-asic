#!/usr/bin/env bash
# One-shot M0 setup: template files, tools, tests, GitHub repo + first push.
# Run from Ubuntu (WSL):
#   bash /mnt/c/Users/HP/Desktop/claude/jane_street/scripts/m0_setup.sh
set -euo pipefail

REPO_DIR=/mnt/c/Users/HP/Desktop/claude/jane_street
REPO_NAME=protoemu-asic
cd "$REPO_DIR"

echo "==> 1/5 Copying template files (.github, .vscode, .devcontainer, test/Makefile)"
rm -rf /tmp/tmpl
git clone --depth 1 https://github.com/TinyTapeout/ttihp-verilog-template /tmp/tmpl
cp -rn /tmp/tmpl/.github /tmp/tmpl/.vscode /tmp/tmpl/.devcontainer .
cp -n /tmp/tmpl/test/Makefile test/

echo "==> 2/5 Installing tools (sudo will ask for your Ubuntu password)"
sudo apt-get update
sudo apt-get install -y git make python3-venv python3-pip iverilog gtkwave gh
# cocotb 2.0.1 (pinned by the template) supports Python <= 3.13, and newer Ubuntu
# ships 3.14. uv provides a private Python 3.11, the same version GitHub CI uses.
if ! command -v uv >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
# uv only fetches Python 3.11; packages go in with plain pip (uv's fast file
# copy can fail on WSL with "Cannot allocate memory").
if [ ! -x "$HOME/venvs/tt/bin/pip" ] || ! "$HOME/venvs/tt/bin/python" -c 'import sys; sys.exit(sys.version_info >= (3,14))'; then
  rm -rf "$HOME/venvs/tt"
  "$UV" venv --seed --python 3.11 "$HOME/venvs/tt"
fi
"$HOME/venvs/tt/bin/pip" install -q -r test/requirements.txt

echo "==> 3/5 Running RTL tests"
source "$HOME/venvs/tt/bin/activate"
( cd test && make -B >/dev/null 2>&1 || true
  python -m cocotb_tools.check_results results.xml )
echo "Tests passed."

echo "==> 4/5 GitHub login"
if ! gh auth status >/dev/null 2>&1; then
  echo "Choose: GitHub.com -> HTTPS -> Yes -> Login with a web browser"
  gh auth login
fi
if [ -z "$(git config --global user.email || true)" ]; then
  read -rp "Email address on your GitHub account: " GHEMAIL
  git config --global user.name "Melvin Biju"
  git config --global user.email "$GHEMAIL"
fi
git config --global --add safe.directory "$REPO_DIR"

echo "==> 5/5 Creating private repo and pushing"
if [ ! -d .git ]; then git init -b main; fi
git add .
git commit -m "M0: template flow with placeholder counter, 8x4 tiles" || echo "(nothing new to commit)"
if ! git remote get-url origin >/dev/null 2>&1; then
  gh repo create "$REPO_NAME" --private --source=. --push
else
  git push -u origin main
fi

echo
echo "Done. Watch the builds at: https://github.com/$(gh api user -q .login)/$REPO_NAME/actions"
