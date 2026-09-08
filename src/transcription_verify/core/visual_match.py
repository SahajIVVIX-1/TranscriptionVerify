#!/usr/bin/env python3
"""Render typed text onto a clone of the manuscript page, then compare images.

Makes the typed page look like the original:
  - real paper background (text inpainted out)
  - original red margin rules kept
  - typed lines placed on detected manuscript baselines
  - manuscript-like continuous Devanagari (spaces collapsed)
  - ink color sampled from the scan

Outputs under visual_match/ for visual_compare.html
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps

from transcription_verify.core import img_ops
from transcription_verify.app_paths import (
    bundle_root,
    writable_root,
    resolve_sample_scan,
    resolve_sample_typed,
)
from transcription_verify.utils.font_loader import get_font_candidates

ROOT = writable_root()
BUNDLE = bundle_root()
SCAN_PATH = resolve_sample_scan()
TYPED_PATH = resolve_sample_typed()
OUT_DIR = ROOT / "visual_match"


def _font_candidates() -> list[str]:
    return get_font_candidates()


FONT_CANDIDATES = _font_candidates()


def pick_font(size: int) -> ImageFont.FreeTypeFont:
    for path in _font_candidates():
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    raise SystemExit(
        "No Devanagari font found. Place a .ttf in the assets/fonts/ folder "
        "(e.g. sahadeva.ttf or NotoSansDevanagari-Regular.ttf)."
    )


def load_typed_lines(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def manuscriptize_line(line: str) -> str:
    """Make typed line look more like continuous manuscript script."""
    s = line.strip()
    if not s:
        return ""
    # Keep hyphenated breaks as-is; collapse ordinary spaces
    s = s.replace(" नमो नमः", " नमोनमः").replace("नमो नमः", "नमोनमः")
    # Remove spaces except around rare Latin markers
    s = "".join(ch for ch in s if not ch.isspace() or ch in "\n")
    return s


def ink_mask(gray: np.ndarray) -> np.ndarray:
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    mask = cv2.adaptiveThreshold(
        blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 41, 12
    )
    # Keep thin red rules out of heavy dilation later by limiting
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return mask


def blank_manuscript_page(rgb: np.ndarray, gray: np.ndarray) -> np.ndarray:
    """Strip writing; keep paper grain + red margin rules.

    Strategy: bright-max filter expands paper into ink strokes, then we
    restore red rules from the original. Much more reliable than inpaint
    alone on dense Devanagari.
    """
    h, w = gray.shape
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    red1 = cv2.inRange(hsv, (0, 35, 40), (14, 255, 255))
    red2 = cv2.inRange(hsv, (165, 35, 40), (180, 255, 255))
    red = cv2.dilate(cv2.bitwise_or(red1, red2), np.ones((3, 3), np.uint8), iterations=2)

    # Work smaller for speed, then upsample
    scale = 0.35 if max(h, w) > 2000 else 1.0
    if scale < 1:
        small = cv2.resize(rgb, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        small_g = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    else:
        small, small_g = rgb, gray

    # Expand bright paper into dark ink (max filter ≈ grayscale dilate)
    k = 21 if scale < 1 else 41
    paper_g = cv2.dilate(small_g, np.ones((k, k), np.uint8))
    paper_g = cv2.GaussianBlur(paper_g, (9, 9), 0)

    # Per-channel: replace dark pixels with local bright neighborhood
    channels = []
    for c in range(3):
        ch = small[:, :, c]
        local_max = cv2.dilate(ch, np.ones((k, k), np.uint8))
        local_max = cv2.GaussianBlur(local_max, (9, 9), 0)
        # Where original was ink-dark, use paper estimate; else keep texture
        ink = small_g < 170
        out = ch.copy()
        out[ink] = local_max[ink]
        # Lightly blend everywhere toward paper to kill residual strokes
        mix = (out.astype(np.float32) * 0.35 + local_max.astype(np.float32) * 0.65)
        # Keep non-ink closer to original grain
        result = np.where(ink, mix, out * 0.75 + local_max * 0.25)
        channels.append(np.clip(result, 0, 255).astype(np.uint8))
    blank_small = np.stack(channels, axis=2)

    if scale < 1:
        blank = cv2.resize(blank_small, (w, h), interpolation=cv2.INTER_CUBIC)
    else:
        blank = blank_small

    # Put original red rules back (sharp)
    blank = blank.copy()
    blank[red > 0] = rgb[red > 0]

    # Keep outer deckled edge silhouette from original (optional vignette match)
    # Soft residual despeckle inside text column only
    x0, x1 = int(w * 0.08), int(w * 0.92)
    y0, y1 = int(h * 0.06), int(h * 0.96)
    region = blank[y0:y1, x0:x1]
    region = cv2.bilateralFilter(region, 5, 40, 40)
    blank[y0:y1, x0:x1] = region
    blank[red > 0] = rgb[red > 0]
    return blank


def detect_text_columns(gray: np.ndarray) -> tuple[int, int]:
    """Find left/right bounds of main text between red rules."""
    h, w = gray.shape
    col = (gray[:, int(w * 0.05) : int(w * 0.95)] < 140).mean(axis=0)
    col = img_ops.uniform_filter1d(col.astype(float), size=21)
    xs = np.where(col > 0.02)[0]
    if len(xs) == 0:
        return int(w * 0.12), int(w * 0.88)
    x0 = int(w * 0.05) + int(xs[0])
    x1 = int(w * 0.05) + int(xs[-1])
    return max(0, x0 + 8), min(w, x1 - 8)


def sample_ink_color(rgb: np.ndarray, gray: np.ndarray) -> tuple[int, int, int]:
    mask = gray < 90
    if mask.sum() < 500:
        mask = gray < 120
    sample = rgb[mask]
    if len(sample) == 0:
        return (35, 28, 22)
    vals = np.percentile(sample, 30, axis=0)
    return tuple(int(max(10, min(60, v))) for v in vals)


def detect_line_baselines(gray: np.ndarray, x0: int, x1: int) -> list[dict]:
    """Return list of {y_top, y_bot, y_mid, height} for each text line."""
    h, w = gray.shape
    band = gray[:, x0:x1]
    ink = (band < 140).astype(np.float32)
    row = img_ops.uniform_filter1d(ink.mean(axis=1), size=5)
    peaks, _ = img_ops.find_peaks(
        row, height=max(0.025, row.max() * 0.12), distance=18, prominence=0.015
    )

    clusters: list[list[int]] = []
    for p in peaks.tolist():
        if not clusters or p - clusters[-1][-1] > 40:
            clusters.append([p])
        else:
            clusters[-1].append(p)

    mids = [int(np.mean(cl)) for cl in clusters]
    if len(mids) >= 2:
        pitch = float(np.median(np.diff(mids)))
    else:
        pitch = 110.0
    height = int(np.clip(pitch * 0.78, 48, 140))

    lines = []
    for y_mid in mids:
        y0 = max(0, int(y_mid - height * 0.58))
        y1 = min(h - 1, int(y_mid + height * 0.42))
        lines.append({"y_top": y0, "y_bot": y1, "y_mid": y_mid, "height": y1 - y0})
    return lines


def fit_font_to_width(text: str, max_width: int, target_height: int) -> ImageFont.FreeTypeFont:
    """Fit font size to match line height and max width without exceeding bounds."""
    max_size = min(120, max(14, int(target_height * 0.88)))
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    fallback_font = pick_font(max(14, int(target_height * 0.70)))
    for size in range(max_size, 11, -2):
        font = pick_font(size)
        bbox = probe.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        if tw <= max_width and th <= target_height * 1.08:
            return font
    return fallback_font


def render_clone_page(
    scan_rgb: np.ndarray,
    blank_rgb: np.ndarray,
    typed_lines: list[str],
    baselines: list[dict],
    x0: int,
    x1: int,
    ink_rgb: tuple[int, int, int],
) -> Image.Image:
    """Draw typed lines onto blank manuscript at detected baselines."""
    page = Image.fromarray(blank_rgb.copy())
    draw = ImageDraw.Draw(page)
    red_ink = (180, 55, 35)

    content = [manuscriptize_line(ln) for ln in typed_lines]
    nonempty = [t for t in content if t]
    if not baselines:
        return page

    usable = [b for b in baselines if b["height"] >= 36] or baselines

    def draw_manuscript_line(x: float, y: float, text: str, font: ImageFont.FreeTypeFont) -> None:
        """Black body text; reddish ॥ and Devanagari digits like the scan."""
        i = 0
        cx = float(x)
        while i < len(text):
            ch = text[i]
            # Treat ॥ and following digits / spaces between dandas as red
            if ch == "॥" or ch in "०१२३४५६७८९":
                chunk = ch
                j = i + 1
                while j < len(text) and text[j] in "॥ ०१२३४५६७८९":
                    chunk += text[j]
                    j += 1
                draw.text((cx, y), chunk, font=font, fill=red_ink)
                bbox = draw.textbbox((0, 0), chunk, font=font)
                cx += bbox[2] - bbox[0]
                i = j
            else:
                # take a run of non-red chars
                j = i + 1
                while j < len(text) and text[j] != "॥" and text[j] not in "०१२३४५६७८९":
                    j += 1
                chunk = text[i:j]
                draw.text((cx, y), chunk, font=font, fill=ink_rgb)
                bbox = draw.textbbox((0, 0), chunk, font=font)
                cx += bbox[2] - bbox[0]
                i = j

    for idx in range(min(len(nonempty), len(usable))):
        text = nonempty[idx]
        b = usable[idx]
        max_w = max(50, x1 - x0 - 10)
        font = fit_font_to_width(text, max_w, b["height"])
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        x = x0 + (max_w - tw) // 2 if tw < max_w * 0.55 else x0
        y = b["y_top"] + max(0, (b["height"] - th) // 2) - bbox[1]
        draw_manuscript_line(x, y, text, font)

    return page


def to_ink_mask(gray: np.ndarray) -> np.ndarray:
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    th = cv2.adaptiveThreshold(
        blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 35, 12
    )
    return cv2.morphologyEx(th, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))


def difference_heatmap(scan_gray: np.ndarray, rendered_gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    s_mask = to_ink_mask(scan_gray)
    r_mask = to_ink_mask(rendered_gray)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    s_d = cv2.dilate(s_mask, k)
    r_d = cv2.dilate(r_mask, k)
    typed_only = cv2.bitwise_and(r_mask, cv2.bitwise_not(s_d))
    scan_only = cv2.bitwise_and(s_mask, cv2.bitwise_not(r_d))
    energy = typed_only.astype(np.float32) * 0.7 + scan_only.astype(np.float32) * 1.0
    energy = cv2.GaussianBlur(energy, (25, 25), 0)
    if energy.max() > 0:
        energy /= energy.max()
    heat = cv2.applyColorMap((energy * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
    return energy, cv2.cvtColor(heat, cv2.COLOR_BGR2RGB)


def line_window_scores(scan_gray: np.ndarray, rendered_gray: np.ndarray, baselines: list[dict]) -> list[dict]:
    scores = []
    h, w = scan_gray.shape
    bands = baselines if baselines else [
        {"y_top": int(h * i / 14), "y_bot": int(h * (i + 1) / 14), "height": h // 14}
        for i in range(14)
    ]
    for i, b in enumerate(bands):
        y0, y1 = b["y_top"], b["y_bot"]
        a = scan_gray[y0:y1]
        bimg = rendered_gray[y0:y1]
        if a.size < 100:
            continue
        scale = min(1.0, 900 / w)
        aw = cv2.resize(a, (int(w * scale), max(8, int((y1 - y0) * scale))))
        bw = cv2.resize(bimg, (aw.shape[1], aw.shape[0]))
        score = float(img_ops.structural_similarity(aw, bw, data_range=255))
        win = max(40, aw.shape[1] // 12)
        step = max(20, win // 2)
        hotspots = []
        for x in range(0, aw.shape[1] - win + 1, step):
            local = float(img_ops.structural_similarity(aw[:, x : x + win], bw[:, x : x + win], data_range=255))
            if local < score - 0.06 or local < 0.3:
                hotspots.append({
                    "x0": int(x / scale),
                    "x1": int((x + win) / scale),
                    "score": round(local, 3),
                })
        scores.append({
            "band": i,
            "y0": y0,
            "y1": y1,
            "ssim": round(score, 3),
            "hotspots": hotspots[:8],
        })
    return scores


def save_web(path: Path, max_side: int = 1800) -> Path:
    im = Image.open(path)
    im.thumbnail((max_side, int(max_side * 0.6)), Image.Resampling.LANCZOS)
    out = path.with_name(path.stem + "_web.jpg")
    im.save(out, quality=86, optimize=True)
    return out


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    typed_lines = load_typed_lines(TYPED_PATH)
    scan_rgb = np.array(Image.open(SCAN_PATH).convert("RGB"))
    scan_gray = cv2.cvtColor(scan_rgb, cv2.COLOR_RGB2GRAY)
    h, w = scan_gray.shape

    print("building blank manuscript page…")
    blank = blank_manuscript_page(scan_rgb, scan_gray)
    Image.fromarray(blank).save(OUT_DIR / "blank_page.jpg", quality=92)

    x0, x1 = detect_text_columns(scan_gray)
    baselines = detect_line_baselines(scan_gray, x0, x1)
    ink = sample_ink_color(scan_rgb, scan_gray)
    print(f"text cols {x0}-{x1}, lines detected {len(baselines)}, ink {ink}")

    clone = render_clone_page(scan_rgb, blank, typed_lines, baselines, x0, x1, ink)
    clone_path = OUT_DIR / "rendered_typed.jpg"
    clone.save(clone_path, quality=93)
    # Also save as aligned (already same geometry as scan — no ECC needed)
    clone.save(OUT_DIR / "rendered_aligned.jpg", quality=93)
    clone.save(OUT_DIR / "rendered_in_box.jpg", quality=93)
    Image.fromarray(scan_rgb).save(OUT_DIR / "scan.jpg", quality=92)
    print("wrote clone render")

    rendered_gray = np.array(ImageOps.grayscale(clone))
    energy, heat = difference_heatmap(scan_gray, rendered_gray)
    Image.fromarray(heat).save(OUT_DIR / "heatmap.jpg", quality=90)
    scan_f = scan_rgb.astype(np.float32)
    heat_f = heat.astype(np.float32)
    alpha = np.clip(energy * 0.8, 0, 0.8)[..., None]
    overlay = (scan_f * (1 - alpha) + heat_f * alpha).astype(np.uint8)
    Image.fromarray(overlay).save(OUT_DIR / "overlay.jpg", quality=90)

    # Contact sheet
    half = np.concatenate([
        cv2.resize(scan_rgb, (w // 2, h // 2)),
        cv2.resize(np.array(clone), (w // 2, h // 2)),
    ], axis=1)
    Image.fromarray(half).save(OUT_DIR / "side_by_side.jpg", quality=90)

    scores = line_window_scores(scan_gray, rendered_gray, baselines)
    worst = sorted(scores, key=lambda s: s["ssim"])[:5]
    report = {
        "scan": SCAN_PATH.name,
        "typed": TYPED_PATH.name,
        "canvas": {"width": w, "height": h},
        "text_box": {"x0": x0, "y0": baselines[0]["y_top"] if baselines else 0,
                     "x1": x1, "y1": baselines[-1]["y_bot"] if baselines else h},
        "detected_lines": len(baselines),
        "typed_nonempty_lines": sum(1 for ln in typed_lines if ln.strip()),
        "mean_band_ssim": round(float(np.mean([s["ssim"] for s in scores])), 3) if scores else 0,
        "worst_bands": worst,
        "bands": scores,
        "method": (
            "Blank manuscript via inpaint → typed lines drawn on detected baselines "
            "with manuscript font/ink → structural ink difference + band SSIM"
        ),
    }
    (OUT_DIR / "match_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    for name in [
        "scan.jpg", "rendered_typed.jpg", "rendered_aligned.jpg",
        "heatmap.jpg", "overlay.jpg", "side_by_side.jpg", "blank_page.jpg",
    ]:
        p = OUT_DIR / name
        if p.exists():
            save_web(p)
            print("web", p.name)

    print("mean band SSIM", report["mean_band_ssim"])
    print("worst", [(b["band"], b["ssim"]) for b in worst])
    print("done →", OUT_DIR)


if __name__ == "__main__":
    main()
