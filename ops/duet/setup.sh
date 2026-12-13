#!/usr/bin/env bash
# One-time setup for a fresh session (about 2 minutes). Run after cloning:
#   git clone -q https://github.com/dstrunin/fed-chirp.git /tmp/fc-run/repo
#   bash /tmp/fc-run/repo/ops/duet/setup.sh
# Installs the Python packages from PyPI and Playwright's Chromium from
# Playwright's download site, both into /tmp/fc-run. Nothing outside it.
set -euo pipefail
source "$(dirname "$0")/env.sh"
python3 -m venv "$FC_VENV"
"$FC_VENV/bin/pip" install -q --upgrade pip
"$FC_VENV/bin/pip" install -q -e "$FC_REPO[dev]"
# Full Chromium (St. Louis needs it, not just the headless shell).
# Its first download mirror is refused here and prints a long error before it
# falls back to the next one, so keep its output in a log and show it only
# if the install really failed.
if ! "$FC_VENV/bin/playwright" install chromium >"$FC_RUN/playwright-install.log" 2>&1; then
  tail -20 "$FC_RUN/playwright-install.log"; echo "Chromium install failed" >&2; exit 1
fi
mkdir -p "$FED_CHIRP_QUEUE_DIR/answers" "$FED_CHIRP_QUEUE_DIR/pending"
"$FC_VENV/bin/python" -c "import fed_chirp, playwright, yfinance, feedparser; print('setup ok')"
ls "$PLAYWRIGHT_BROWSERS_PATH"
