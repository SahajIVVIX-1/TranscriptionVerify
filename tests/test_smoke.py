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

    def test_isolated_region_render(self):
        from transcription_verify.core.engine import render_isolated_region_image
        from transcription_verify.ui.desktop_app import make_aligned_rendered_pixmap
        from PySide6.QtWidgets import QApplication

        # 1. PIL-based isolated render
        text = "न्तिनहियंदिव्योऽप्य"
        img = render_isolated_region_image(text, target_w=300, target_h=80)
        self.assertGreaterEqual(img.width, 300)
        self.assertGreaterEqual(img.height, 80)
        arr = np.array(img.convert("L"))
        # Verify edge columns are clean parchment background (no neighbor ink bleed)
        self.assertGreater(arr[:, 0].min(), 200)
        self.assertGreater(arr[:, -1].min(), 200)

        # 2. PySide6 pixmap isolated render
        app = QApplication.instance() or QApplication([])
        pm = make_aligned_rendered_pixmap(text, w=300, h=80)
        self.assertFalse(pm.isNull())
        self.assertGreaterEqual(pm.width(), 300)
        self.assertGreaterEqual(pm.height(), 80)

    def test_crop_pixmap_exact(self):
        from transcription_verify.ui.desktop_app import crop_pixmap
        from PySide6.QtGui import QPixmap, QColor
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        src = QPixmap(1000, 500)
        src.fill(QColor("#ffffff"))
        bbox = [100, 50, 300, 150]
        # pad=0 must produce exactly (300-100)=200 by (150-50)=100
        cropped = crop_pixmap(src, bbox, canvas_w=1000, canvas_h=500, pad=0)
        self.assertEqual(cropped.width(), 200)
        self.assertEqual(cropped.height(), 100)

    def test_left_margin_anchoring(self):
        from transcription_verify.core.engine import layout_line_elastic
        from transcription_verify.core.visual_match import fit_font_to_width

        # Dummy baseline and scan_gray
        baseline = {"y_top": 100, "y_bot": 190, "height": 90}
        scan_gray = np.ones((300, 3000), dtype=np.uint8) * 240
        # Put ink at x=800..2500
        scan_gray[100:190, 800:2500] = 50

        text = "-मजादिवन्द्यः॥पुरुनिर्वृतिमापसर्वथातंहरिकृष्णंपितरंनमामिभक्त्या"
        font, ox, oy, scale, spans, ink_ext = layout_line_elastic(
            text, baseline, col_x0=500, col_x1=2800, scan_gray=scan_gray
        )
        # origin_x must anchor directly to detected ink_x0 without artificial rightward centering
        self.assertEqual(ox, float(ink_ext[0]))
        # first span draw_x must be at ox
        self.assertEqual(spans[0]["draw_x"], int(ox))


if __name__ == "__main__":
    unittest.main()
