"""IR illumination/texture statistics (weak signals, 2D only)."""

from __future__ import annotations

import numpy as np

from .types import FrameObservation, LivenessSignal
from .validation import face_roi, validate_sequence


def analyze_ir(observations: list[FrameObservation], *, now_ns: int | None = None) -> LivenessSignal:
    ok, reason = validate_sequence(observations, now_ns=now_ns)
    if not ok:
        return LivenessSignal("ir_analysis", False, None, None, reason)
    if len(observations) < 3:
        return LivenessSignal("ir_analysis", False, None, None, "INSUFFICIENT_FRAMES", {"count": len(observations)})

    means = []
    stds = []
    face_means = []
    bg_means = []
    sat_ratios = []
    for obs in observations:
        g = obs.gray.astype(np.float32)
        means.append(float(np.mean(g)))
        stds.append(float(np.std(g)))
        roi = face_roi(g, obs.face_box)
        face_means.append(float(np.mean(roi)))
        # background: outside center box
        h, w = g.shape
        mask = np.ones_like(g, dtype=bool)
        y0, y1 = h // 4, 3 * h // 4
        x0, x1 = w // 4, 3 * w // 4
        mask[y0:y1, x0:x1] = False
        bg = g[mask]
        bg_means.append(float(np.mean(bg)) if bg.size else 0.0)
        sat_ratios.append(float(np.mean((g <= 2) | (g >= 253))))

    means_a = np.array(means, dtype=np.float32)
    details = {
        "count": len(observations),
        "global_mean_mean": float(np.mean(means_a)),
        "global_mean_range": float(np.max(means_a) - np.min(means_a)),
        "global_std_mean": float(np.mean(stds)),
        "face_mean_mean": float(np.mean(face_means)),
        "bg_mean_mean": float(np.mean(bg_means)),
        "face_bg_delta": float(np.mean(np.array(face_means) - np.array(bg_means))),
        "sat_ratio_mean": float(np.mean(sat_ratios)),
    }

    # Pulsed IR on this Dynabook causes bright/dark alternation; this is expected.
    pulsed = details["global_mean_range"] >= 8.0
    too_dark = details["global_mean_mean"] < 10.0
    saturated = details["sat_ratio_mean"] > 0.35
    flat = details["global_std_mean"] < 5.0

    if too_dark:
        return LivenessSignal("ir_analysis", True, 0.0, False, "IR_TOO_DARK", details)
    if saturated:
        return LivenessSignal("ir_analysis", True, 0.1, False, "IR_OVER_SATURATED", details)
    # Flat/washed frames can happen on some displays/prints but also bad exposure; weak only.
    score = 0.6
    if pulsed:
        details["pulsed_ir_observed"] = True
        score += 0.1
    if flat:
        score -= 0.2
    details["pulsed_ir_observed"] = pulsed
    reason = "IR_FLAT_SUSPICIOUS" if flat else "IR_STATS_OK"
    return LivenessSignal("ir_analysis", True, max(0.0, min(1.0, score)), (not flat), reason, details)
