"""Head pose/movement proxy from 5-point landmarks."""

from __future__ import annotations

import numpy as np

from .types import FrameObservation, LivenessSignal
from .landmarks import _yaw_proxy, _pitch_proxy
from .validation import validate_sequence


def analyze_head_pose(observations: list[FrameObservation], *, now_ns: int | None = None) -> LivenessSignal:
    ok, reason = validate_sequence(observations, now_ns=now_ns)
    if not ok:
        return LivenessSignal("head_pose", False, None, None, reason)
    lm_obs = [o for o in observations if o.landmarks is not None and np.asarray(o.landmarks).shape == (5, 2)]
    if len(lm_obs) < 4:
        return LivenessSignal("head_pose", False, None, None, "INSUFFICIENT_LANDMARKS", {"count": len(lm_obs)})
    yaws = np.array([_yaw_proxy(np.asarray(o.landmarks, dtype=np.float32)) for o in lm_obs], dtype=np.float32)
    pitches = np.array([_pitch_proxy(np.asarray(o.landmarks, dtype=np.float32)) for o in lm_obs], dtype=np.float32)
    yaw_range = float(np.max(yaws) - np.min(yaws))
    pitch_range = float(np.max(pitches) - np.min(pitches))
    yaw_std = float(np.std(yaws))
    pitch_std = float(np.std(pitches))
    moved = yaw_range > 0.02 or pitch_range > 0.02
    static = yaw_range < 0.004 and pitch_range < 0.004
    details = {"count": len(lm_obs), "yaw_range": yaw_range, "pitch_range": pitch_range, "yaw_std": yaw_std, "pitch_std": pitch_std, "moved": moved}
    if static:
        return LivenessSignal("head_pose", True, 0.2, None, "STATIC_POSE", details)
    if moved:
        return LivenessSignal("head_pose", True, 0.75, True, "HEAD_MOVEMENT_OBSERVED", details)
    return LivenessSignal("head_pose", True, 0.4, None, "MINOR_POSE_CHANGE", details)
