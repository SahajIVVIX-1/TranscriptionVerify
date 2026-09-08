"""Lightweight image helpers (numpy/cv2 only) — no scipy/skimage.

Used so the Windows .exe does not need SciPy/scikit-image (they pull unittest
and break under PyInstaller excludes / incomplete collects).
"""

from __future__ import annotations

import numpy as np


def uniform_filter1d(arr: np.ndarray, size: int = 5) -> np.ndarray:
    """Moving average along the last axis (1-D)."""
    x = np.asarray(arr, dtype=np.float64).ravel()
    n = max(1, int(size))
    if n <= 1 or x.size == 0:
        return x.astype(np.float64, copy=False)
    if n % 2 == 0:
        n += 1
    kernel = np.ones(n, dtype=np.float64) / n
    # reflect pad so edges behave like scipy.ndimage.uniform_filter1d
    pad = n // 2
    xp = np.pad(x, pad, mode="reflect")
    return np.convolve(xp, kernel, mode="valid")


def find_peaks(
    x: np.ndarray,
    height: float | None = None,
    distance: int = 1,
    prominence: float | None = None,
) -> tuple[np.ndarray, dict]:
    """Minimal local-maxima finder compatible with our call sites."""
    y = np.asarray(x, dtype=np.float64).ravel()
    if y.size < 3:
        return np.array([], dtype=np.int64), {}
    cand = np.where((y[1:-1] >= y[:-2]) & (y[1:-1] >= y[2:]))[0] + 1
    if height is not None:
        cand = cand[y[cand] >= float(height)]
    if prominence is not None and cand.size:
        keep = []
        for i in cand.tolist():
            left = y[max(0, i - 30) : i].min() if i > 0 else y[i]
            right = y[i + 1 : min(y.size, i + 31)].min() if i + 1 < y.size else y[i]
            if y[i] - max(left, right) >= float(prominence) or y[i] - min(left, right) >= float(
                prominence
            ):
                # keep if peak stands out vs nearby valley
                if y[i] - min(float(left), float(right)) >= float(prominence) * 0.5:
                    keep.append(i)
        cand = np.array(keep, dtype=np.int64)
    # enforce minimum distance (keep highest peaks first)
    dist = max(1, int(distance))
    if cand.size and dist > 1:
        order = cand[np.argsort(y[cand])[::-1]]
        selected: list[int] = []
        for i in order.tolist():
            if all(abs(i - j) >= dist for j in selected):
                selected.append(i)
        cand = np.array(sorted(selected), dtype=np.int64)
    return cand.astype(np.int64), {}


def structural_similarity(img_a: np.ndarray, img_b: np.ndarray, data_range: float = 255.0) -> float:
    """SSIM for 2-D grayscale arrays (single score, full image)."""
    a = np.asarray(img_a, dtype=np.float64)
    b = np.asarray(img_b, dtype=np.float64)
    if a.shape != b.shape or a.size < 4:
        return 0.0
    dr = float(data_range) if data_range else 255.0
    c1 = (0.01 * dr) ** 2
    c2 = (0.03 * dr) ** 2
    mu_a = a.mean()
    mu_b = b.mean()
    var_a = a.var()
    var_b = b.var()
    cov = ((a - mu_a) * (b - mu_b)).mean()
    num = (2 * mu_a * mu_b + c1) * (2 * cov + c2)
    den = (mu_a**2 + mu_b**2 + c1) * (var_a + var_b + c2)
    if den <= 1e-12:
        return 1.0 if abs(mu_a - mu_b) < 1e-6 else 0.0
    return float(np.clip(num / den, -1.0, 1.0))
