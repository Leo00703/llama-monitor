#!/usr/bin/env bash
# llama-monitor macOS menu bar app build (#203).
#
# PyInstaller on macOS with --windowed produces a .app bundle; the tray uses
# pystray's Cocoa backend (pyobjc-framework-Cocoa, darwin-marker dep in
# requirements-tray.txt). The macOS twin of build_exe.bat — keep the data
# files and hidden imports in sync between the two.
set -euo pipefail
cd "$(dirname "$0")"

PYTHON=${PYTHON:-python3}
if [ ! -d .venv ]; then
  echo "Creating .venv ..."
  "$PYTHON" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

python -m pip install --upgrade pip
pip install -r requirements.txt -r requirements-tray.txt

echo "Running smoke test ..."
python tray.py --smoke

echo "Writing build info ..."
python -c "import json,subprocess,datetime;r=subprocess.run(['git','rev-parse','--short=9','HEAD'],capture_output=True,text=True);json.dump({'sha':r.stdout.strip() or 'unknown','date':datetime.datetime.now().astimezone().isoformat(timespec='seconds')},open('backend/_buildinfo.json','w'))"

echo "Building dist/llama-monitor.app ..."
# --windowed (the macOS spelling of --noconsole) yields the .app bundle.
# No --icon: the bundle icon wants a .icns we don't carry; the menu bar
# glyph comes from assets/tray/mark-white.png at runtime regardless.
pyinstaller --noconfirm --windowed --name llama-monitor \
  --add-data "frontend:frontend" \
  --add-data "config.example.json:." \
  --add-data "backend/_buildinfo.json:backend" \
  --add-data "assets/tray:assets/tray" \
  --hidden-import pystray._darwin \
  --hidden-import six \
  --hidden-import uvicorn.loops.auto \
  --hidden-import uvicorn.loops.asyncio \
  --hidden-import uvicorn.protocols.http.auto \
  --hidden-import uvicorn.protocols.http.h11_impl \
  --hidden-import uvicorn.protocols.websockets.auto \
  --hidden-import uvicorn.protocols.websockets.wsproto_impl \
  --hidden-import uvicorn.protocols.websockets.websockets_impl \
  --hidden-import websockets \
  --hidden-import wsproto \
  tray.py

echo
echo "Done: dist/llama-monitor.app"