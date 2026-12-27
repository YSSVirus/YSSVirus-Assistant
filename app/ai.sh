#!/usr/bin/env sh
# Linux/macOS/WSL launcher for local-ai. Examples:
#   ./ai.sh doctor   ./ai.sh pull   ./ai.sh start cli -p code   ./ai.sh start web   ./ai.sh stop
exec python3 "$(dirname "$0")/aictl.py" "$@"
