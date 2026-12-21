"""Temporal consistency analysis for 2D-IR frames.

Detects frozen/repeated frames and gross temporal anomalies. Not proof of life.
"""

from __future__ import annotations

import numpy as np

from .types import FrameObservation, LivenessSignal
from .validation import face_roi, validate_sequence


def _frame_signature(gray: np.ndarray) -> float:
    roi = gray.astype(np.float32)
    # downsample deterministically for cheap similarity
    small = roi[::16, ::16]
    return float(np.mean(small))


def analyze_temporal(observations: list[FrameObservation], *, now_ns: int | None = None) -> LivenessSignal:
    ok, reason = validate_sequence(observations, now_ns=now_ns)
    if not ok:
        return LivenessSignal("temporal", False, None, None, reason)
    if len(observations) < 4:
        return LivenessSignal("temporal", False, None, None, "INSUFFICIENT_FRAMES", {"count": len(observations)})

    means = []
    diffs = []
    face_diffs = []
    prev = None
    prev_face = None
    for obs in observations:
        g = obs.gray.astype(np.float32)
        means.append(float(np.mean(g)))
        face = face_roi(g, obs.face_box).astype(np.float32)
        if prev is not None:
            diffs.append(float(np.mean(np.abs(g - prev))))
        if prev_face is not None and face.shape == prev_face.shape:
            face_diffs.append(float(np.mean(np.abs(face - prev_face))))
        prev = g
        prev_face = face

    if not diffs:
        return LivenessSignal("temporal", False, None, None, "INSUFFICIENT_DIFFS")

    diff_arr = np.array(diffs, dtype=np.float32)
    mean_diff = float(np.mean(diff_arr))
    min_diff = float(np.min(diff_arr))
    max_diff = float(np.max(diff_arr))
    # repeated/frozen frames: very low global and face motion
    frozen = mean_diff < 0.08 and (not face_diffs or float(np.mean(face_diffs)) < 0.08)
    # abrupt jumps can indicate stream glitches/replay splices (weak signal only)
    jumpy = max_diff > 60.0 and float(np.std(diff_arr)) > 20.0
    # IR pulsed illumination causes periodic global intensity changes; allow that.
    mean_arr = np.array(means, dtype=np.float32)
    intensity_range = float(np.max(mean_arr) - np.min(mean_arr))

    passed = (not frozen)
    details = {
        "count": len(observations),
        "mean_diff": mean_diff,
        "min_diff": min_diff,
        "max_diff": max_diff,
        "mean_face_diff": float(np.mean(face_diffs)) if face_diffs else None,
        "intensity_range": intensity_range,
        "frozen": frozen,
        "jumpy": jumpy,
    }
    if frozen:
        return LivenessSignal("temporal", True, 0.0, False, "FROZEN_OR_REPEATED_FRAMES", details)
    # jumpy is suspicious but not decisive alone
    score = 0.45 if jumpy else 0.8
    reason = "TEMPORAL_JUMPY" if jumpy else "TEMPORAL_OK"
    return LivenessSignal("temporal", True, score, True, reason, details)
