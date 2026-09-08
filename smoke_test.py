#!/usr/bin/env python3
"""Smoke test for Transcription Verify build environment.

Executed as step [5/7] in BUILD_EXE.bat to validate runtime readiness
before compiling with PyInstaller.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure src/ is on search path
REPO_ROOT = Path(__file__).resolve().parent
if (REPO_ROOT / "src").is_dir():
    sys.path.insert(0, str(REPO_ROOT / "src"))
elif (REPO_ROOT.parent / "src").is_dir():
    sys.path.insert(0, str(REPO_ROOT.parent / "src"))

def run_smoke_tests() -> bool:
    print("--- Running TranscriptionVerify Smoke Tests ---")

    # 1. Dependency checks
    print("[1/5] Checking core dependencies...")
    try:
        import numpy as np
        import cv2
        import PIL
        from PIL import Image, ImageFont, ImageDraw
        import PySide6
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QPixmap
        print("      Dependencies OK (PySide6, numpy, cv2, Pillow).")
    except Exception as exc:
        print(f"FAILED: Missing core dependency: {exc}")
        return False

    # 2. Package & module imports
    print("[2/5] Checking package structure...")
    try:
        import transcription_verify
        from transcription_verify.app_paths import (
            project_root,
            writable_root,
            bundle_root,
            get_fonts_dirs,
            resolve_sample_scan,
            resolve_sample_typed,
        )
        from transcription_verify.core import img_ops, visual_match, engine
        from transcription_verify.ui import desktop_app
        from transcription_verify.utils import font_loader
        print(f"      Package OK (transcription_verify v{transcription_verify.__version__}).")
    except Exception as exc:
        print(f"FAILED: Package import error: {exc}")
        return False

    # 3. Font discovery
    print("[3/5] Checking Devanagari fonts...")
    candidates = font_loader.get_font_candidates()
    if not candidates:
        print("FAILED: No Devanagari font candidates found in assets/fonts or system!")
        return False
    try:
        font = font_loader.load_devanagari_font(size=32)
        print(f"      Fonts OK: Found {len(candidates)} font candidate(s).")
    except Exception as exc:
        print(f"FAILED: Unable to load Devanagari font: {exc}")
        return False

    # 4. Sample files resolution
    print("[4/5] Checking sample datasets...")
    scan_p = resolve_sample_scan()
    typed_p = resolve_sample_typed()
    if not scan_p.exists():
        print(f"WARNING: Sample scan not found at {scan_p}")
    else:
        print(f"      Sample scan located: {scan_p.name}")
    if not typed_p.exists():
        print(f"WARNING: Sample transcription not found at {typed_p}")
    else:
        print(f"      Sample text located: {typed_p.name}")

    # 5. Math & image ops verification
    print("[5/5] Testing internal numerical / vision routines...")
    try:
        arr = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        filt = img_ops.uniform_filter1d(arr, size=3)
        peaks, _ = img_ops.find_peaks(np.array([0, 5, 1, 6, 2, 0]))
        ssim = img_ops.structural_similarity(np.ones((20, 20)), np.ones((20, 20)))
        assert len(filt) == 5
        assert len(peaks) > 0
        assert abs(ssim - 1.0) < 0.05
        print("      Algorithms OK (uniform_filter1d, find_peaks, SSIM).")
    except Exception as exc:
        print(f"FAILED: Image ops calculation error: {exc}")
        return False

    print("--- ALL SMOKE TESTS PASSED ---")
    return True


if __name__ == "__main__":
    success = run_smoke_tests()
    sys.exit(0 if success else 1)
