"""IR enrollment using the same frame handling as the engine."""

import os
import time

import numpy as np

from . import APP_NAME
from .camera import CameraManager, choose_camera
from .paths import ENROLLMENT, migrate_legacy_data
from .state import MIN_FRAME_MEAN
from .engine import _load_models, _normalize

DEFAULT_SAMPLES = 15


def _save_enrollment_atomic(path, embedding):
    path = os.fspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}.npz"
    try:
        np.savez_compressed(tmp, embedding=embedding)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        raise


def run_enrollment(camera_index=None, samples=DEFAULT_SAMPLES, force=False, headless=False):
    """Capture normalized IR embeddings without touching models or other data."""
    if samples <= 0:
        raise ValueError("samples must be positive")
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

    average = np.mean(captured, axis=0).astype(np.float32)
    norm = float(np.linalg.norm(average))
    if norm < 1e-9:
        raise RuntimeError("averaged embedding is invalid")
    average /= norm
    _save_enrollment_atomic(ENROLLMENT, average)
    print(f"{APP_NAME} enrollment saved: {ENROLLMENT}")
    return True
