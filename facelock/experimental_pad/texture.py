"""Texture/frequency heuristics for 2D IR frames (weak, experimental).

These can sometimes flag flat prints/screens but are NOT reliable anti-spoofing.
"""

from __future__ import annotations

import numpy as np

from .types import FrameObservation, LivenessSignal
from .validation import face_roi, validate_sequence


def _laplacian_var(gray: np.ndarray) -> float:
    g = gray.astype(np.float32)
    # simple 3x3 laplacian
    k = (
        -4 * g[1:-1, 1:-1]
        + g[:-2, 1:-1]
        + g[2:, 1:-1]
        + g[1:-1, :-2]
        + g[1:-1, 2:]
    )
    return float(np.var(k)) if k.size else 0.0


def _high_freq_ratio(gray: np.ndarray) -> float:
    g = gray.astype(np.float32)
    g = g - np.mean(g)
    # small crop/resize for stable cost
    h, w = g.shape
    h2 = min(h, 128)
    w2 = min(w, 128)
    g = g[:h2, :w2]
    f = np.fft.rfft2(g)
    mag = np.abs(f)
    total = float(np.sum(mag)) + 1e-9
    hf = mag.copy()
    hf[: max(1, h2 // 8), : max(1, w2 // 8)] = 0.0
    return float(np.sum(hf) / total)


def analyze_texture(observations: list[FrameObservation], *, now_ns: int | None = None) -> LivenessSignal:
    ok, reason = validate_sequence(observations, now_ns=now_ns)
    if not ok:
        return LivenessSignal("texture", False, None, None, reason)
    if len(observations) < 2:
        return LivenessSignal("texture", False, None, None, "INSUFFICIENT_FRAMES", {"count": len(observations)})

    laps = []
    hfrs = []
    stds = []
    for obs in observations:
        roi = face_roi(obs.gray, obs.face_box)
        if roi.shape[0] < 32 or roi.shape[1] < 32:
            continue
        laps.append(_laplacian_var(roi))
        hfrs.append(_high_freq_ratio(roi))
        stds.append(float(np.std(roi.astype(np.float32))))
    if not laps:
        return LivenessSignal("texture", False, None, None, "NO_VALID_ROI")

    details = {
        "count": len(laps),
        "lap_var_mean": float(np.mean(laps)),
        "lap_var_min": float(np.min(laps)),
        "hf_ratio_mean": float(np.mean(hfrs)),
        "std_mean": float(np.mean(stds)),
    }
    # Very low texture can indicate blur/flat print/screen defocus but also poor focus.
    very_flat = details["lap_var_mean"] < 5.0 and details["std_mean"] < 6.0
    # Extremely high periodic HF can be suspicious for screen moire, but unreliable on 640x360 IR.
    moire_suspect = details["hf_ratio_mean"] > 0.85 and details["lap_var_mean"] > 500.0
    if very_flat:
        return LivenessSignal("texture", True, 0.1, False, "TEXTURE_TOO_FLAT", details)
    if moire_suspect:
        return LivenessSignal("texture", True, 0.35, None, "HIGH_FREQ_PATTERN_SUSPECT", details)
    return LivenessSignal("texture", True, 0.65, True, "TEXTURE_OK", details)
