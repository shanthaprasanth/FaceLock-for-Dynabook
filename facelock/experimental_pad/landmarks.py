"""Landmark-based motion/blink/head-pose heuristics from 5-point face landmarks.

YuNet provides 5 landmarks: right_eye, left_eye, nose_tip, right_mouth, left_mouth.
This is limited compared to 68-point models, so outputs are EXPERIMENTAL.
"""

from __future__ import annotations

import numpy as np

from .types import FrameObservation, LivenessSignal
from .validation import validate_sequence


def _eye_aspect_proxy(lm: np.ndarray) -> float:
    # 5-point proxy: ratio of eye-to-mouth vertical span vs eye-to-eye width.
    # Not a true EAR; used only as a weak relative signal over time.
    re = lm[0]
    le = lm[1]
    nose = lm[2]
    rm = lm[3]
    lmth = lm[4]
    eye_width = float(np.linalg.norm(le - re))
    if eye_width < 1e-6:
        return 0.0
    eye_mid = (re + le) / 2.0
    mouth_mid = (rm + lmth) / 2.0
    vertical = float(np.linalg.norm(mouth_mid - eye_mid))
    return vertical / eye_width


def _yaw_proxy(lm: np.ndarray) -> float:
    # Positive when nose is closer to right eye side (user turns left/right in image space).
    re = lm[0]
    le = lm[1]
    nose = lm[2]
    eye_width = float(np.linalg.norm(le - re))
    if eye_width < 1e-6:
        return 0.0
    center_x = (re[0] + le[0]) / 2.0
    return float((nose[0] - center_x) / eye_width)


def _pitch_proxy(lm: np.ndarray) -> float:
    re = lm[0]
    le = lm[1]
    nose = lm[2]
    rm = lm[3]
    lmth = lm[4]
    eye_mid = (re + le) / 2.0
    mouth_mid = (rm + lmth) / 2.0
    face_h = float(np.linalg.norm(mouth_mid - eye_mid))
    if face_h < 1e-6:
        return 0.0
    return float((nose[1] - eye_mid[1]) / face_h)


def analyze_landmarks(observations: list[FrameObservation], *, now_ns: int | None = None) -> LivenessSignal:
    ok, reason = validate_sequence(observations, now_ns=now_ns)
    if not ok:
        return LivenessSignal("landmarks", False, None, None, reason)
    lm_obs = [o for o in observations if o.landmarks is not None and np.asarray(o.landmarks).shape == (5, 2)]
    if len(lm_obs) < 4:
        return LivenessSignal("landmarks", False, None, None, "INSUFFICIENT_LANDMARKS", {"count": len(lm_obs)})

    ears = []
    yaws = []
    pitches = []
    centers = []
    for o in lm_obs:
        lm = np.asarray(o.landmarks, dtype=np.float32)
        ears.append(_eye_aspect_proxy(lm))
        yaws.append(_yaw_proxy(lm))
        pitches.append(_pitch_proxy(lm))
        centers.append(np.mean(lm, axis=0))

    ears_a = np.array(ears, dtype=np.float32)
    yaws_a = np.array(yaws, dtype=np.float32)
    pitch_a = np.array(pitches, dtype=np.float32)
    centers_a = np.array(centers, dtype=np.float32)
    center_disp = np.linalg.norm(np.diff(centers_a, axis=0), axis=1) if len(centers_a) > 1 else np.array([0.0])

    details = {
        "count": len(lm_obs),
        "ear_mean": float(np.mean(ears_a)),
        "ear_std": float(np.std(ears_a)),
        "ear_range": float(np.max(ears_a) - np.min(ears_a)),
        "yaw_range": float(np.max(yaws_a) - np.min(yaws_a)),
        "pitch_range": float(np.max(pitch_a) - np.min(pitch_a)),
        "center_disp_mean": float(np.mean(center_disp)),
        "center_disp_max": float(np.max(center_disp)),
    }

    # Weak heuristics only. Natural live faces show small micro-movements.
    has_motion = (details["center_disp_mean"] > 0.15 or details["yaw_range"] > 0.01 or details["pitch_range"] > 0.01)
    has_blink_like = details["ear_range"] > 0.02
    rigid = details["center_disp_mean"] < 0.05 and details["ear_range"] < 0.01 and details["yaw_range"] < 0.005 and details["pitch_range"] < 0.005

    if rigid:
        return LivenessSignal("landmarks", True, 0.1, False, "RIGID_STATIC_FACE", details)
    score = 0.5
    if has_motion:
        score += 0.2
    if has_blink_like:
        score += 0.2
    return LivenessSignal("landmarks", True, min(1.0, score), True, "LANDMARK_MOTION_OBSERVED", details)
