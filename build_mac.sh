#!/bin/bash
# Builds dist/RangeTrigger.app on macOS.
set -e
cd "$(dirname "$0")"
python3 -m venv .buildenv
source .buildenv/bin/activate
python -m pip install --upgrade pip >/dev/null
python -m pip install -r requirements.txt
nicegui-pack --windowed --name RangeTrigger levels_desk_app.py
echo "Done: $(pwd)/dist/RangeTrigger.app"
