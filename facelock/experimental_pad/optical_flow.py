"""Optical-flow consistency signal (weak). Uses OpenCV if available."""

from __future__ import annotations

import numpy as np

from .types import FrameObservation, LivenessSignal
from .validation import face_roi, validate_sequence


def analyze_optical_flow(observations: list[FrameObservation], *, now_ns: int | None = None) -> LivenessSignal:
    ok, reason = validate_sequence(observations, now_ns=now_ns)
    if not ok:
        return LivenessSignal("optical_flow", False, None, None, reason)
    if len(observations) < 3:
        return LivenessSignal("optical_flow", False, None, None, "INSUFFICIENT_FRAMES", {"count": len(observations)})
    try:
        import cv2
    except Exception as e:
        return LivenessSignal("optical_flow", False, None, None, "OPENCV_UNAVAILABLE", {"error": type(e).__name__})

    mags = []
    prev = None
    for obs in observations:
        roi = face_roi(obs.gray, obs.face_box)
        # normalize size for stable timing
        small = cv2.resize(roi, (160, 120), interpolation=cv2.INTER_AREA)
        g = small.astype(np.uint8)
        if prev is not None:
            flow = cv2.calcOpticalFlowFarneback(prev, g, None, 0.5, 2, 15, 2, 5, 1.1, 0)
            mag = np.sqrt(flow[..., 0] ** 2 + flow[..., 1] ** 2)
            mags.append(float(np.mean(mag)))
        prev = g
    if not mags:
        return LivenessSignal("optical_flow", False, None, None, "NO_FLOW")
    mags_a = np.array(mags, dtype=np.float32)
    details = {"count": len(observations), "mag_mean": float(np.mean(mags_a)), "mag_std": float(np.std(mags_a)), "mag_max": float(np.max(mags_a))}
    if details["mag_mean"] < 0.02 and details["mag_max"] < 0.05:
        # Weak suspicion only: low flow can be camera jitter/temporal aliasing.
        return LivenessSignal("optical_flow", True, 0.15, None, "STATIC_FLOW", details)
    if details["mag_max"] > 8.0 and details["mag_std"] > 2.0:
        return LivenessSignal("optical_flow", True, 0.45, None, "JUMPY_FLOW", details)
    return LivenessSignal("optical_flow", True, 0.7, True, "FLOW_OK", details)
