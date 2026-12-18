"""Status file writing/reading and lock-screen display formatting."""

import json
import os
import time

from .paths import LEGACY_STATUS, STATUS
from .state import (
    IDENTITY_HOLD_SECONDS,
    MIN_MATCHES_IN_WINDOW,
    THRESHOLD,
    VERIFY_WINDOW_SECONDS,
    display_status,
    grace_active,
    grace_remaining,
)


def _atomic_write(path, payload):
    path = os.fspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except Exception:
        try:
            if os.path.exists(temp):
                os.unlink(temp)
        except OSError:
            pass
        raise


def write_status(state, now, st, score=None, face_count=0, frame_mean=None,
                 note=None, compat=True):
    """Write canonical status and (optionally) the legacy status path.

    This file is for display only. It must never be used as authentication
    evidence by PAM or any privileged component.
    """
    remaining = grace_remaining(now, st) if now is not None else None
    payload = {
        "status": state,
        "score": round(float(score), 4) if score is not None else None,
        "ema_score": round(float(st.ema_score), 4) if st.ema_score is not None else None,
        "faces": int(face_count),
        "matches_in_window": len(st.match_times),
        "frame_mean": round(float(frame_mean), 2) if frame_mean is not None else None,
        "threshold": THRESHOLD,
        "verify_window_seconds": VERIFY_WINDOW_SECONDS,
        "min_matches_in_window": MIN_MATCHES_IN_WINDOW,
        "identity_hold_seconds": IDENTITY_HOLD_SECONDS,
        "identity_grace_active": grace_active(now, st) if now is not None else False,
        "identity_grace_remaining": round(remaining, 2) if remaining is not None else None,
        "note": note,
        "time": time.time(),
        "display_only": True,
    }
    _atomic_write(STATUS, payload)
    if compat and os.path.exists(os.path.dirname(LEGACY_STATUS)):
        _atomic_write(LEGACY_STATUS, payload)


def load_status(paths=None):
    """Load canonical status, falling back to the legacy path."""
    candidates = paths or (STATUS, LEGACY_STATUS)
    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            continue
    return None


def display_line(paths=None):
    """Return one human-readable status line."""
    data = load_status(paths)
    info = display_status(data)
    return f"{info['label']} | {info['detail']}"
