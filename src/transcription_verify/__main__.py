"""CLI entry point for running transcription_verify as a module:

    python -m transcription_verify [options]
"""

from __future__ import annotations

import sys
from transcription_verify.ui.desktop_app import main

if __name__ == "__main__":
    sys.exit(main())
