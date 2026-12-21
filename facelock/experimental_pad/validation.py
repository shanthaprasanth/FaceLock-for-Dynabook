"""Validation helpers for experimental PAD observations."""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from .types import FrameObservation

MAX_FRAME_AGE_NS = 2_000_000_000  # 2s
MAX_FUTURE_SKEW_NS = 500_000_000
MAX_FRAME_GAP_NS = 1_500_000_000
MIN_FACE_BOX_PX = 40


def _is_finite_number(v: object) -> bool:
    return isinstance(v, (int, float)) and math.isfinite(float(v))


def validate_observation(obs: FrameObservation, *, now_ns: int | None = None) -> tuple[bool, str]:
    if not isinstance(obs.timestamp_ns, int) or obs.timestamp_ns <= 0:
        return False, "INVALID_TIMESTAMP"
    if not isinstance(obs.frame_index, int) or obs.frame_index < 0:
        return False, "INVALID_FRAME_INDEX"
    if not isinstance(obs.gray, np.ndarray) or obs.gray.ndim != 2 or obs.gray.size == 0:
        return False, "INVALID_FRAME"
    if obs.gray.dtype not in (np.uint8, np.uint16, np.float32, np.float64):
        return False, "INVALID_FRAME_DTYPE"
    if not np.all(np.isfinite(obs.gray.astype(np.float32, copy=False))):
        return False, "NONFINITE_FRAME"
    h, w = obs.gray.shape[:2]
    if h < 64 or w < 64:
        return False, "FRAME_TOO_SMALL"
    if now_ns is not None:
        age = obs.age_ns(now_ns)
        if age > MAX_FRAME_AGE_NS:
            return False, "STALE_FRAME"
        if age < -MAX_FUTURE_SKEW_NS:
            return False, "FUTURE_FRAME"
    if obs.face_box is not None:
        if len(obs.face_box) != 4:
            return False, "INVALID_FACE_BOX"
        x, y, bw, bh = obs.face_box
        if not all(isinstance(v, int) for v in (x, y, bw, bh)):
            return False, "INVALID_FACE_BOX"
        if bw < MIN_FACE_BOX_PX or bh < MIN_FACE_BOX_PX:
            return False, "FACE_BOX_TOO_SMALL"
        if x < 0 or y < 0 or bw <= 0 or bh <= 0 or x >= w or y >= h or (x + bw) > w or (y + bh) > h:
            return False, "FACE_BOX_OUT_OF_RANGE"
    if obs.landmarks is not None:
        lm = obs.landmarks
        if not isinstance(lm, np.ndarray) or lm.ndim != 2 or lm.shape[1] != 2 or lm.shape[0] < 5:
            return False, "INVALID_LANDMARKS"
        if not np.all(np.isfinite(lm)):
            return False, "NONFINITE_LANDMARKS"
        if np.any(lm < 0) or np.any(lm[:, 0] >= w) or np.any(lm[:, 1] >= h):
            return False, "LANDMARKS_OUT_OF_RANGE"
    if obs.identity_score is not None and not _is_finite_number(obs.identity_score):
        return False, "INVALID_IDENTITY_SCORE"
    for name in ("frame_mean", "frame_std"):
        v = getattr(obs, name)
        if v is not None and not _is_finite_number(v):
            return False, f"INVALID_{name.upper()}"
    if obs.source not in ("camera", "synthetic", "test"):
        return False, "INVALID_SOURCE"
    return True, "OK"


def validate_sequence(observations: Sequence[FrameObservation], *, now_ns: int | None = None) -> tuple[bool, str]:
    if not observations:
        return False, "EMPTY_SEQUENCE"
    prev_ts = None
    prev_idx = None
    for obs in observations:
        ok, reason = validate_observation(obs, now_ns=now_ns)
        if not ok:
            return False, reason
        if prev_ts is not None and obs.timestamp_ns < prev_ts:
            return False, "NON_MONOTONIC_TIMESTAMPS"
        if prev_ts is not None and (obs.timestamp_ns - prev_ts) > MAX_FRAME_GAP_NS:
            return False, "FRAME_GAP_TOO_LARGE"
        if prev_idx is not None and obs.frame_index <= prev_idx:
            return False, "NON_MONOTONIC_FRAME_INDEX"
        prev_ts = obs.timestamp_ns
        prev_idx = obs.frame_index
    return True, "OK"


def face_roi(gray: np.ndarray, face_box: tuple[int, int, int, int] | None) -> np.ndarray:
    h, w = gray.shape[:2]
    if face_box is None:
        # center crop fallback
        y0, y1 = h // 4, 3 * h // 4
        x0, x1 = w // 4, 3 * w // 4
        return gray[y0:y1, x0:x1]
    x, y, bw, bh = face_box
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(w, x + bw)
    y1 = min(h, y + bh)
    if x1 <= x0 or y1 <= y0:
        return gray
    return gray[y0:y1, x0:x1]
