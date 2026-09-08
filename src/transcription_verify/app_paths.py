"""Resolve app roots and asset directories for source runs and frozen Windows .exe (PyInstaller)."""

from __future__ import annotations

import sys
from pathlib import Path


def project_root() -> Path:
    """Return the repository or project root directory."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    here = Path(__file__).resolve().parent
    # If inside src/transcription_verify
    if here.parent.name == "src":
        return here.parents[1]
    if here.name == "transcription_verify":
        return here.parent
    return here


def writable_root() -> Path:
    """Directory for verify_out / session / user-writable files (beside .exe or repo root)."""
    return project_root()


def bundle_root() -> Path:
    """Directory with bundled assets (fonts, data) — PyInstaller _MEIPASS when frozen."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return project_root()


def get_fonts_dirs() -> list[Path]:
    """Return list of candidate font directories in priority order."""
    root = writable_root()
    bundle = bundle_root()
    candidates = [
        bundle / "assets" / "fonts",
        bundle / "fonts",
        root / "assets" / "fonts",
        root / "fonts",
    ]
    return [p for p in candidates if p.is_dir()]


def resolve_sample_scan() -> Path:
    """Locate sample manuscript image."""
    root = writable_root()
    samples_dir = root / "samples"
    if samples_dir.is_dir():
        for name in ("01.jpeg", "01a.jpg.jpeg", "sample_manuscript.jpg"):
            cand = samples_dir / name
            if cand.exists():
                return cand
        for p in samples_dir.iterdir():
            if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"):
                return p
    candidates = [
        root / "samples" / "01.jpeg",
        root / "samples" / "01a.jpg.jpeg",
        root / "01a.jpg.jpeg",
    ]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


def resolve_sample_typed(scan_path: str | Path | None = None) -> Path:
    """Locate sample typed transcription text."""
    root = writable_root()
    samples_dir = root / "samples"
    if scan_path:
        stem = Path(scan_path).name.split(".")[0]
        matched = samples_dir / f"{stem}_Transcription.txt"
        if matched.exists():
            return matched

    if samples_dir.is_dir():
        for name in (
            "01_Transcription.txt",
            "01a_Transcription.txt",
            "sample_transcription.txt",
            "New Text Document.txt",
        ):
            cand = samples_dir / name
            if cand.exists():
                return cand
        for p in samples_dir.glob("*_Transcription.txt"):
            return p
        for p in samples_dir.glob("*.txt"):
            return p

    candidates = [
        root / "samples" / "01_Transcription.txt",
        root / "samples" / "01a_Transcription.txt",
        root / "samples" / "sample_transcription.txt",
        root / "samples" / "New Text Document.txt",
    ]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]

