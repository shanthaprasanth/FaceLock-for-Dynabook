"""Blink/motion proxy from 5-point landmarks (weak, experimental)."""

from __future__ import annotations

import numpy as np

from .types import FrameObservation, LivenessSignal
from .landmarks import _eye_aspect_proxy
from .validation import validate_sequence


def analyze_blink(observations: list[FrameObservation], *, now_ns: int | None = None) -> LivenessSignal:
    ok, reason = validate_sequence(observations, now_ns=now_ns)
    if not ok:
        return LivenessSignal("blink", False, None, None, reason)
    lm_obs = [o for o in observations if o.landmarks is not None and np.asarray(o.landmarks).shape == (5, 2)]
    if len(lm_obs) < 5:
        return LivenessSignal("blink", False, None, None, "INSUFFICIENT_LANDMARKS", {"count": len(lm_obs)})
    ears = np.array([_eye_aspect_proxy(np.asarray(o.landmarks, dtype=np.float32)) for o in lm_obs], dtype=np.float32)
    baseline = float(np.median(ears))
    if baseline < 1e-6:
        return LivenessSignal("blink", False, None, None, "INVALID_EAR_BASELINE")
    # blink-like dip: significant drop then recovery
    min_ear = float(np.min(ears))
    max_ear = float(np.max(ears))
    drop = (baseline - min_ear) / baseline
    recovered = max_ear >= baseline * 0.95
    blink_like = drop >= 0.08 and recovered
    details = {"count": len(lm_obs), "baseline": baseline, "min_ear": min_ear, "max_ear": max_ear, "drop_ratio": drop, "blink_like": blink_like}
    if blink_like:
        return LivenessSignal("blink", True, 0.75, True, "BLINK_LIKE_MOTION", details)
    # No blink observed is not by itself a spoof decision.
    return LivenessSignal("blink", True, 0.35, None, "NO_BLINK_OBSERVED", details)
