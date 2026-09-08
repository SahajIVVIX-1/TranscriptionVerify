#!/usr/bin/env python3
"""Backward-compatibility launcher shim for kakko_desktop.py.

This module ensures legacy shortcuts, scripts, and build commands
calling `kakko_desktop.py` continue to function seamlessly.
The actual implementation resides in `src/transcription_verify/ui/desktop_app.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure src/ is on python search path
SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from transcription_verify.ui.desktop_app import (
    TranscriptionVerifyApp,
    ScanView,
    VerifyWorker,
    main,
)

if __name__ == "__main__":
    sys.exit(main())
