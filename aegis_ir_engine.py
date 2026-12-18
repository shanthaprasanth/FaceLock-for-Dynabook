import cv2
import numpy as np
import time
import json
import os

BASE = "/home/shan/FaceLock-for-Dynabook"
DATA = "/home/shan/.local/share/aegis-face/face-ir.npz"
STATUS = "/home/shan/.local/share/aegis-face/status-ir.json"

# Recognition tuning (kept conservative; do NOT lower threshold to manufacture matches)
THRESHOLD = 0.70
VERIFY_WINDOW_SECONDS = 3.0
MIN_MATCHES_IN_WINDOW = 5
NO_FACE_GRACE_SECONDS = 1.0
IDENTITY_HOLD_SECONDS = 1.5

# IR camera alternates bright/dark pulsed frames (~35 bright, ~23 dark).
# Dark frames are skipped: they cause false NO_FACE and unstable scores.
MIN_FRAME_MEAN = 28.0

DETECTOR_INPUT = (640, 360)
CAMERA_INDEX = 2
LOOP_SLEEP = 0.05

os.makedirs(os.path.dirname(STATUS), exist_ok=True)


class State:
    NO_FACE = "NO_FACE"
    UNKNOWN = "UNKNOWN"
    VERIFYING = "VERIFYING"
    IDENTITY_MATCH = "IDENTITY_MATCH"
    MULTIPLE_FACES = "MULTIPLE_FACES"
    CAMERA_ERROR = "CAMERA_ERROR"
    PROCESSING_ERROR = "PROCESSING_ERROR"
    STOPPED = "STOPPED"


class VerificationState:
    """Mutable state for the IR recognition workflow.

    Every timestamp here is a time.monotonic() value supplied by the caller.
    ``last_strong_match_time`` is written ONLY by ``on_strong_match()`` and is
    never touched by weak scores, dark frames, or no-face frames.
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
    """True only while holding a previously CONFIRMED identity, measured from
    the last STRONG match on a monotonic clock."""
    if not st.identity_confirmed:
        return False
    anchor = st.last_strong_match_time
    if anchor is None:
        return False
    elapsed = now - anchor
    return 0.0 <= elapsed <= IDENTITY_HOLD_SECONDS


def grace_remaining(now, st):
    if not st.identity_confirmed or st.last_strong_match_time is None:
        return None
    return max(0.0, IDENTITY_HOLD_SECONDS - (now - st.last_strong_match_time))


def update_ema(st, score):
    st.ema_score = score if st.ema_score is None else (0.25 * score + 0.75 * st.ema_score)
    return st.ema_score


def on_strong_match(now, st, score):
    """score >= THRESHOLD: the only place that refreshes the grace anchor."""
    st.last_good_face_time = now
    st.match_times.append(now)
    prune_matches(now, st)
    st.last_strong_match_time = now
    update_ema(st, score)
    if len(st.match_times) >= MIN_MATCHES_IN_WINDOW:
        st.identity_confirmed = True
        return State.IDENTITY_MATCH, "Stable identity match (not a PAM authentication signal)"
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


def write_status(state, now, st, score=None, face_count=0, frame_mean=None, note=None):
    data = {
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
        "identity_grace_remaining": round(grace_remaining(now, st), 2)
        if now is not None and grace_remaining(now, st) is not None else None,
        "note": note,
        "time": time.time(),
    }
    temp = STATUS + ".tmp"
    with open(temp, "w") as f:
        json.dump(data, f)
    os.replace(temp, STATUS)


def normalize_feature(feature):
    feat = feature.flatten().astype(np.float32)
    norm = float(np.linalg.norm(feat))
    if norm < 1e-9:
        return None
    return feat / norm


def main():
    detector = cv2.FaceDetectorYN.create(
        BASE + "/models/face_detection_yunet_2023mar.onnx",
        "",
        DETECTOR_INPUT,
        0.6,
        0.3,
        5000,
    )
    recognizer = cv2.FaceRecognizerSF.create(
        BASE + "/models/face_recognition_sface_2021dec.onnx",
        "",
    )

    stored = np.load(DATA)["embedding"].astype(np.float32)
    stored_norm = float(np.linalg.norm(stored))
    if stored_norm < 1e-9:
        raise SystemExit("ERROR: Stored embedding is invalid")
    stored = stored / stored_norm

    camera = cv2.VideoCapture(CAMERA_INDEX)
    if not camera.isOpened():
        raise SystemExit("ERROR: IR camera unavailable")

    camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)
    camera.set(cv2.CAP_PROP_FPS, 15)

    st = VerificationState()
    print("FaceLock IR stable recognition engine started")
    print(
        f"Camera index: {CAMERA_INDEX} | Threshold: {THRESHOLD} | "
        f"Window: {VERIFY_WINDOW_SECONDS}s | Min matches: {MIN_MATCHES_IN_WINDOW} | "
        f"Identity hold: {IDENTITY_HOLD_SECONDS}s"
    )

    try:
        while True:
            ok, frame = camera.read()
            now = time.monotonic()
            score = None
            face_count = 0
            frame_mean = None
            note = None

            if not ok or frame is None:
                st.reset()
                state = State.CAMERA_ERROR
                note = "Camera read failed"
                write_status(state, now, st, None, 0, None, note)
                time.sleep(LOOP_SLEEP)
                continue

            try:
                # IR node reports 3 identical channels; use one for stable metrics.
                gray = frame[:, :, 0] if len(frame.shape) == 3 else frame
                frame_mean = float(gray.mean())

                if frame_mean < MIN_FRAME_MEAN:
                    state, note = on_dark_frame(now, st)
                else:
                    bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
                    detector.setInputSize((bgr.shape[1], bgr.shape[0]))
                    _, faces = detector.detect(bgr)
                    face_count = 0 if faces is None else len(faces)

                    if face_count == 0:
                        state, note = on_no_face(now, st)
                    elif face_count > 1:
                        st.reset()
                        state = State.MULTIPLE_FACES
                        note = "More than one face visible"
                    else:
                        aligned = recognizer.alignCrop(bgr, faces[0])
                        feature = normalize_feature(recognizer.feature(aligned))
                        if feature is None:
                            st.reset()
                            state = State.PROCESSING_ERROR
                            note = "Invalid face embedding"
                        else:
                            score = float(np.dot(stored, feature))
                            if score >= THRESHOLD:
                                state, note = on_strong_match(now, st, score)
                            else:
                                state, note = on_weak_match(now, st, score)

            except cv2.error as e:
                st.reset()
                state = State.PROCESSING_ERROR
                note = f"OpenCV error: {e.__class__.__name__}"

            write_status(state, now, st, score, face_count, frame_mean, note)
            time.sleep(LOOP_SLEEP)

    except KeyboardInterrupt:
        pass
    finally:
        camera.release()
        st.reset()
        write_status(State.STOPPED, time.monotonic(), st, None, 0, None, "Engine stopped")


if __name__ == "__main__":
    main()
