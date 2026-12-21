"""Recognition state transitions and display labels.

Pure logic only: no camera, model, or filesystem access. All timestamps are
monotonic values supplied by the caller.
"""

THRESHOLD = 0.70
VERIFY_WINDOW_SECONDS = 3.0
MIN_MATCHES_IN_WINDOW = 5
NO_FACE_GRACE_SECONDS = 1.0
IDENTITY_HOLD_SECONDS = 1.5
MIN_FRAME_MEAN = 28.0
STALE_AFTER_SECONDS = 2.5

# SFace (face_recognition_sface) embeddings are 128-dimensional floats.
EMBEDDING_DIM = 128


class State:
    NO_FACE = "NO_FACE"
    UNKNOWN = "UNKNOWN"
    VERIFYING = "VERIFYING"
    IDENTITY_MATCH = "IDENTITY_MATCH"
    MULTIPLE_FACES = "MULTIPLE_FACES"
    CAMERA_ERROR = "CAMERA_ERROR"
    PROCESSING_ERROR = "PROCESSING_ERROR"
    STOPPED = "STOPPED"


DISPLAY_LABELS = {
    State.IDENTITY_MATCH: "IDENTITY MATCHED",
    State.UNKNOWN: "UNKNOWN PERSON",
    State.VERIFYING: "VERIFYING IDENTITY",
    State.NO_FACE: "LOOKING FOR FACE",
    State.MULTIPLE_FACES: "LOOKING FOR FACE",
    State.CAMERA_ERROR: "FACELOCK CAMERA ERROR",
    State.PROCESSING_ERROR: "FACELOCK ERROR",
    State.STOPPED: "FACELOCK OFFLINE",
}


class VerificationState:
    """All mutable state for one recognition session.

    ``last_strong_match_time`` is written only by :func:`on_strong_match`.
    Weak scores, dark frames and no-face frames never refresh it.
    """

    def __init__(self):
        self.match_times = []
        self.last_good_face_time = None
        self.last_strong_match_time = None
        self.identity_confirmed = False
        self.ema_score = None

    def reset(self, clear_identity=True):
        self.match_times.clear()
        self.ema_score = None
        if clear_identity:
            self.last_strong_match_time = None
            self.last_good_face_time = None
            self.identity_confirmed = False


def prune_matches(now, st):
    cutoff = now - VERIFY_WINDOW_SECONDS
    while st.match_times and st.match_times[0] < cutoff:
        st.match_times.pop(0)
    if not st.match_times:
        st.identity_confirmed = False


def grace_active(now, st):
    """True only while briefly holding a previously confirmed identity."""
    if not st.identity_confirmed or st.last_strong_match_time is None:
        return False
    elapsed = now - st.last_strong_match_time
    return 0.0 <= elapsed <= IDENTITY_HOLD_SECONDS


def grace_remaining(now, st):
    if not st.identity_confirmed or st.last_strong_match_time is None:
        return None
    return max(0.0, IDENTITY_HOLD_SECONDS - (now - st.last_strong_match_time))


def update_ema(st, score):
    st.ema_score = score if st.ema_score is None else (0.25 * score + 0.75 * st.ema_score)
    return st.ema_score


def on_strong_match(now, st, score):
    """score >= THRESHOLD: the only place the grace anchor is written."""
    st.last_good_face_time = now
    st.match_times.append(now)
    prune_matches(now, st)
    st.last_strong_match_time = now
    update_ema(st, score)
    if len(st.match_times) >= MIN_MATCHES_IN_WINDOW:
        st.identity_confirmed = True
        return State.IDENTITY_MATCH, "Stable identity match (visual status only)"
    return State.VERIFYING, "Face matches; accumulating stable confirmations"


def on_weak_match(now, st, score):
    """score < THRESHOLD: never refreshes the grace anchor."""
    st.last_good_face_time = now
    prune_matches(now, st)
    update_ema(st, score)
    if grace_active(now, st) and len(st.match_times) >= MIN_MATCHES_IN_WINDOW:
        return State.IDENTITY_MATCH, "Short identity grace after weak frame"
    if st.match_times:
        return State.VERIFYING, "Score below threshold; waiting for stable matches"
    return State.UNKNOWN, "Face detected but does not match enrolled identity"


def on_no_face(now, st):
    prune_matches(now, st)
    if grace_active(now, st) and len(st.match_times) >= MIN_MATCHES_IN_WINDOW:
        return State.IDENTITY_MATCH, "Short identity grace after transient face loss"
    if st.last_good_face_time is not None and now - st.last_good_face_time <= NO_FACE_GRACE_SECONDS:
        return (State.VERIFYING if st.match_times else State.NO_FACE), "Transient no-face within grace period"
    st.reset()
    return State.NO_FACE, None


def on_dark_frame(now, st):
    """Skipped IR pulse frames never extend or refresh identity grace."""
    prune_matches(now, st)
    if grace_active(now, st) and st.match_times:
        return State.IDENTITY_MATCH, "Skipped dark IR pulse frame (identity grace)"
    if st.last_good_face_time is not None and now - st.last_good_face_time <= NO_FACE_GRACE_SECONDS:
        return (State.VERIFYING if st.match_times else State.UNKNOWN), "Skipped dark IR pulse frame"
    st.reset()
    return State.NO_FACE, "Skipped dark IR pulse frame"


def display_status(data, wall_time=None):
    """Map a status dict to the four lock-screen display states.

    Uses wall-clock ``time`` in the status file only to decide staleness;
    identity decisions themselves use monotonic timestamps in the engine.
    """
    import time

    if not data:
        return {"label": "FACELOCK OFFLINE", "detail": "no status file", "stale": True}

    status = str(data.get("status", State.STOPPED))
    now = time.time() if wall_time is None else wall_time
    try:
        age = now - float(data.get("time", 0) or 0)
    except (TypeError, ValueError):
        age = STALE_AFTER_SECONDS + 1
    stale = age > STALE_AFTER_SECONDS

    if stale:
        return {
            "label": "FACELOCK OFFLINE",
            "detail": f"last={status} ({age:.0f}s ago)",
            "stale": True,
        }

    label = DISPLAY_LABELS.get(status, status)
    score = data.get("ema_score")
    if score is None:
        score = data.get("score")
    detail = "-"
    try:
        detail = f"SIM {float(score):.2f}"
    except (TypeError, ValueError):
        pass

    return {"label": label, "detail": detail, "stale": False}
