"""Devanagari TrueType font locator and loader."""

from __future__ import annotations

import os
from pathlib import Path
from PIL import ImageFont

from transcription_verify.app_paths import get_fonts_dirs, writable_root


FONT_NAMES = (
    "sahadeva.ttf",
    "nakula.ttf",
    "Lohit-Devanagari.ttf",
    "Samyak-Devanagari.ttf",
    "NotoSansDevanagari-Regular.ttf",
    "FreeSerif.ttf",
)


def get_font_candidates() -> list[str]:
    """Return an ordered list of candidate font paths (bundled first, then system)."""
    candidates: list[str] = []

    # 1. Bundled / Project asset directories
    for font_dir in get_fonts_dirs():
        for name in FONT_NAMES:
            p = font_dir / name
            if p.is_file():
                candidates.append(str(p))

    # 2. Linux font paths
    linux_paths = [
        "/usr/share/fonts/truetype/Sahadeva/sahadeva.ttf",
        "/usr/share/fonts/truetype/Nakula/nakula.ttf",
        "/usr/share/fonts/truetype/fonts-deva-extra/samanata.ttf",
        "/usr/share/fonts/truetype/samyak/Samyak-Devanagari.ttf",
        "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
    ]
    for lp in linux_paths:
        if os.path.isfile(lp):
            candidates.append(lp)

    # 3. Windows system font paths
    win_dir = os.environ.get("WINDIR", r"C:\Windows")
    win_fonts = [
        os.path.join(win_dir, "Fonts", "NotoSansDevanagari-Regular.ttf"),
        os.path.join(win_dir, "Fonts", "mangal.ttf"),
        os.path.join(win_dir, "Fonts", "aparaj.ttf"),
        os.path.join(win_dir, "Fonts", "kokila.ttf"),
        os.path.join(win_dir, "Fonts", "utsah.ttf"),
    ]
    for wp in win_fonts:
        if os.path.isfile(wp):
            candidates.append(wp)

    return candidates


def load_devanagari_font(size: int = 40) -> ImageFont.FreeTypeFont:
    """Load the first available Devanagari TrueType font at the specified size."""
    candidates = get_font_candidates()
    for font_path in candidates:
        try:
            return ImageFont.truetype(font_path, size=size)
        except Exception:
            continue

    # Fallback to default if no TrueType font found
    try:
        return ImageFont.load_default()
    except Exception:
        raise FileNotFoundError(
            "No suitable Devanagari font found. Place a .ttf font into assets/fonts/."
        )
