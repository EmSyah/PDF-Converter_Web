#!/usr/bin/env bash
# Local PDF Studio - start on macOS / Linux
set -e
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install --quiet --upgrade -r requirements-local.txt
exec .venv/bin/python app.py "$@"
