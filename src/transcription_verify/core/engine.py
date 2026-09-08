#!/usr/bin/env python3
"""Typed-first manuscript verification: align typed aksharas to scan lines and score ink.

Surfaces only low-agreement spots as suspects for fast Accept/Fix review.
Does not invent OCR from a glyph dictionary.
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from transcription_verify.app_paths import (
    bundle_root,
    writable_root,
    resolve_sample_scan,
    resolve_sample_typed,
)
from transcription_verify.core import img_ops
from transcription_verify.core import visual_match as vm

ROOT = writable_root()
BUNDLE = bundle_root()
SCAN_PATH = resolve_sample_scan()
TYPED_PATH = resolve_sample_typed()
OUT_DIR = ROOT / "verify_out"

# Calibration — absolute IoU vs handwriting is low; rely on per-line ranks.
VERIFY_MODE = "thorough"    # "thorough" = miss-nothing (default); "pace" = capped skim
SCORE_FLOOR = 0.05          # only near-empty / broken crops
PER_LINE_PCT = 12           # pace mode: worst N% of scores on each line
MAX_SUSPECTS_PER_LINE = 6   # pace mode: hard cap per line
THOROUGH_CHUNK = 8          # thorough: max aksharas per region (100% coverage)
HIGH_PCTL = 75
MED_PCTL = 40
CROP_PAD = 6
WEB_MAX = 1800
MAX_X_SHIFT = 120
MAX_Y_SHIFT = 18
ELASTIC_MIN = 0.85
ELASTIC_MAX = 1.25
REGION_GAP = 0  # pace: one region per akshara (no word-merge); thorough uses chunks
# Soft-suppress lone punctuation when residual is low (pace mode only)
PUNCT_CHARS = set("।॥॰-=—–‐‑_.,;:!?\"'()[]{}…·")
PUNCT_RESIDUAL_MAX = 0.045
GLYPH_BANK_BOOST = 0.12
GLYPH_BANK_MATCH_THR = 0.55
# Slider defaults exposed to UI (tighter=5% / looser=25%) — pace mode only
SLIDER_PCT_MIN = 5
SLIDER_PCT_MAX = 25
SLIDER_CAP_MIN = 3
SLIDER_CAP_MAX = 10


def get_image_base_name(image_path: str | Path | None) -> str:
    """Extract clean base name from image path, stripping compound/known extensions.

    Examples:
        '01a.jpg.jpeg' -> '01a'
        '01.jpeg' -> '01'
        'page_05.png' -> 'page_05'
        'manuscript_scan.tif' -> 'manuscript_scan'
    """
    if not image_path:
        return "manuscript"
    stem = Path(image_path).name
    known_exts = {".jpeg", ".jpg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
    changed = True
    while changed:
        changed = False
        s_path = Path(stem)
        if s_path.suffix.lower() in known_exts:
            stem = s_path.stem
            changed = True
    return stem


def _progress(cb: ProgressCb, msg: str) -> None:
    if cb:
        cb(msg)
    else:
        try:
            print(msg)
        except UnicodeEncodeError:
            try:
                sys.stdout.buffer.write(msg.encode("utf-8", errors="replace") + b"\n")
                sys.stdout.buffer.flush()
            except Exception:
                print(msg.encode("ascii", errors="replace").decode("ascii"))


def split_aksharas(text: str) -> list[str]:
    """Split into Unicode extended grapheme clusters (Devanagari aksharas)."""
    text = unicodedata.normalize("NFC", text)
    try:
        import regex as rx

        return [m for m in rx.findall(r"\X", text) if m]
    except ImportError:
        out: list[str] = []
        buf = ""
        for ch in text:
            if unicodedata.combining(ch) and buf:
                buf += ch
            else:
                if buf:
                    out.append(buf)
                buf = ch
        if buf:
            out.append(buf)
        return out


def prepare_typed_lines(raw_lines: list[str]) -> list[str]:
    return [t for t in (vm.manuscriptize_line(ln) for ln in raw_lines) if t]


def ink_iou(a: np.ndarray, b: np.ndarray) -> float:
    if a.size == 0 or b.size == 0:
        return 0.0
    aa = a > 0
    bb = b > 0
    inter = np.logical_and(aa, bb).sum()
    union = np.logical_or(aa, bb).sum()
    if union == 0:
        return 1.0
    return float(inter / union)


def ncc_score(a: np.ndarray, b: np.ndarray) -> float:
    if a.size < 16 or b.size < 16:
        return 0.0
    af = a.astype(np.float32).ravel()
    bf = b.astype(np.float32).ravel()
    af -= af.mean()
    bf -= bf.mean()
    denom = float(np.linalg.norm(af) * np.linalg.norm(bf))
    if denom < 1e-6:
        return 0.0
    return float(np.dot(af, bf) / denom)


def smooth1d(arr: np.ndarray, k: int = 11) -> np.ndarray:
    k = max(3, k | 1)
    kernel = np.ones(k, dtype=np.float32) / k
    return np.convolve(arr.astype(np.float32), kernel, mode="same")


def ink_x_extent(
    scan_gray: np.ndarray, y0: int, y1: int, x0: int, x1: int
) -> tuple[int, int]:
    """Left/right dense-ink bounds inside a line band (tighter than full column)."""
    band = scan_gray[y0:y1, x0:x1]
    if band.size < 50:
        return x0, x1
    mask = vm.to_ink_mask(band)
    # Drop thin vertical rules / speckles
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 3), np.uint8))
    col = smooth1d(mask.mean(axis=0), 21)
    if col.max() < 1e-6:
        return x0, x1
    thr = max(8.0, float(np.percentile(col[col > 0], 35)) if np.any(col > 0) else 8.0)
    thr = min(thr, float(col.max()) * 0.22)
    xs = np.where(col > thr)[0]
    if len(xs) < 2:
        thr = float(col.max()) * 0.12
        xs = np.where(col > thr)[0]
    if len(xs) < 2:
        return x0, x1
    return int(x0 + xs[0]), int(x0 + xs[-1] + 1)


def projection_shift(
    scan_proj: np.ndarray,
    rend_proj: np.ndarray,
    max_shift: int,
) -> tuple[int, float]:
    """Shift of rend relative to scan that maximizes correlation.
    Positive shift means rend should move right (add to rend x / look at scan at x+shift).
    Returns (shift, peak_score).
    """
    ps = smooth1d(scan_proj, 9)
    pr = smooth1d(rend_proj, 9)
    if ps.std() < 1e-6 or pr.std() < 1e-6:
        return 0, 0.0
    ps = (ps - ps.mean()) / (ps.std() + 1e-6)
    pr = (pr - pr.mean()) / (pr.std() + 1e-6)
    best_s, best_sh = -1e9, 0
    for sh in range(-max_shift, max_shift + 1):
        if sh >= 0:
            a, b = ps[sh:], pr[: len(pr) - sh] if sh else pr
        else:
            a, b = ps[: len(ps) + sh], pr[-sh:]
        n = min(len(a), len(b))
        if n < 24:
            continue
        score = float(np.dot(a[:n], b[:n]) / n)
        if score > best_s:
            best_s, best_sh = score, sh
    return int(best_sh), float(best_s)


def best_line_xy_shift(
    scan_gray: np.ndarray,
    rend_gray: np.ndarray,
    y0: int,
    y1: int,
    x0: int,
    x1: int,
) -> tuple[int, int, float]:
    """Return (x_shift, y_shift, x_corr) aligning rend ink to scan ink in the band."""
    y0e = max(0, y0 - MAX_Y_SHIFT)
    y1e = min(scan_gray.shape[0], y1 + MAX_Y_SHIFT)
    band_s = vm.to_ink_mask(scan_gray[y0e:y1e, x0:x1]).astype(np.float32)
    band_r = vm.to_ink_mask(rend_gray[y0e:y1e, x0:x1]).astype(np.float32)
    if band_s.size < 100 or band_r.max() < 1:
        return 0, 0, 0.0

    # First find vertical nudge on full extended band
    row_s = band_s.mean(axis=1)
    row_r = band_r.mean(axis=1)
    # Compare central rend rows against scan with small shifts
    # Use only the original band height portion of rend centered
    mid = (y0 - y0e)
    h_band = y1 - y0
    pr = row_r[mid : mid + h_band] if mid + h_band <= len(row_r) else row_r
    best_y, best_yc = 0, -1e9
    for ys in range(-MAX_Y_SHIFT, MAX_Y_SHIFT + 1):
        s0 = mid + ys
        s1 = s0 + len(pr)
        if s0 < 0 or s1 > len(row_s):
            continue
        a = row_s[s0:s1]
        b = pr
        if a.std() < 1e-6 or b.std() < 1e-6:
            continue
        aa = (a - a.mean()) / (a.std() + 1e-6)
        bb = (b - b.mean()) / (b.std() + 1e-6)
        sc = float(np.dot(aa, bb) / len(aa))
        if sc > best_yc:
            best_yc, best_y = sc, ys

    # Horizontal on y-aligned strip
    ys0 = max(0, mid + best_y)
    ys1 = min(band_s.shape[0], ys0 + h_band)
    yr0 = mid
    yr1 = min(band_r.shape[0], yr0 + (ys1 - ys0))
    strip_s = band_s[ys0:ys1, :]
    strip_r = band_r[yr0:yr1, :]
    m = min(strip_s.shape[0], strip_r.shape[0])
    if m < 4:
        return 0, int(best_y), 0.0
    x_shift, x_corr = projection_shift(
        strip_s[:m].mean(axis=0), strip_r[:m].mean(axis=0), MAX_X_SHIFT
    )
    return x_shift, int(best_y), x_corr


def measure_akshara_advances(text: str, font: ImageFont.FreeTypeFont) -> list[dict]:
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    aksharas = split_aksharas(text)
    out: list[dict] = []
    for i, a in enumerate(aksharas):
        bbox = probe.textbbox((0, 0), a, font=font)
        aw = max(1, bbox[2] - bbox[0])
        ah = max(1, bbox[3] - bbox[1])
        out.append(
            {
                "index": i,
                "text": a,
                "advance": aw,
                "height": ah,
                "bbox_local": (bbox[0], bbox[1], bbox[2], bbox[3]),
            }
        )
    return out


def layout_line_elastic(
    text: str,
    baseline: dict,
    col_x0: int,
    col_x1: int,
    scan_gray: np.ndarray,
) -> tuple[ImageFont.FreeTypeFont, float, float, float, list[dict], tuple[int, int]]:
    """Font + mild elastic scale; center line on scan ink extent (avoid over-stretch)."""
    y0 = baseline["y_top"]
    y1 = baseline["y_bot"]
    ink_x0, ink_x1 = ink_x_extent(scan_gray, y0, y1, col_x0, col_x1)
    target_w = max(40, ink_x1 - ink_x0)
    max_w = max(50, col_x1 - col_x0 - 10)
    font = vm.fit_font_to_width(text, min(max_w, int(target_w * 1.05)), baseline["height"])
    advances = measure_akshara_advances(text, font)
    natural_w = float(sum(a["advance"] for a in advances)) or 1.0
    # Mild elastic only — large stretch warps glyphs and creates false suspects
    raw_scale = target_w / natural_w
    if raw_scale > 1.0:
        scale = float(np.clip(raw_scale, 1.0, ELASTIC_MAX))
    else:
        scale = float(np.clip(raw_scale, ELASTIC_MIN, 1.0))
    scaled_w = natural_w * scale

    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    bbox = probe.textbbox((0, 0), text, font=font)
    th = bbox[3] - bbox[1]
    # Anchor directly to left ink margin (manuscript lines are left-aligned, not centered)
    origin_x = float(ink_x0)
    origin_y = float(baseline["y_top"] + max(0, (baseline["height"] - th) // 2) - bbox[1])

    spans: list[dict] = []
    cx = origin_x
    for a in advances:
        aw = a["advance"] * scale
        lb = a["bbox_local"]
        draw_x = int(round(cx))
        # Ink boundaries accounting for local bounding box offsets (including negative left overhangs)
        x0 = max(0, int(round(cx + float(lb[0]) * scale)))
        x1 = max(x0 + 1, int(round(cx + float(lb[2]) * scale)))
        y0s = int(round(origin_y + lb[1]))
        y1s = int(round(origin_y + lb[3]))
        spans.append(
            {
                "index": a["index"],
                "text": a["text"],
                "draw_x": draw_x,
                "x0": x0,
                "x1": x1,
                "y0": y0s,
                "y1": y1s,
                "advance": aw,
                "height": a["height"],
            }
        )
        cx += aw
    return font, origin_x, origin_y, scale, spans, (ink_x0, ink_x1)


def render_aligned_line(
    page_rgb: np.ndarray,
    text: str,
    font: ImageFont.FreeTypeFont,
    spans: list[dict],
    origin_y: float,
    ink_rgb: tuple[int, int, int],
) -> np.ndarray:
    """Draw one elastically placed line onto a copy of blank page; return gray."""
    page = Image.fromarray(page_rgb.copy())
    draw = ImageDraw.Draw(page)
    red_ink = (180, 55, 35)
    for sp in spans:
        ch = sp["text"]
        fill = red_ink if (ch == "॥" or ch in "०१२३४५६७८९") else ink_rgb
        draw_x = sp.get("draw_x", sp["x0"])
        draw.text((draw_x, origin_y), ch, font=font, fill=fill)
    return np.array(ImageOps.grayscale(page))


def local_disagree(scan_gray: np.ndarray, rend_gray: np.ndarray, box: tuple[int, int, int, int]) -> float:
    h, w = scan_gray.shape
    x0, y0, x1, y1 = box
    x0 = max(0, x0 - CROP_PAD)
    y0 = max(0, y0 - CROP_PAD)
    x1 = min(w, x1 + CROP_PAD)
    y1 = min(h, y1 + CROP_PAD)
    if x1 - x0 < 3 or y1 - y0 < 3:
        return 1.0
    sm = vm.to_ink_mask(scan_gray[y0:y1, x0:x1])
    rm = vm.to_ink_mask(rend_gray[y0:y1, x0:x1])
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    sd = cv2.dilate(sm, k)
    rd = cv2.dilate(rm, k)
    typed_only = cv2.bitwise_and(rm, cv2.bitwise_not(sd))
    scan_only = cv2.bitwise_and(sm, cv2.bitwise_not(rd))
    area = max(1, (y1 - y0) * (x1 - x0))
    return float((typed_only.sum() + scan_only.sum()) / (255.0 * area))


def score_crop(scan_gray: np.ndarray, rend_gray: np.ndarray, box: tuple[int, int, int, int]) -> tuple[float, float]:
    """Return (score, residual_disagree) for a bbox."""
    h, w = scan_gray.shape
    x0, y0, x1, y1 = box
    x0 = max(0, x0 - CROP_PAD)
    y0 = max(0, y0 - CROP_PAD)
    x1 = min(w, x1 + CROP_PAD)
    y1 = min(h, y1 + CROP_PAD)
    if x1 - x0 < 3 or y1 - y0 < 3:
        return 0.0, 1.0
    sg = scan_gray[y0:y1, x0:x1]
    rg = rend_gray[y0:y1, x0:x1]
    sm = vm.to_ink_mask(sg)
    rm = vm.to_ink_mask(rg)
    iou = ink_iou(sm, rm)
    disagree = local_disagree(scan_gray, rend_gray, (x0, y0, x1, y1))
    agree = float(np.clip(1.0 - disagree * 4.0, 0.0, 1.0))
    th, tw = sg.shape
    scale = min(1.0, 72 / max(th, tw))
    if scale < 1:
        nw, nh = max(8, int(tw * scale)), max(8, int(th * scale))
        sg2 = cv2.resize(sg, (nw, nh), interpolation=cv2.INTER_AREA)
        rg2 = cv2.resize(rg, (nw, nh), interpolation=cv2.INTER_AREA)
    else:
        sg2, rg2 = sg, rg
    try:
        s = float(img_ops.structural_similarity(sg2, rg2, data_range=255))
    except Exception:
        s = 0.0
    n = max(0.0, ncc_score(sg2, rg2))
    score = float(0.35 * agree + 0.35 * max(0.0, s) + 0.20 * n + 0.10 * iou)
    return score, float(disagree)


def normalize_ink_patch(path: Path, size: int = 64) -> np.ndarray | None:
    if not path.exists():
        return None
    im = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if im is None or im.size < 4:
        return None
    _, bw = cv2.threshold(im, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ys, xs = np.where(bw > 0)
    if len(xs) < 4:
        return np.zeros((size, size), dtype=np.float32)
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    crop = bw[y0:y1, x0:x1]
    h, w = crop.shape
    scale = (size - 4) / max(h, w)
    nh, nw = max(1, int(h * scale)), max(1, int(w * scale))
    resized = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((size, size), dtype=np.float32)
    yoff = (size - nh) // 2
    xoff = (size - nw) // 2
    canvas[yoff : yoff + nh, xoff : xoff + nw] = resized.astype(np.float32) / 255.0
    return canvas


def load_glyph_bank(out_dir: Path) -> list[dict]:
    path = out_dir / "glyph_bank.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return list(data.get("entries") or [])
    except Exception:
        return []


def apply_glyph_bank_boost(aksharas: list[dict], out_dir: Path) -> int:
    """Boost scores when crop matches a same-label bank template."""
    entries = load_glyph_bank(out_dir)
    if not entries:
        return 0
    templates: list[tuple[str, np.ndarray]] = []
    for e in entries:
        p = Path(e["path"])
        if not p.is_absolute():
            p = ROOT / p
        patch = normalize_ink_patch(p)
        if patch is not None and e.get("text"):
            templates.append((e["text"], patch))
    if not templates:
        return 0
    boosted = 0
    for a in aksharas:
        crop_path = Path(a["crop"])
        if not crop_path.is_absolute():
            crop_path = ROOT / crop_path
        patch = normalize_ink_patch(crop_path)
        if patch is None:
            continue
        best_same, best_diff = -1.0, -1.0
        for text, tmpl in templates:
            sc = ncc_score(patch, tmpl)
            if text == a["text"]:
                best_same = max(best_same, sc)
            else:
                best_diff = max(best_diff, sc)
        a["bank_match_same"] = round(best_same, 4) if best_same >= 0 else None
        a["bank_match_diff"] = round(best_diff, 4) if best_diff >= 0 else None
        if best_same >= GLYPH_BANK_MATCH_THR:
            a["score"] = round(min(1.0, float(a["score"]) + GLYPH_BANK_BOOST), 4)
            a["bank_boost"] = True
            boosted += 1
        elif best_diff >= GLYPH_BANK_MATCH_THR and best_diff > best_same + 0.05:
            a["score"] = round(max(0.0, float(a["score"]) - 0.05), 4)
            a["bank_conflict"] = True
    return boosted


def update_glyph_bank_from_fixes(
    fixes: dict,
    aksharas_by_id: dict[str, dict],
    out_dir: Path,
) -> int:
    """Copy fixed crops into glyph_bank and update glyph_bank.json."""
    bank_dir = out_dir / "glyph_bank"
    bank_dir.mkdir(parents=True, exist_ok=True)
    entries = load_glyph_bank(out_dir)
    by_key = {(e.get("text"), e.get("source_id")): e for e in entries}
    added = 0
    for aid, new_text in fixes.items():
        if not new_text:
            continue
        a = aksharas_by_id.get(aid)
        if not a:
            continue
        src = Path(a.get("crop", ""))
        if not src.is_absolute():
            src = ROOT / src
        if not src.exists():
            continue
        dest_name = f"{aid}_{len(entries) + added}.png"
        dest = bank_dir / dest_name
        try:
            Image.open(src).convert("RGB").save(dest)
        except Exception:
            continue
        rel = f"verify_out/glyph_bank/{dest_name}"
        key = (new_text, aid)
        if key in by_key:
            by_key[key]["count"] = int(by_key[key].get("count", 1)) + 1
            by_key[key]["path"] = rel
            by_key[key]["text"] = new_text
        else:
            entry = {"text": new_text, "path": rel, "source_id": aid, "count": 1}
            entries.append(entry)
            by_key[key] = entry
            added += 1
    (out_dir / "glyph_bank.json").write_text(
        json.dumps({"entries": entries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return added


def is_punct_only(text: str) -> bool:
    t = (text or "").strip()
    return bool(t) and all(ch in PUNCT_CHARS or ch.isspace() for ch in t)


def assign_confidence(aksharas: list[dict]) -> None:
    scores = [a["score"] for a in aksharas]
    if not scores:
        return
    high_thr = float(np.percentile(scores, HIGH_PCTL))
    med_thr = float(np.percentile(scores, MED_PCTL))
    for a in aksharas:
        if a["score"] >= high_thr:
            a["confidence"] = "high"
        elif a["score"] >= med_thr:
            a["confidence"] = "medium"
        else:
            a["confidence"] = "low"


def compute_line_z(aksharas: list[dict]) -> None:
    by_line: dict[int, list[dict]] = {}
    for a in aksharas:
        by_line.setdefault(a["line"], []).append(a)
    for items in by_line.values():
        sc = np.array([x["score"] for x in items], dtype=np.float64)
        mean_l = float(sc.mean())
        std_l = float(sc.std() + 1e-6)
        for a in items:
            a["line_z"] = round(float((a["score"] - mean_l) / std_l), 4)


def flag_suspects_thorough(aksharas: list[dict]) -> None:
    """Mark every non-accepted akshara as suspect — miss-nothing coverage."""
    compute_line_z(aksharas)
    for a in aksharas:
        a["soft_suppress"] = False
        if a.get("accepted"):
            a["suspect"] = False
        else:
            a["suspect"] = True
            if a.get("confidence") == "high":
                a["confidence"] = "medium"


def flag_suspects_per_line(
    aksharas: list[dict],
    per_line_pct: float = PER_LINE_PCT,
    max_per_line: int = MAX_SUSPECTS_PER_LINE,
    score_floor: float = SCORE_FLOOR,
) -> None:
    """Pace mode: flag worst per-line % (capped), plus absolute floor."""
    by_line: dict[int, list[dict]] = {}
    for a in aksharas:
        a["suspect"] = False
        by_line.setdefault(a["line"], []).append(a)

    for li, items in by_line.items():
        sc = np.array([x["score"] for x in items], dtype=np.float64)
        mean_l = float(sc.mean())
        std_l = float(sc.std() + 1e-6)
        for a in items:
            a["line_z"] = round(float((a["score"] - mean_l) / std_l), 4)

        floor_ids = {a["id"] for a in items if a["score"] < score_floor}
        n = len(items)
        k = max(1, int(np.ceil(n * (per_line_pct / 100.0))))
        k = min(k, max_per_line, n)
        ranked = sorted(items, key=lambda x: (x["score"], x.get("line_z", 0.0)))
        pick = {a["id"] for a in ranked[:k]}
        pick |= floor_ids
        if len(pick) > max_per_line:
            pick_list = [a for a in items if a["id"] in pick]
            pick_list.sort(key=lambda x: (x["score"], x.get("line_z", 0.0)))
            pick = {a["id"] for a in pick_list[:max_per_line]}

        for a in items:
            if a.get("accepted"):
                a["suspect"] = False
                continue
            a["suspect"] = a["id"] in pick
            if a["suspect"] and a.get("confidence") == "high":
                a["confidence"] = "medium"


def flag_suspects(aksharas: list[dict], mode: str = VERIFY_MODE) -> None:
    if mode == "thorough":
        flag_suspects_thorough(aksharas)
    else:
        flag_suspects_per_line(aksharas)


def build_regions(aksharas: list[dict], mode: str = VERIFY_MODE) -> list[dict]:
    """Build residual-ranked review regions.

    Pace: one region per suspect akshara (clear 1:1 scan crop ↔ typed glyph).
    Thorough: chunk contiguous line runs into THOROUGH_CHUNK-sized spans (100% coverage).
    """
    by_line: dict[int, list[dict]] = {}
    for a in aksharas:
        if a.get("suspect") and not a.get("accepted") and not a.get("soft_suppress"):
            by_line.setdefault(a["line"], []).append(a)

    regions: list[dict] = []
    rid = 0

    def emit(li: int, run: list[dict]) -> None:
        nonlocal rid
        if not run:
            return
        regions.append(_region_from_run(rid, li, run, aksharas))
        rid += 1

    for li in sorted(by_line):
        items = sorted(by_line[li], key=lambda x: x["index"])
        if mode == "thorough":
            # Contiguous runs, then chunk so every akshara appears exactly once
            run: list[dict] = []
            for a in items:
                if not run or a["index"] <= run[-1]["index"] + 1:
                    run.append(a)
                else:
                    for i in range(0, len(run), THOROUGH_CHUNK):
                        emit(li, run[i : i + THOROUGH_CHUNK])
                    run = [a]
            for i in range(0, len(run), THOROUGH_CHUNK):
                emit(li, run[i : i + THOROUGH_CHUNK])
        else:
            # Pace: never glue adjacent suspects into a word-sized region
            for a in items:
                emit(li, [a])

    # Soft-suppress lone punctuation — pace mode only
    if mode != "thorough":
        kept: list[dict] = []
        for r in regions:
            if (
                r["n"] == 1
                and is_punct_only(r["text"])
                and float(r.get("mean_residual", 1.0)) < PUNCT_RESIDUAL_MAX
            ):
                r["soft_suppress"] = True
                for aid in r["akshara_ids"]:
                    for a in aksharas:
                        if a["id"] == aid:
                            a["soft_suppress"] = True
                            a["suspect"] = False
                continue
            kept.append(r)
        regions = kept

    regions.sort(
        key=lambda r: (-float(r.get("mean_residual", 0.0)), r["mean_score"], r["mean_z"], -r["n"])
    )
    for i, r in enumerate(regions):
        r["rank"] = i
    return regions


def _region_from_run(rid: int, line: int, run: list[dict], all_aks: list[dict]) -> dict:
    ids = [a["id"] for a in run]
    scores = [a["score"] for a in run]
    zs = [float(a.get("line_z", 0.0)) for a in run]
    residuals = [float(a.get("residual", 0.0)) for a in run]
    x0 = min(a["bbox"][0] for a in run)
    y0 = min(a["bbox"][1] for a in run)
    x1 = max(a["bbox"][2] for a in run)
    y1 = max(a["bbox"][3] for a in run)
    text = "".join(a["text"] for a in run)
    line_aks = sorted([a for a in all_aks if a["line"] == line], key=lambda x: x["index"])
    i0 = run[0]["index"]
    i1 = run[-1]["index"]
    ctx = "".join(
        a["text"] for a in line_aks if i0 - 2 <= a["index"] <= i1 + 2
    )
    return {
        "id": f"R{rid:03d}",
        "line": line,
        "akshara_ids": ids,
        "text": text,
        "context": ctx,
        "bbox": [int(x0), int(y0), int(x1), int(y1)],
        "mean_score": round(float(np.mean(scores)), 4),
        "min_score": round(float(min(scores)), 4),
        "mean_z": round(float(np.mean(zs)), 4),
        "mean_residual": round(float(np.mean(residuals)), 4),
        "n": len(run),
        "accepted": False,
        "hard_ink": False,
        "soft_suppress": False,
        # Assets filled by materialize_region_assets (never first-akshara-only)
        "crop": None,
        "rendered": None,
        "expected": None,
    }


def render_expected_glyph(text: str, out_path: Path, size: int = 72) -> None:
    """Render expected glyph(s); widen canvas for multi-akshara spans."""
    font = vm.pick_font(size)
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    bbox = probe.textbbox((0, 0), text or " ", font=font)
    tw, th = max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1])
    pad = 12
    w = max(size, tw + pad * 2)
    h = max(size, th + pad * 2)
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    x = (w - tw) // 2 - bbox[0]
    y = (h - th) // 2 - bbox[1]
    draw.text((x, y), text or " ", font=font, fill=(30, 24, 18))
    img.save(out_path)


def render_isolated_region_image(
    text: str,
    target_w: int = 200,
    target_h: int = 80,
    font_size: int | None = None,
) -> Image.Image:
    """Render a region's Devanagari text in complete isolation on manuscript parchment.

    Guarantees 0% neighbor character bleed while ensuring 100% of region glyphs and matras are visible.
    """
    w = max(120, target_w)
    h = max(60, target_h)
    bg_color = (244, 237, 225)  # manuscript parchment tone
    ink_color = (36, 26, 18)    # manuscript charcoal/brown ink

    if font_size is None:
        font_size = max(24, int(h * 0.60))
    font = vm.pick_font(font_size)

    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    bbox = probe.textbbox((0, 0), text or " ", font=font)
    tw = max(1, bbox[2] - bbox[0])
    th = max(1, bbox[3] - bbox[1])

    pad_x = 16
    pad_y = 10
    final_w = max(w, tw + pad_x * 2)
    final_h = max(h, th + pad_y * 2)

    patch = Image.new("RGB", (final_w, final_h), bg_color)
    draw = ImageDraw.Draw(patch)

    draw_x = (final_w - tw) // 2 - bbox[0]
    draw_y = (final_h - th) // 2 - bbox[1]
    draw.text((draw_x, draw_y), text or " ", font=font, fill=ink_color)
    return patch


def render_isolated_region(
    text: str,
    out_path: Path,
    target_wh: tuple[int, int] | None = None,
) -> None:
    tw = target_wh[0] if target_wh else 200
    th = target_wh[1] if target_wh else 80
    img = render_isolated_region_image(text, target_w=tw, target_h=th)
    img.save(out_path)


def materialize_region_assets(
    regions: list[dict],
    out_dir: Path,
    scan_rgb: np.ndarray | None = None,
    render_rgb: np.ndarray | None = None,
) -> None:
    """Write scan/rendered/expected crops for each region from its full bbox."""
    out_dir = Path(out_dir)
    regions_dir = out_dir / "regions"
    regions_dir.mkdir(exist_ok=True)
    if scan_rgb is None:
        sp = out_dir / "scan.jpg"
        if sp.exists():
            scan_rgb = np.array(Image.open(sp).convert("RGB"))
    if render_rgb is None:
        rp = out_dir / "rendered.jpg"
        if rp.exists():
            render_rgb = np.array(Image.open(rp).convert("RGB"))
    if scan_rgb is None:
        return
    h, w = scan_rgb.shape[:2]
    for r in regions:
        x0b, y0, x1b, y1 = [int(v) for v in r["bbox"]]
        # Exact scan crop strictly matching the region bounding box (no neighbor bleed)
        cx0, cy0 = max(0, x0b), max(0, y0)
        cx1, cy1 = min(w, x1b), min(h, y1)
        name = f"{r['id']}.png"
        crop = scan_rgb[cy0:cy1, cx0:cx1]
        if crop.size:
            Image.fromarray(crop).save(regions_dir / name)
        r["crop"] = f"verify_out/regions/{name}"

        # Clean isolated rendered image — zero neighbor characters on canvas
        rend_name = f"{r['id']}_rend.png"
        rend_path = regions_dir / rend_name
        box_w = max(1, x1b - x0b)
        box_h = max(1, y1 - y0)
        render_isolated_region(r.get("text") or "?", rend_path, target_wh=(box_w, box_h))
        r["rendered"] = f"verify_out/regions/{rend_name}"

        label = r["text"][:16] + ("…" if len(r.get("text") or "") > 16 else "")
        exp_path = regions_dir / f"{r['id']}_exp.png"
        render_expected_glyph(label or "?", exp_path, size=96)
        r["expected"] = f"verify_out/regions/{exp_path.name}"


def save_web_jpg(src: Path, max_side: int = WEB_MAX) -> Path:
    im = Image.open(src)
    im.thumbnail((max_side, int(max_side * 1.2)), Image.Resampling.LANCZOS)
    out = src.with_name(src.stem + "_web.jpg")
    im.save(out, quality=86, optimize=True)
    return out


def write_verify_js(data: dict, out_dir: Path) -> Path:
    path = out_dir / "verify_data.js"
    payload = json.dumps(data, ensure_ascii=False)
    path.write_text(f"window.VERIFY_DATA = {payload};\n", encoding="utf-8")
    return path


def load_session(out_dir: Path) -> dict:
    path = out_dir / "session.json"
    empty = {"accepted_ids": [], "hard_ink_ids": [], "fixes": {}, "typed_path": None}
    if not path.exists():
        return empty
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data.setdefault("hard_ink_ids", [])
        data.setdefault("accepted_ids", [])
        data.setdefault("fixes", {})
        return data
    except Exception:
        return empty


def apply_session(aksharas: list[dict], regions: list[dict], session: dict) -> None:
    accepted = set(session.get("accepted_ids") or [])
    fixes = session.get("fixes") or {}
    for a in aksharas:
        if a["id"] in fixes:
            a["text"] = fixes[a["id"]]
            a["accepted"] = True
            a["suspect"] = False
        elif a["id"] in accepted:
            a["accepted"] = True
            a["suspect"] = False
    for r in regions:
        ids = r["akshara_ids"]
        if ids and all(by_id_accepted(aksharas, i) for i in ids):
            r["accepted"] = True
        # refresh text from current aksharas
        amap = {a["id"]: a for a in aksharas}
        r["text"] = "".join(amap[i]["text"] for i in ids if i in amap)


def by_id_accepted(aksharas: list[dict], aid: str) -> bool:
    for a in aksharas:
        if a["id"] == aid:
            return bool(a.get("accepted") or not a.get("suspect"))
    return False


def rebuild_typed_from_aksharas(
    raw_lines: list[str],
    content: list[str],
    aksharas: list[dict],
) -> str:
    """Rebuild typed file text: replace manuscriptized nonempty lines with current akshara join."""
    # Map content index -> rebuilt string
    rebuilt: dict[int, str] = {}
    by_line: dict[int, list[dict]] = {}
    for a in aksharas:
        by_line.setdefault(a["line"], []).append(a)
    for li, items in by_line.items():
        items = sorted(items, key=lambda x: x["index"])
        rebuilt[li] = "".join(x["text"] for x in items)

    # Walk raw lines, replace nonempty manuscriptized ones in order
    out_lines: list[str] = []
    ci = 0
    for raw in raw_lines:
        ms = vm.manuscriptize_line(raw)
        if not ms:
            out_lines.append(raw)
            continue
        if ci in rebuilt:
            # Prefer keeping original spacing/hyphen style when possible:
            # if manuscriptize stripped spaces, write continuous form for that line.
            out_lines.append(rebuilt[ci])
        else:
            out_lines.append(raw)
        ci += 1
    return "\n".join(out_lines) + ("\n" if raw_lines and not raw_lines[-1].endswith("\n") else "")


def save_corrections_payload(
    payload: dict,
    out_dir: Path | None = None,
    typed_path: Path | None = None,
    scan_path: str | Path | None = None,
) -> dict:
    """Persist session + corrected typed text from UI export payload."""
    out_dir = Path(out_dir or OUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    typed_path = Path(typed_path or payload.get("typed_path") or TYPED_PATH)

    accepted_ids = list(payload.get("accepted_ids") or [])
    hard_ink_ids = list(payload.get("hard_ink_ids") or [])
    fixes = dict(payload.get("fixes") or {})
    typed_lines = payload.get("typed_lines") or []

    session = {
        "accepted_ids": accepted_ids,
        "hard_ink_ids": hard_ink_ids,
        "fixes": fixes,
        "typed_path": str(typed_path),
        "scan_path": str(scan_path) if scan_path else payload.get("scan_path"),
    }
    (out_dir / "session.json").write_text(
        json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Rebuild from typed_lines if provided
    if typed_lines:
        corrected_lines = []
        for line in typed_lines:
            corrected_lines.append("".join(a["text"] for a in line.get("aksharas", [])))
        # Merge into original file structure when possible
        if typed_path.exists():
            raw = vm.load_typed_lines(typed_path)
            out: list[str] = []
            ci = 0
            for raw_ln in raw:
                if not vm.manuscriptize_line(raw_ln):
                    out.append(raw_ln)
                else:
                    if ci < len(corrected_lines):
                        out.append(corrected_lines[ci])
                    else:
                        out.append(raw_ln)
                    ci += 1
            text = "\n".join(out) + "\n"
        else:
            text = "\n".join(corrected_lines) + "\n"
    else:
        text = typed_path.read_text(encoding="utf-8") if typed_path.exists() else ""

    # Generate image_name_Transcription.txt matching scan image
    scan_ref = scan_path or payload.get("scan_path") or payload.get("scan")
    if not scan_ref and (out_dir / "verify_data.json").exists():
        try:
            v_data = json.loads((out_dir / "verify_data.json").read_text(encoding="utf-8"))
            scan_ref = v_data.get("scan")
        except Exception:
            pass
    base_name = get_image_base_name(scan_ref) if scan_ref else "typed"
    named_transcription = out_dir / f"{base_name}_Transcription.txt"
    named_transcription.write_text(text, encoding="utf-8")

    corrected_path = out_dir / "typed_corrected.txt"
    corrected_path.write_text(text, encoding="utf-8")
    if typed_path:
        typed_path.write_text(text, encoding="utf-8")

    # Refresh verify_data accepted flags if present
    vjson = out_dir / "verify_data.json"
    bank_added = 0
    if vjson.exists():
        data = json.loads(vjson.read_text(encoding="utf-8"))
        amap = {a["id"]: a for a in data.get("aksharas", [])}
        for aid, new_t in fixes.items():
            if aid in amap:
                amap[aid]["text"] = new_t
                amap[aid]["accepted"] = True
                amap[aid]["suspect"] = False
        for aid in accepted_ids:
            if aid in amap:
                amap[aid]["accepted"] = True
                amap[aid]["suspect"] = False
        for aid in hard_ink_ids:
            if aid in amap:
                amap[aid]["accepted"] = True
                amap[aid]["hard_ink"] = True
                amap[aid]["suspect"] = False
        for line in data.get("typed_lines", []):
            for a in line.get("aksharas", []):
                if a["id"] in amap:
                    a["text"] = amap[a["id"]]["text"]
                    a["suspect"] = amap[a["id"]]["suspect"]
                    a["accepted"] = amap[a["id"]].get("accepted", False)
        bank_added = update_glyph_bank_from_fixes(fixes, amap, out_dir)
        vmode = (data.get("thresholds") or {}).get("mode") or VERIFY_MODE
        flag_suspects(data.get("aksharas", []), mode=vmode)
        for line in data.get("typed_lines", []):
            for a in line.get("aksharas", []):
                if a["id"] in amap:
                    a["text"] = amap[a["id"]]["text"]
                    a["suspect"] = amap[a["id"]]["suspect"]
                    a["accepted"] = amap[a["id"]].get("accepted", False)
        data["regions"] = build_regions(data.get("aksharas", []), mode=vmode)
        materialize_region_assets(data["regions"], out_dir)
        data["summary"]["suspects"] = sum(
            1 for a in data.get("aksharas", []) if a.get("suspect") and not a.get("accepted")
        )
        data["summary"]["regions"] = len(data["regions"])
        data["summary"]["glyph_bank"] = len(load_glyph_bank(out_dir))
        data["suspect_ids"] = [
            a["id"] for a in data.get("aksharas", []) if a.get("suspect") and not a.get("accepted")
        ]
        vjson.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        write_verify_js(data, out_dir)
    elif fixes:
        bank_added = update_glyph_bank_from_fixes(fixes, {}, out_dir)

    return {
        "session": str(out_dir / "session.json"),
        "typed_corrected": str(corrected_path),
        "typed_path": str(typed_path),
        "accepted": len(accepted_ids),
        "hard_ink": len(hard_ink_ids),
        "fixes": len(fixes),
        "glyph_bank_added": bank_added,
        "glyph_bank_size": len(load_glyph_bank(out_dir)),
    }


def apply_session_to_verify_files(out_dir: Path | None = None) -> int:
    """Merge session.json accepted/fixes into verify_data for UI reload."""
    out_dir = Path(out_dir or OUT_DIR)
    session = load_session(out_dir)
    vjson = out_dir / "verify_data.json"
    if not vjson.exists():
        return 0
    if (
        not session.get("accepted_ids")
        and not session.get("fixes")
        and not session.get("hard_ink_ids")
    ):
        return 0
    data = json.loads(vjson.read_text(encoding="utf-8"))
    fixes = session.get("fixes") or {}
    accepted = set(session.get("accepted_ids") or [])
    hard_ink = set(session.get("hard_ink_ids") or [])
    n = 0
    for a in data.get("aksharas", []):
        if a["id"] in fixes:
            a["text"] = fixes[a["id"]]
            a["accepted"] = True
            a["suspect"] = False
            n += 1
        elif a["id"] in accepted or a["id"] in hard_ink:
            a["accepted"] = True
            a["suspect"] = False
            if a["id"] in hard_ink:
                a["hard_ink"] = True
            n += 1
    for line in data.get("typed_lines", []):
        for a in line.get("aksharas", []):
            full = next((x for x in data["aksharas"] if x["id"] == a["id"]), None)
            if full:
                a["text"] = full["text"]
                a["suspect"] = full["suspect"]
                a["accepted"] = full.get("accepted", False)
    vmode = (data.get("thresholds") or {}).get("mode") or VERIFY_MODE
    flag_suspects(data.get("aksharas", []), mode=vmode)
    for line in data.get("typed_lines", []):
        for a in line.get("aksharas", []):
            full = next((x for x in data["aksharas"] if x["id"] == a["id"]), None)
            if full:
                a["suspect"] = full["suspect"]
                a["accepted"] = full.get("accepted", False)
    data["regions"] = build_regions(data.get("aksharas", []), mode=vmode)
    materialize_region_assets(data["regions"], out_dir)
    data["summary"]["suspects"] = sum(
        1 for a in data.get("aksharas", []) if a.get("suspect") and not a.get("accepted")
    )
    data["summary"]["regions"] = len(data["regions"])
    data["suspect_ids"] = [
        a["id"] for a in data.get("aksharas", []) if a.get("suspect") and not a.get("accepted")
    ]
    vjson.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    write_verify_js(data, out_dir)
    return n


def run_verify(
    scan_path: str | Path | None = None,
    typed_path: str | Path | None = None,
    out_dir: str | Path | None = None,
    progress_cb: ProgressCb = None,
    keep_session: bool = False,
    mode: str | None = None,
) -> dict:
    scan_path = Path(scan_path or SCAN_PATH)
    typed_path = Path(typed_path or TYPED_PATH)
    out_dir = Path(out_dir or OUT_DIR)
    vmode = (mode or VERIFY_MODE).lower().strip()
    if vmode not in ("thorough", "pace"):
        vmode = VERIFY_MODE
    out_dir.mkdir(parents=True, exist_ok=True)
    crops_dir = out_dir / "crops"
    glyphs_dir = out_dir / "expected"
    crops_dir.mkdir(parents=True, exist_ok=True)
    glyphs_dir.mkdir(parents=True, exist_ok=True)

    # Fresh verify clears prior session unless keep_session
    session_path = out_dir / "session.json"
    if not keep_session and session_path.exists():
        session_path.unlink()

    _progress(progress_cb, "Loading scan + typed text…")
    raw_lines = vm.load_typed_lines(typed_path)
    typed_full = typed_path.read_text(encoding="utf-8")
    content = prepare_typed_lines(raw_lines)

    scan_rgb = np.array(Image.open(scan_path).convert("RGB"))
    scan_gray = cv2.cvtColor(scan_rgb, cv2.COLOR_RGB2GRAY)
    h, w = scan_gray.shape

    _progress(progress_cb, "Blanking manuscript page…")
    blank = vm.blank_manuscript_page(scan_rgb, scan_gray)
    col_x0, col_x1 = vm.detect_text_columns(scan_gray)
    baselines = vm.detect_line_baselines(scan_gray, col_x0, col_x1)
    usable = [b for b in baselines if b["height"] >= 36] or baselines
    ink = vm.sample_ink_color(scan_rgb, scan_gray)

    n_pair = min(len(content), len(usable))
    _progress(
        progress_cb,
        f"Elastic-aligning {n_pair} typed lines to {len(usable)} scan baselines…",
    )

    # Composite render for overview (elastic per line)
    render_rgb = blank.copy()
    aksharas: list[dict] = []
    scores_all: list[float] = []
    line_meta: list[dict] = []

    for li in range(n_pair):
        text = content[li]
        b = usable[li]
        font, ox, oy, elast, spans, ink_ext = layout_line_elastic(
            text, b, col_x0, col_x1, scan_gray
        )
        # Draw onto working render for overview
        line_rend = render_aligned_line(blank, text, font, spans, oy, ink)
        # Paste ink from line_rend onto render_rgb where darker
        lg = line_rend
        darker = lg < cv2.cvtColor(render_rgb, cv2.COLOR_RGB2GRAY)
        render_rgb = render_rgb.copy()
        # blend: take line render pixels where line has ink
        line_mask = vm.to_ink_mask(lg) > 0
        render_rgb[line_mask] = np.array(Image.fromarray(line_rend).convert("RGB"))[line_mask]

        x_shift, y_shift, x_corr = best_line_xy_shift(
            scan_gray, line_rend, b["y_top"], b["y_bot"], col_x0, col_x1
        )
        # Apply shifts to span boxes for scoring; also shift rendered reference
        shifted_rend = line_rend
        if x_shift or y_shift:
            M = np.float32([[1, 0, x_shift], [0, 1, y_shift]])
            shifted_rend = cv2.warpAffine(
                line_rend, M, (w, h), flags=cv2.INTER_NEAREST,
                borderMode=cv2.BORDER_CONSTANT, borderValue=255,
            )

        line_meta.append(
            {
                "line": li,
                "elastic_scale": round(elast, 4),
                "x_shift": x_shift,
                "y_shift": y_shift,
                "x_corr": round(x_corr, 4),
                "ink_extent": list(ink_ext),
            }
        )
        _progress(
            progress_cb,
            f"Scoring line {li + 1}/{n_pair} "
            f"({len(spans)} aks, scale {elast:.2f}, dx {x_shift}, dy {y_shift}, corr {x_corr:.2f})…",
        )

        for sp in spans:
            x0b = max(0, min(w - 1, sp["x0"] + x_shift))
            x1b = max(x0b + 1, min(w, sp["x1"] + x_shift))
            y0 = max(0, min(h - 1, sp["y0"] + y_shift))
            y1 = max(y0 + 1, min(h, sp["y1"] + y_shift))
            # clamp to baseline band
            y0 = max(0, min(y0, b["y_top"] - 4 + y_shift))
            y1 = min(h, max(y1, b["y_bot"] + 4 + y_shift))
            score, residual = score_crop(scan_gray, shifted_rend, (x0b, y0, x1b, y1))
            scores_all.append(score)
            aid = f"L{li:02d}A{sp['index']:03d}"
            crop_name = f"{aid}.png"
            pad = CROP_PAD + 2
            cx0, cy0 = max(0, x0b - pad), max(0, y0 - pad)
            cx1, cy1 = min(w, x1b + pad), min(h, y1 + pad)
            crop = scan_rgb[cy0:cy1, cx0:cx1]
            if crop.size:
                Image.fromarray(crop).save(crops_dir / crop_name)
            glyph_name = f"{aid}.png"
            render_expected_glyph(sp["text"], glyphs_dir / glyph_name)
            i = sp["index"]
            ctx = "".join(s["text"] for s in spans[max(0, i - 2) : i + 3])
            aksharas.append(
                {
                    "id": aid,
                    "line": li,
                    "index": i,
                    "text": sp["text"],
                    "bbox": [int(x0b), int(y0), int(x1b), int(y1)],
                    "score": round(score, 4),
                    "residual": round(residual, 4),
                    "confidence": "low",
                    "suspect": False,
                    "accepted": False,
                    "hard_ink": False,
                    "soft_suppress": False,
                    "crop": f"verify_out/crops/{crop_name}",
                    "expected": f"verify_out/expected/{glyph_name}",
                    "context": ctx,
                    "x_shift": x_shift,
                    "y_shift": y_shift,
                    "elastic_scale": round(elast, 4),
                    "line_z": 0.0,
                }
            )

    bank_boosts = apply_glyph_bank_boost(aksharas, out_dir)
    if bank_boosts:
        _progress(progress_cb, f"Glyph bank boosted {bank_boosts} aksharas…")
        # refresh scores_all for summary
        scores_all = [a["score"] for a in aksharas]

    assign_confidence(aksharas)

    if keep_session:
        session = load_session(out_dir)
        hard_ink = set(session.get("hard_ink_ids") or [])
        for a in aksharas:
            if a["id"] in (session.get("fixes") or {}):
                a["text"] = session["fixes"][a["id"]]
                a["accepted"] = True
                a["suspect"] = False
            elif a["id"] in set(session.get("accepted_ids") or []) or a["id"] in hard_ink:
                a["accepted"] = True
                a["suspect"] = False
                if a["id"] in hard_ink:
                    a["hard_ink"] = True

    flag_suspects(aksharas, mode=vmode)
    thr = SCORE_FLOOR
    regions = build_regions(aksharas, mode=vmode)
    suspects = [a for a in aksharas if a["suspect"] and not a["accepted"]]
    _progress(
        progress_cb,
        f"{vmode.title()} — {len(suspects)} aksharas → {len(regions)} regions"
        f" (bank {len(load_glyph_bank(out_dir))})…",
    )

    # Overlay: region boxes (prefer) else suspect boxes
    overlay = scan_rgb.copy()
    for r in regions:
        x0b, y0, x1b, y1 = r["bbox"]
        color = (224, 122, 95) if r["mean_score"] < thr else (233, 196, 106)
        cv2.rectangle(overlay, (x0b, y0), (x1b, y1), color, 2)
        cv2.putText(
            overlay, r["id"], (x0b, max(20, y0 - 6)),
            cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA,
        )

    Image.fromarray(scan_rgb).save(out_dir / "scan.jpg", quality=92)
    Image.fromarray(render_rgb).save(out_dir / "rendered.jpg", quality=92)
    Image.fromarray(overlay).save(out_dir / "overlay.jpg", quality=90)

    materialize_region_assets(regions, out_dir, scan_rgb=scan_rgb, render_rgb=render_rgb)

    scan_web = save_web_jpg(out_dir / "scan.jpg")
    overlay_web = save_web_jpg(out_dir / "overlay.jpg")
    rend_web = save_web_jpg(out_dir / "rendered.jpg")

    def rel(p: Path) -> str:
        try:
            return str(p.relative_to(ROOT)).replace("\\", "/")
        except ValueError:
            return str(p)

    typed_lines_out = []
    for li in range(n_pair):
        line_aks = [a for a in aksharas if a["line"] == li]
        typed_lines_out.append(
            {
                "line": li,
                "text": content[li],
                "aksharas": [
                    {
                        "id": a["id"],
                        "text": a["text"],
                        "suspect": a["suspect"],
                        "score": a["score"],
                        "accepted": a["accepted"],
                    }
                    for a in line_aks
                ],
            }
        )

    high_n = sum(1 for a in aksharas if a["confidence"] == "high")
    med_n = sum(1 for a in aksharas if a["confidence"] == "medium")
    low_n = sum(1 for a in aksharas if a["confidence"] == "low")
    nonzero_shift = sum(1 for m in line_meta if m["x_shift"] or m["y_shift"])

    data = {
        "mode": "verify",
        "scan": scan_path.name,
        "typed": typed_path.name,
        "typed_path": str(typed_path),
        "canvas": {"width": w, "height": h},
        "text_box": {"x0": col_x0, "x1": col_x1},
        "scan_web": rel(scan_web),
        "overlay_web": rel(overlay_web),
        "rendered_web": rel(rend_web),
        "typed_text": typed_full,
        "typed_lines": typed_lines_out,
        "aksharas": aksharas,
        "regions": regions,
        "suspect_ids": [a["id"] for a in suspects],
        "line_meta": line_meta,
        "thresholds": {
            "mode": vmode,
            "thorough": vmode == "thorough",
            "score_floor": SCORE_FLOOR,
            "per_line_pct": PER_LINE_PCT,
            "max_suspects_per_line": MAX_SUSPECTS_PER_LINE,
            "thorough_chunk": THOROUGH_CHUNK,
            "high_percentile": HIGH_PCTL,
            "medium_percentile": MED_PCTL,
            "slider": {
                "pct_min": SLIDER_PCT_MIN,
                "pct_max": SLIDER_PCT_MAX,
                "cap_min": SLIDER_CAP_MIN,
                "cap_max": SLIDER_CAP_MAX,
                "default_pct": PER_LINE_PCT,
                "default_cap": MAX_SUSPECTS_PER_LINE,
            },
        },
        "summary": {
            "typed_lines": n_pair,
            "scan_baselines": len(usable),
            "aksharas": len(aksharas),
            "suspects": len(suspects),
            "regions": len(regions),
            "verify_mode": vmode,
            "high_conf": high_n,
            "medium_conf": med_n,
            "low_conf": low_n,
            "mean_score": round(float(np.mean(scores_all)), 4) if scores_all else 0,
            "lines_with_shift": nonzero_shift,
            "glyph_bank": len(load_glyph_bank(out_dir)),
            "bank_boosts": bank_boosts,
        },
        "method": (
            "Typed-first elastic align + residual-ranked regions; "
            f"mode={vmode} (thorough=all aksharas, pace=capped+soft-suppress); "
            "Stage-1 glyph bank NCC boost from Fixes."
        ),
    }

    (out_dir / "verify_data.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_verify_js(data, out_dir)

    suspects_export = [
        {
            "id": a["id"],
            "line": a["line"],
            "text": a["text"],
            "score": a["score"],
            "context": a["context"],
            "bbox": a["bbox"],
        }
        for a in suspects
    ]
    (out_dir / "suspects.json").write_text(
        json.dumps(suspects_export, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    regions_export = [
        {
            "id": r["id"],
            "line": r["line"],
            "text": r["text"],
            "mean_score": r["mean_score"],
            "n": r["n"],
            "akshara_ids": r["akshara_ids"],
            "context": r["context"],
        }
        for r in regions
    ]
    (out_dir / "regions.json").write_text(
        json.dumps(regions_export, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines_txt = ["id\tline\tn\tmean_score\ttext\tcontext"]
    for r in regions_export:
        ctx = re.sub(r"\s+", " ", r["context"])
        lines_txt.append(
            f"{r['id']}\t{r['line']}\t{r['n']}\t{r['mean_score']}\t{r['text']}\t{ctx}"
        )
    (out_dir / "suspects.tsv").write_text("\n".join(lines_txt) + "\n", encoding="utf-8")

    # Generate image_name_Transcription.txt in output directory
    base_name = get_image_base_name(scan_path)
    transcription_file = out_dir / f"{base_name}_Transcription.txt"
    transcription_file.write_text(typed_full, encoding="utf-8")

    _progress(
        progress_cb,
        f"Done — {len(regions)} regions / {len(suspects)} suspects / {len(aksharas)} aksharas "
        f"(mean {data['summary']['mean_score']}, shifts on {nonzero_shift} lines)",
    )
    return {
        "out_dir": str(out_dir),
        "verify_js": str(out_dir / "verify_data.js"),
        "transcription_txt": str(transcription_file),
        "summary": data["summary"],
        "data": data,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Typed-first manuscript verification")
    ap.add_argument("--scan", default=str(SCAN_PATH))
    ap.add_argument("--typed", default=str(TYPED_PATH))
    ap.add_argument("--out", default=str(OUT_DIR))
    ap.add_argument("--keep-session", action="store_true")
    ap.add_argument(
        "--mode",
        choices=("thorough", "pace"),
        default=VERIFY_MODE,
        help="thorough = clear every akshara (default); pace = capped skim",
    )
    ap.add_argument(
        "--pace",
        action="store_true",
        help="Shortcut for --mode pace",
    )
    args = ap.parse_args()
    mode = "pace" if args.pace else args.mode
    run_verify(args.scan, args.typed, args.out, keep_session=args.keep_session, mode=mode)


if __name__ == "__main__":
    main()
