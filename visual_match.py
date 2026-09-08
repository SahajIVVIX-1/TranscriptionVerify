#!/usr/bin/env python3
"""Backward-compatibility shim for visual_match.py.

Legacy scripts and direct invocations targeting `visual_match.py`
are routed to `src/transcription_verify/core/visual_match.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure src/ is on python search path
SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from transcription_verify.core.visual_match import *
from transcription_verify.core.visual_match import main

if __name__ == "__main__":
    main()
