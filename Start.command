#!/bin/bash
# Double-click to start Keepsake on macOS.
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null; then echo "Python 3 is not installed. See the guide: Before you start."; read -p "Press Enter to close."; exit 1; fi
python3 -m keepsake
echo
read -p "Press Enter to close this window."
