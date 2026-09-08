"""Automated test suite for TranscriptionVerify."""

import unittest
import numpy as np
from pathlib import Path
import sys

# Ensure src/ is on search path
REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


class TestTranscriptionVerify(unittest.TestCase):
    def test_imports(self):
        import transcription_verify
        from transcription_verify.app_paths import project_root, writable_root, bundle_root
        from transcription_verify.core import img_ops, visual_match, engine
        from transcription_verify.ui import desktop_app
        from transcription_verify.utils import font_loader

        self.assertIsNotNone(transcription_verify.__version__)

    def test_image_ops(self):
        from transcription_verify.core import img_ops

        arr = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        filt = img_ops.uniform_filter1d(arr, size=3)
        self.assertEqual(len(filt), 5)

        peaks, _ = img_ops.find_peaks(np.array([0, 5, 1, 6, 2, 0]))
        self.assertTrue(len(peaks) > 0)

        ones = np.ones((20, 20), dtype=np.uint8) * 200
        ssim = img_ops.structural_similarity(ones, ones)
        self.assertAlmostEqual(ssim, 1.0, places=2)

    def test_font_loader(self):
        from transcription_verify.utils import font_loader

        candidates = font_loader.get_font_candidates()
        self.assertTrue(len(candidates) > 0, "Should discover bundled Devanagari fonts")

    def test_sample_resolution(self):
        from transcription_verify.app_paths import resolve_sample_scan, resolve_sample_typed

        scan = resolve_sample_scan()
        typed = resolve_sample_typed()
        self.assertTrue(scan.exists(), f"Sample scan should exist: {scan}")
        self.assertTrue(typed.exists(), f"Sample text should exist: {typed}")

    def test_image_base_name_and_transcription_naming(self):
        from transcription_verify.core.engine import get_image_base_name

        self.assertEqual(get_image_base_name("01a.jpg.jpeg"), "01a")
        self.assertEqual(get_image_base_name("01.jpeg"), "01")
        self.assertEqual(get_image_base_name("page_05.png"), "page_05")
        self.assertEqual(get_image_base_name("manuscript_scan.tif"), "manuscript_scan")
        self.assertEqual(get_image_base_name(Path("samples/01a.jpg.jpeg")), "01a")
        self.assertEqual(get_image_base_name(Path("samples/01.jpeg")), "01")
        self.assertEqual(f"{get_image_base_name('01a.jpg.jpeg')}_Transcription.txt", "01a_Transcription.txt")
        self.assertEqual(f"{get_image_base_name('01.jpeg')}_Transcription.txt", "01_Transcription.txt")


if __name__ == "__main__":
    unittest.main()
