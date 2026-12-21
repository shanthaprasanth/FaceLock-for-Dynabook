"""IR enrollment using the same frame handling as the engine."""

import contextlib
import fcntl
import os
import tempfile
import time

import numpy as np

from . import APP_NAME
from .camera import CameraManager, choose_camera
from .paths import ENROLLMENT, migrate_legacy_data
from .state import EMBEDDING_DIM, MIN_FRAME_MEAN
from .engine import _load_models, _normalize

DEFAULT_SAMPLES = 15
LOCK_FILENAME = ".enroll.lock"


class EnrollmentBusy(RuntimeError):
    """Another enrollment process holds the enrollment lock."""


@contextlib.contextmanager
def enrollment_lock(lock_path=None):
    """Exclusive, advisory enrollment lock.

    flock is released automatically if the process exits, so a killed
    enrollment cannot leave a permanently stale lock. The lock file is created
    with 0600 and refuses symlinks (O_NOFOLLOW).
    """
    if lock_path is None:
        directory = os.path.dirname(os.fspath(ENROLLMENT)) or "."
        lock_path = os.path.join(directory, LOCK_FILENAME)
    lock_path = os.fspath(lock_path)
    directory = os.path.dirname(lock_path) or "."
    os.makedirs(directory, exist_ok=True)
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise EnrollmentBusy(f"cannot open enrollment lock {lock_path}: {exc}") from exc
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise EnrollmentBusy(f"another enrollment is in progress ({lock_path})") from exc
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _fsync_directory(directory):
    """Best-effort directory fsync so a rename survives power loss.

    Some filesystems do not support fsync on directories; that is not a
    reason to fail an enrollment that has already been atomically replaced.
    """
    try:
        dir_fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return False
    try:
        os.fsync(dir_fd)
        return True
    except OSError:
        return False
    finally:
        os.close(dir_fd)


def _validate_embedding(embedding, expected_dim=EMBEDDING_DIM):
    """Validate and normalize an SFace embedding before it is persisted."""
    try:
        array = np.asarray(embedding, dtype=np.float32)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"embedding is not a numeric array: {exc}") from exc
    if array.ndim != 1:
        raise ValueError("embedding must be one-dimensional")
    if array.size != expected_dim:
        raise ValueError(f"embedding must have {expected_dim} values, got {array.size}")
    if not np.all(np.isfinite(array)):
        raise ValueError("embedding contains non-finite values")
    norm = float(np.linalg.norm(array))
    if norm < 1e-9:
        raise ValueError("embedding has zero norm")
    return array / norm


def _save_enrollment_atomic(path, embedding, expected_dim=EMBEDDING_DIM):
    """Atomically replace *path* with a validated, 0600 enrollment file.

    A uniquely named temporary file is created in the destination directory
    with 0600 permissions from creation. The final rename is atomic, so an
    existing enrollment is either fully replaced or left untouched. On any
    failure the temporary file is removed and the destination is preserved.
    """
    path = os.fspath(path)
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    if not os.path.isdir(directory):
        raise OSError(f"enrollment destination is not a directory: {directory}")
    if os.path.isdir(path):
        raise IsADirectoryError(path)

    embedding = _validate_embedding(embedding, expected_dim)

    fd, tmp = tempfile.mkstemp(
        prefix=f".{os.path.basename(path)}.", suffix=".tmp", dir=directory
    )
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            np.savez_compressed(handle, embedding=embedding)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        tmp = None
        _fsync_directory(directory)
    finally:
        if fd >= 0:
            os.close(fd)
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def run_enrollment(camera_index=None, samples=DEFAULT_SAMPLES, force=False, headless=False):
    """Capture normalized IR embeddings without touching models or other data.

    Takes an exclusive lock for the whole operation so concurrent enrollments
    cannot replace each other's output. The existing enrollment is only
    replaced after a complete, valid new embedding has been written to a
    secure temporary file and atomically renamed into place.
    """
    if samples <= 0:
        raise ValueError("samples must be positive")
    with enrollment_lock():
        return _run_enrollment_locked(
            camera_index=camera_index, samples=samples, force=force, headless=headless
        )


def _run_enrollment_locked(camera_index=None, samples=DEFAULT_SAMPLES, force=False, headless=False):
    """Capture and save an enrollment while holding the enrollment lock."""
    migrate_legacy_data()
    if ENROLLMENT.exists() and not force:
        raise SystemExit(
            f"Enrollment already exists at {ENROLLMENT}. "
            "Use --force only when intentionally re-enrolling."
        )

    if not headless and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise SystemExit(
            "No graphical display detected (DISPLAY/WAYLAND_DISPLAY unset). "
            "Re-run with --headless to capture automatically."
        )

    detector, recognizer = _load_models()
    index = choose_camera(explicit_index=camera_index)
    captured = []
    print(f"{APP_NAME} IR enrollment on /dev/video{index}")
    if headless:
        print("Headless mode: look at the IR camera until capture completes.")
    else:
        print("Look at the IR camera. SPACE: capture | Q: cancel")
    print("Dark IR pulse frames are ignored automatically.")

    import cv2

    with CameraManager(index) as camera:
        try:
            attempts = 0
            max_headless_attempts = max(samples * 30, 300)
            while len(captured) < samples:
                if headless and attempts >= max_headless_attempts:
                    print("Headless enrollment timed out waiting for stable single-face frames.")
                    break
                attempts += 1
                frame = camera.read()
                gray = frame[:, :, 0] if len(frame.shape) == 3 else frame
                frame_mean = float(gray.mean())
                bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
                detector.setInputSize((bgr.shape[1], bgr.shape[0]))
                _, faces = detector.detect(bgr)

                count = 0 if faces is None else len(faces)
                ready = frame_mean >= MIN_FRAME_MEAN

                if not headless:
                    display = bgr.copy()
                    label = f"FaceLock IR: {len(captured)}/{samples} | faces={count} | {'READY' if ready else 'WAIT'}"
                    cv2.putText(display, label, (15, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
                    cv2.putText(display, "SPACE capture | Q cancel", (15, 58),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
                    if faces is not None:
                        for face in faces:
                            x, y, w, h = face[:4].astype(int)
                            cv2.rectangle(display, (x, y), (x + w, y + h), (0, 255, 0), 2)
                    cv2.imshow("FaceLock IR Enrollment", display)
                    key = cv2.waitKey(1) & 0xFF
                    if key == ord("q"):
                        break
                    if key != 32:
                        continue
                else:
                    time.sleep(0.05)

                if not ready:
                    if not headless:
                        print("Skipped dark IR frame.")
                    continue
                if faces is None or len(faces) != 1:
                    if not headless:
                        print("Need exactly one visible face.")
                    continue
                aligned = recognizer.alignCrop(bgr, faces[0])
                feature = _normalize(recognizer.feature(aligned))
                if feature is None:
                    continue
                captured.append(feature)
                print(f"Captured {len(captured)}/{samples}")
                time.sleep(0.1 if headless else 0.05)
        finally:
            if not headless:
                cv2.destroyAllWindows()

    if len(captured) < samples:
        print(f"Enrollment cancelled after {len(captured)} samples; existing data untouched.")
        return False

    average = _validate_embedding(np.mean(captured, axis=0).astype(np.float32))
    try:
        _save_enrollment_atomic(ENROLLMENT, average)
    except (OSError, ValueError) as exc:
        print(f"Enrollment save failed; existing enrollment untouched: {exc}")
        return False
    print(f"{APP_NAME} enrollment saved: {ENROLLMENT}")
    return True
