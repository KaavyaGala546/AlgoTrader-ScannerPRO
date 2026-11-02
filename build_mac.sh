#!/bin/bash
# Builds dist/RangeScanner.app on macOS.
set -e
cd "$(dirname "$0")"
python3 -m venv .buildenv
source .buildenv/bin/activate
python -m pip install --upgrade pip >/dev/null
python -m pip install -r requirements.txt
nicegui-pack --windowed --name RangeScanner levels_desk_app.py
echo "Done: $(pwd)/dist/RangeScanner.app"
