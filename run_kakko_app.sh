#!/usr/bin/env bash
# Offline transcription verify desktop app
set -euo pipefail
cd "$(dirname "$0")"
exec python3 main.py "$@"
