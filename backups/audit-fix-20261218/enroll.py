"""IR enrollment using the same frame handling as the engine."""

import time

import numpy as np

from . import APP_NAME
from .camera import CameraManager, choose_camera
from .paths import ENROLLMENT, migrate_legacy_data
from .state import MIN_FRAME_MEAN
from .engine import _load_models, _normalize

DEFAULT_SAMPLES = 15


def run_enrollment(camera_index=None, samples=DEFAULT_SAMPLES, force=False):
    """Capture normalized IR embeddings without touching models or other data."""
    migrate_legacy_data()
    if ENROLLMENT.exists() and not force:
        raise SystemExit(
            f"Enrollment already exists at {ENROLLMENT}. "
            "Use --force only when intentionally re-enrolling."
        )

    detector, recognizer = _load_models()
    index = choose_camera(explicit_index=camera_index)
    captured = []
    print(f"{APP_NAME} IR enrollment on /dev/video{index}")
    print("Look at the IR camera. SPACE: capture | Q: cancel")
    print("Dark IR pulse frames are ignored automatically.")

    import cv2

    with CameraManager(index) as camera:
        try:
            while len(captured) < samples:
                frame = camera.read()
                gray = frame[:, :, 0] if len(frame.shape) == 3 else frame
                frame_mean = float(gray.mean())
                bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
                detector.setInputSize((bgr.shape[1], bgr.shape[0]))
                _, faces = detector.detect(bgr)

                display = bgr.copy()
                count = 0 if faces is None else len(faces)
                ready = frame_mean >= MIN_FRAME_MEAN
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
                if not ready:
                    print("Skipped dark IR frame.")
                    continue
                if faces is None or len(faces) != 1:
                    print("Need exactly one visible face.")
                    continue
                aligned = recognizer.alignCrop(bgr, faces[0])
                feature = _normalize(recognizer.feature(aligned))
                if feature is None:
                    continue
                captured.append(feature)
                print(f"Captured {len(captured)}/{samples}")
                time.sleep(0.05)
        finally:
            cv2.destroyAllWindows()

    if len(captured) < samples:
        print(f"Enrollment cancelled after {len(captured)} samples; existing data untouched.")
        return False

    average = np.mean(captured, axis=0).astype(np.float32)
    average /= max(float(np.linalg.norm(average)), 1e-12)
    ENROLLMENT.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(ENROLLMENT, embedding=average)
    print(f"{APP_NAME} enrollment saved: {ENROLLMENT}")
    return True
