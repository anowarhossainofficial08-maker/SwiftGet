#!/bin/sh
# Installs the "Play in VLC" helper for Firefox (current user). Use --uninstall to remove it.
set -e
cd "$(dirname "$0")"
if command -v python3 >/dev/null 2>&1; then
  exec python3 install.py "$@"
fi
echo "Python 3 was not found. Install it (e.g. sudo apt install python3) and run this again." >&2
exit 1
