#!/usr/bin/env bash
# Starts Backup Drop from the terminal (handy while developing). First run creates the Python environment.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ ! -x .venv/bin/python ]]; then
  PY="$(command -v /opt/homebrew/bin/python3 || command -v python3)"
  "$PY" -m venv .venv
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/python -m pip install -r requirements.txt
fi
exec .venv/bin/python -I app/main.py
