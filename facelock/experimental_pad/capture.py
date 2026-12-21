"""Real IR camera observation capture for experimental PAD (non-authenticating).

Captures a short bounded sequence from the configured IR camera and converts
frames into FrameObservation objects. This does NOT authorize authentication.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from .types import FrameObservation
from .validation import validate_observation

MAX_CAPTURE_SECONDS = 8.0
MAX_FRAMES = 30


def _load_cv2():
    try:
        import cv2
        return cv2
    except Exception:
        return None


def _load_models(detector_path: str, recognizer_path: str | None = None):
    cv2 = _load_cv2()
    if cv2 is None:
        return None, "OPENCV_UNAVAILABLE"
    try:
        if not detector_path:
            return None, "DETECTOR_MODEL_MISSING"
        detector = cv2.FaceDetectorYN.create(detector_path, "", (640, 360), 0.6, 0.3, 5000)
    except Exception as e:
        return None, f"DETECTOR_LOAD_FAILED:{type(e).__name__}"
    return detector, "OK"


def observation_from_frame(
    frame: np.ndarray,
    *,
    frame_index: int,
    timestamp_ns: int,
    detector=None,
    cv2_module=None,
) -> tuple[FrameObservation, bool, str]:
    """Build one validated FrameObservation from a genuine grayscale frame.

    The detector is optional; missing/failed detections are reported honestly as
    ``face_box=None`` / ``landmarks=None`` rather than fabricated.
    """
    gray = np.asarray(frame)
    if gray.ndim == 3:
        gray = gray[:, :, 0]
    if gray.ndim != 2:
        return FrameObservation(timestamp_ns, frame_index, gray), False, "INVALID_FRAME_SHAPE"
    if gray.dtype != np.uint8:
        gray = gray.astype(np.uint8, copy=False)

    face_box = None
    landmarks = None
    detected = False
    reason = "NO_FACE"
    if detector is not None and cv2_module is not None:
        try:
            h, w = gray.shape[:2]
            bgr = cv2_module.cvtColor(gray, cv2_module.COLOR_GRAY2BGR)
            detector.setInputSize((w, h))
            _, faces = detector.detect(bgr)
            if faces is not None and len(faces) > 0:
                areas = [float(max(0, faces[i][2]) * max(0, faces[i][3])) for i in range(len(faces))]
                best = int(np.argmax(np.array(areas)))
                x, y, bw, bh = faces[best][:4]
                xi = max(0, min(int(x), w - 1))
                yi = max(0, min(int(y), h - 1))
                wi = max(0, min(int(bw), w - xi))
                hi = max(0, min(int(bh), h - yi))
                if wi >= 40 and hi >= 40:
                    face_box = (xi, yi, wi, hi)
                    landmarks = faces[best][4:14].reshape(5, 2).astype(np.float32)
                    detected = True
                    reason = "FACE_DETECTED" if len(faces) == 1 else "MULTIPLE_FACES_LARGEST_USED"
                else:
                    reason = "FACE_BOX_TOO_SMALL"
        except Exception as e:
            reason = f"DETECT_ERROR:{type(e).__name__}"

    obs = FrameObservation(
        timestamp_ns=timestamp_ns,
        frame_index=frame_index,
        gray=gray,
        face_box=face_box,
        landmarks=landmarks,
        frame_mean=float(np.mean(gray)),
        frame_std=float(np.std(gray)),
        source="camera",
    )
    ok, validation_reason = validate_observation(obs, now_ns=timestamp_ns)
    return obs, ok and detected, validation_reason if not ok else reason


def capture_observations(
    *,
    camera_index: int | None = None,
    device_path: str = "/dev/video2",
    max_frames: int = 12,
    max_seconds: float = 3.0,
    detector_model: str | None = None,
) -> dict[str, Any]:
    """Capture real camera observations for experimental PAD.

    Returns a dict with observations metadata; never saves images by default.
    """
    cv2 = _load_cv2()
    if cv2 is None:
        return {"ok": False, "reason": "OPENCV_UNAVAILABLE", "observations": []}

    # Resolve detector model path from project defaults.
    if detector_model is None:
        try:
            from ..paths import DETECTOR_MODEL
            detector_model = str(DETECTOR_MODEL)
        except Exception:
            detector_model = ""

    detector = None
    det_reason = "DETECTOR_NOT_LOADED"
    if detector_model:
        try:
            from pathlib import Path
            if Path(detector_model).is_file():
                detector = cv2.FaceDetectorYN.create(detector_model, "", (640, 360), 0.6, 0.3, 5000)
                det_reason = "OK"
            else:
                det_reason = "DETECTOR_MODEL_MISSING"
        except Exception as e:
            det_reason = f"DETECTOR_LOAD_FAILED:{type(e).__name__}"

    try:
        from ..camera import CameraManager, choose_camera, device_to_index, _v4l2_info
    except Exception as e:
        return {"ok": False, "reason": f"CAMERA_MODULE_UNAVAILABLE:{type(e).__name__}", "observations": []}

    # Resolve index from a strict /dev/videoN path, falling back to discovery.
    idx = camera_index
    if idx is None:
        try:
            idx = device_to_index(device_path)
        except (ValueError, TypeError):
            try:
                idx = choose_camera()
            except Exception as e:
                return {"ok": False, "reason": f"CAMERA_SELECTION_FAILED:{type(e).__name__}", "observations": []}

    max_frames = max(4, min(int(max_frames), MAX_FRAMES))
    max_seconds = max(0.5, min(float(max_seconds), MAX_CAPTURE_SECONDS))

    observations: list[FrameObservation] = []
    errors: list[str] = []
    face_detected = 0
    invalid = 0
    read_errors = 0
    frame_drops = 0
    processing_total = 0.0
    read_wait_total = 0.0
    capture_start = time.monotonic()
    camera_init_start = time.perf_counter()
    camera_init_ms = 0.0
    frame_index = 0
    prev_ts = None
    actual = {
        "index": idx,
        "device_path": device_path,
        "available": False,
        "pixel_format": "",
        "resolution": "",
        "observed_fps": None,
    }

    try:
        # Best-effort identity/format probe (do not fail hard except missing device).
        try:
            info = _v4l2_info(int(idx))
            actual["pixel_format"] = info.get("pixel_format") or ""
        except Exception:
            pass

        with CameraManager(int(idx)) as cam:
            camera_init_ms = (time.perf_counter() - camera_init_start) * 1000.0
            # Warmup/read settings
            try:
                actual["resolution"] = f"{int(cam.cap.get(cv2.CAP_PROP_FRAME_WIDTH))}x{int(cam.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}"
            except Exception:
                pass
            t0 = time.monotonic()
            while len(observations) < max_frames and (time.monotonic() - t0) < max_seconds:
                read_start = time.perf_counter()
                try:
                    frame = cam.read()
                except Exception as e:
                    read_errors += 1
                    errors.append(f"READ:{type(e).__name__}")
                    break
                finally:
                    read_wait_total += (time.perf_counter() - read_start) * 1000.0
                ts = time.monotonic_ns()
                if prev_ts is not None and (ts - prev_ts) > 200_000_000:
                    frame_drops += 1
                prev_ts = ts
                proc_t0 = time.perf_counter()
                obs, face_ok, face_reason = observation_from_frame(
                    frame,
                    frame_index=frame_index,
                    timestamp_ns=ts,
                    detector=detector,
                    cv2_module=cv2 if detector is not None else None,
                )
                if face_ok:
                    face_detected += 1
                ok, reason = validate_observation(obs, now_ns=ts)
                if ok:
                    observations.append(obs)
                else:
                    invalid += 1
                    if reason not in errors:
                        errors.append(f"INVALID:{reason}")
                processing_total += (time.perf_counter() - proc_t0) * 1000.0
                frame_index += 1
        elapsed = time.monotonic() - capture_start
        actual["available"] = True
        if elapsed > 0:
            actual["observed_fps"] = round(frame_index / elapsed, 2)
        return {
            "ok": len(observations) > 0,
            "reason": "OK" if observations else "NO_VALID_OBSERVATIONS",
            "device": actual,
            "detector": det_reason,
            "frames_captured": frame_index,
            "valid_observations": len(observations),
            "invalid_observations": invalid,
            "faces_detected": face_detected,
            "frame_drops": frame_drops,
            "capture_errors": read_errors,
            "camera_init_ms": round(camera_init_ms, 3),
            "read_wait_ms_total": round(read_wait_total, 3),
            "processing_ms_total": round(processing_total, 3),
            "read_wait_ms_per_frame": round(read_wait_total / frame_index, 3) if frame_index else None,
            "processing_ms_per_frame": round(processing_total / frame_index, 3) if frame_index else None,
            "elapsed_seconds": round(elapsed, 3),
            "errors": errors[:10],
            "observations": observations,
        }
    except Exception as e:
        return {
            "ok": False,
            "reason": f"CAMERA_ERROR:{type(e).__name__}",
            "device": actual,
            "detector": det_reason,
            "frames_captured": frame_index,
            "valid_observations": len(observations),
            "invalid_observations": invalid,
            "faces_detected": face_detected,
            "camera_init_ms": round(camera_init_ms, 3),
            "read_wait_ms_total": round(read_wait_total, 3),
            "processing_ms_total": round(processing_total, 3),
            "elapsed_seconds": round(time.monotonic() - capture_start, 3),
            "errors": (errors + [f"{type(e).__name__}:{e}"])[:10],
            "observations": observations,
        }
