#!/usr/bin/env python3
"""Main entry point for Transcription Verify application."""

import sys
from pathlib import Path

# Ensure src/ is on python search path
SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from transcription_verify.ui.desktop_app import main

if __name__ == "__main__":
    sys.exit(main())
