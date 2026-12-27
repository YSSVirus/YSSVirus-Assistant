#!/usr/bin/env sh
# YSSVirus Assistant installer for Linux: ./install.sh
# Asks whether this computer runs the AI or uses the one on another computer, then makes the desktop icons.
cd "$(dirname "$0")" || exit 1
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
  echo "Python 3.11 or newer is needed first, e.g.: sudo apt install python3"
  exit 1
fi
exec python3 aictl.py setup "$@"
