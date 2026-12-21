"""FaceLock IR recognition engine (YuNet + SFace)."""

import os
import signal
import time
import zipfile

import numpy as np

from . import APP_NAME
from .camera import (
    CameraBusy,
    CameraIdentityChanged,
    CameraManager,
    CameraUnavailable,
    choose_camera,
)
from .paths import DETECTOR_MODEL, RECOGNIZER_MODEL, ENROLLMENT, migrate_legacy_data
from .state import (
    EMBEDDING_DIM,
    MIN_FRAME_MEAN,
    THRESHOLD,
    State,
    VerificationState,
    on_dark_frame,
    on_no_face,
    on_strong_match,
    on_weak_match,
)
from .status import write_status

LOOP_SLEEP = 0.05
MAX_CONSECUTIVE_CAMERA_ERRORS = 100
MAX_CONSECUTIVE_PROCESSING_ERRORS = 100
REOPEN_INTERVAL_ERRORS = 10
_stop_requested = False


def _handle_signal(signum, frame):
    global _stop_requested
    _stop_requested = True


def _load_models():
    import cv2

    if not os.path.isfile(DETECTOR_MODEL):
        raise FileNotFoundError(f"detector model missing: {DETECTOR_MODEL}")
    if not os.path.isfile(RECOGNIZER_MODEL):
        raise FileNotFoundError(f"recognizer model missing: {RECOGNIZER_MODEL}")
    detector = cv2.FaceDetectorYN.create(str(DETECTOR_MODEL), "", (640, 360), 0.6, 0.3, 5000)
    recognizer = cv2.FaceRecognizerSF.create(str(RECOGNIZER_MODEL), "")
    return detector, recognizer


def _load_enrollment():
    migrate_legacy_data()
    if not os.path.isfile(ENROLLMENT):
        raise FileNotFoundError(f"enrollment file missing: {ENROLLMENT} (run 'facelock enroll')")
    try:
        with np.load(ENROLLMENT, allow_pickle=False) as data:
            if "embedding" not in data:
                raise RuntimeError(f"enrollment file missing 'embedding' key: {ENROLLMENT}")
            stored = np.asarray(data["embedding"], dtype=np.float32).flatten()
    except (OSError, ValueError, EOFError, zipfile.BadZipFile) as exc:
        raise RuntimeError(f"enrollment file is unreadable or corrupted: {ENROLLMENT}: {exc}") from exc
    if stored.size != EMBEDDING_DIM:
        raise RuntimeError(
            f"enrollment embedding must have {EMBEDDING_DIM} values, got {stored.size}: {ENROLLMENT}"
        )
    if not np.all(np.isfinite(stored)):
        raise RuntimeError("stored embedding contains non-finite values")
    norm = float(np.linalg.norm(stored))
    if norm < 1e-9:
        raise RuntimeError("stored embedding is invalid")
    return stored / norm


def _normalize(feature):
    feat = np.asarray(feature, dtype=np.float32).flatten()
    if feat.size != EMBEDDING_DIM:
        return None
    if not np.all(np.isfinite(feat)):
        return None
    norm = float(np.linalg.norm(feat))
    if norm < 1e-9:
        return None
    return feat / norm


def run_engine(camera_index=None, compat=True, max_frames=None):
    """Run the recognition loop until stopped.

    The camera lease is held for the whole session, so enrollment, lock-screen
    sessions and the background service cannot open the same IR camera.
    """
    global _stop_requested
    _stop_requested = False
    previous = {}
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        previous[sig] = signal.signal(sig, _handle_signal)

    st = VerificationState()
    written = 0
    last_runtime_status = None
    consecutive_cam_errors = 0
    consecutive_proc_errors = 0
    try:
        stored = _load_enrollment()
        detector, recognizer = _load_models()
        import cv2

        index = choose_camera(explicit_index=camera_index)
        print(f"{APP_NAME} engine started on /dev/video{index} | threshold={THRESHOLD}")
        print("Visual status only — not an authentication mechanism")

        with CameraManager(index) as camera:
            while not _stop_requested and (max_frames is None or written < max_frames):
                now = time.monotonic()
                score = None
                face_count = 0
                frame_mean = None
                note = None
                try:
                    frame = camera.read()
                    consecutive_cam_errors = 0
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
                            feature = _normalize(recognizer.feature(aligned))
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
                    consecutive_proc_errors = 0
                except CameraUnavailable as exc:
                    st.reset()
                    state = State.CAMERA_ERROR
                    note = str(exc)
                    consecutive_cam_errors += 1
                    if (
                        max_frames is None
                        and consecutive_cam_errors % REOPEN_INTERVAL_ERRORS == 0
                        and hasattr(camera, "reopen")
                    ):
                        try:
                            camera.reopen()
                            note = f"{exc} (reopened)"
                        except CameraIdentityChanged as identity_exc:
                            last_runtime_status = write_status(
                                state, now, st, score, face_count, frame_mean,
                                str(identity_exc), compat=compat,
                            ) or last_runtime_status
                            written += 1
                            break
                        except CameraUnavailable as reopen_exc:
                            note = str(reopen_exc)
                    if max_frames is None and consecutive_cam_errors >= MAX_CONSECUTIVE_CAMERA_ERRORS:
                        last_runtime_status = write_status(
                            state, now, st, score, face_count, frame_mean, note, compat=compat
                        ) or last_runtime_status
                        written += 1
                        break
                except Exception as exc:  # cv2.error and any processing fault
                    st.reset()
                    state = State.PROCESSING_ERROR
                    note = f"{type(exc).__name__}: {exc}"
                    consecutive_proc_errors += 1
                    if max_frames is None and consecutive_proc_errors >= MAX_CONSECUTIVE_PROCESSING_ERRORS:
                        last_runtime_status = write_status(
                            state, now, st, score, face_count, frame_mean, note, compat=compat
                        ) or last_runtime_status
                        written += 1
                        break

                last_runtime_status = write_status(
                    state, now, st, score, face_count, frame_mean, note, compat=compat
                ) or last_runtime_status
                written += 1
                time.sleep(LOOP_SLEEP)
    except CameraBusy as exc:
        write_status(State.CAMERA_ERROR, time.monotonic(), st, note=str(exc), compat=compat)
        raise
    except Exception as exc:
        write_status(State.PROCESSING_ERROR, time.monotonic(), st,
                     note=f"{type(exc).__name__}: {exc}", compat=compat)
        raise
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        write_status(State.STOPPED, time.monotonic(), st, note=f"{APP_NAME} engine stopped", compat=compat)
    return last_runtime_status
