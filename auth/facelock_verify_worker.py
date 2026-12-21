#!/usr/bin/python3
"""Privileged face verification worker invoked only by facelock-authd.

Never reads user-writable status files or $HOME configuration.
Fails closed whenever hardware identity, camera lease, frame freshness,
embedding match, or validated PAD cannot be satisfied.
"""

import argparse
import os
import pathlib
import stat
import subprocess
import sys
import time

import numpy as np

THRESHOLD = 0.70
MIN_FRAME_MEAN = 28.0
REQUIRED_CONSECUTIVE_MATCHES = 5
EXPECTED_USB = {
    "ID_VENDOR_ID": "04f2",
    "ID_MODEL_ID": "b6f0",
    "ID_SERIAL_SHORT": "0001",
    "ID_USB_INTERFACE_NUM": "02",
}


def verify_ir_device(camera_path):
    path = pathlib.Path(camera_path)
    if not path.exists():
        return None, "CAMERA_INVALID"
    node = str(path.resolve())
    try:
        props = subprocess.run(
            ["udevadm", "info", "--query=property", "--name", node],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout.splitlines()
    except Exception:
        return None, "CAMERA_INVALID"
    prop_map = {}
    for line in props:
        if "=" in line:
            k, v = line.split("=", 1)
            prop_map[k] = v.strip().lower()
    for k, expected in EXPECTED_USB.items():
        if prop_map.get(k) != expected.lower():
            return None, "CAMERA_INVALID"
    try:
        fmt = subprocess.run(
            ["v4l2-ctl", "--device", node, "--get-fmt-video"],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout
    except Exception:
        return None, "CAMERA_INVALID"
    if "GREY" not in fmt or "640/360" not in fmt:
        return None, "CAMERA_INVALID"
    return node, None


def load_template(template_path):
    fd = os.open(template_path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        if os.geteuid() == 0 and (st.st_uid != 0 or (st.st_mode & 0o077) != 0):
            return None
        with os.fdopen(fd, "rb") as f:
            fd = -1
            with np.load(f, allow_pickle=False) as data:
                if "embedding" not in data:
                    return None
                emb = data["embedding"].astype(np.float32).flatten()
    finally:
        if fd >= 0:
            os.close(fd)
    if not np.all(np.isfinite(emb)):
        return None
    norm = float(np.linalg.norm(emb))
    if norm < 1e-9:
        return None
    return emb / norm


def check_hardware_pad(node, timeout_ms=2500):
    """Evaluate genuine PAD availability via facelock.pad provider discovery.

    The Dynabook 04f2:b6f0 interface 02 sensor only provides 2D 8-bit GREY frames
    and standard UVCH headers (no depth stream, no structured-light attestation).
    Software frame heuristics are NOT sufficient to defeat IR photo/screen/mask
    attacks. Therefore this hardware fails closed with PAD_UNAVAILABLE.
    """
    try:
        from facelock.pad import PadDecision, evaluate_pad
    except ImportError:
        repo_root = str(pathlib.Path(__file__).resolve().parent.parent)
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
        try:
            from facelock.pad import PadDecision, evaluate_pad
        except ImportError:
            return False, "PAD_UNAVAILABLE"

    res = evaluate_pad(node, evidence=None, timeout_ms=timeout_ms)
    if res.allow_auth:
        return True, "OK"
    if res.decision == PadDecision.FAIL:
        return False, "PAD_FAILED"
    return False, "PAD_UNAVAILABLE"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--uid", type=int, required=True)
    parser.add_argument("--template", required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--camera", required=True)
    parser.add_argument("--timeout-ms", type=int, default=2500)
    # Accepted for compatibility with existing invocations. PAD is mandatory in
    # this deny-only release; there is intentionally no opt-out flag.
    parser.add_argument(
        "--require-pad",
        action="store_true",
        help="accepted for compatibility; validated PAD is always required",
    )
    args = parser.parse_args()

    node, cam_err = verify_ir_device(args.camera)
    if cam_err:
        print(f"DENY {cam_err}")
        return 1

    pad_ok, pad_reason = check_hardware_pad(node, timeout_ms=args.timeout_ms)
    if not pad_ok:
        print(f"DENY {pad_reason}")
        return 1

    stored = load_template(args.template)
    if stored is None:
        print("DENY TEMPLATE_INVALID")
        return 1

    det_path = os.path.join(args.model_dir, "face_detection_yunet_2023mar.onnx")
    rec_path = os.path.join(args.model_dir, "face_recognition_sface_2021dec.onnx")
    if not (os.path.isfile(det_path) and os.path.isfile(rec_path)):
        print("DENY MODEL_INVALID")
        return 1

    import cv2

    detector = cv2.FaceDetectorYN.create(det_path, "", (640, 360), 0.6, 0.3, 5000)
    recognizer = cv2.FaceRecognizerSF.create(rec_path, "")

    import fcntl
    lock_path = "/run/facelock/camera.lock"
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    if not stat.S_ISREG(os.fstat(lock_fd).st_mode):
        os.close(lock_fd)
        print("DENY INTERNAL")
        return 1
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(lock_fd)
        print("DENY CAMERA_BUSY")
        return 1

    cap = None
    try:
        cap = cv2.VideoCapture(node)
        if not cap.isOpened():
            print("DENY CAMERA_INVALID")
            return 1
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)
        cap.set(cv2.CAP_PROP_FPS, 15)
        if hasattr(cv2, "CAP_PROP_BUFFERSIZE"):
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        deadline = time.monotonic() + max(0.1, args.timeout_ms / 1000.0)
        consecutive = 0
        while time.monotonic() < deadline:
            ok, frame = cap.read()
            if not ok or frame is None:
                consecutive = 0
                time.sleep(0.02)
                continue
            gray = frame[:, :, 0] if len(frame.shape) == 3 else frame
            if float(gray.mean()) < MIN_FRAME_MEAN:
                continue
            bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
            detector.setInputSize((bgr.shape[1], bgr.shape[0]))
            _, faces = detector.detect(bgr)
            if faces is None or len(faces) != 1:
                consecutive = 0
                continue
            aligned = recognizer.alignCrop(bgr, faces[0])
            feat = recognizer.feature(aligned).flatten().astype(np.float32)
            norm = float(np.linalg.norm(feat))
            if norm < 1e-9:
                consecutive = 0
                continue
            feat /= norm
            score = float(np.dot(stored, feat))
            if score >= THRESHOLD:
                consecutive += 1
                if consecutive >= REQUIRED_CONSECUTIVE_MATCHES:
                    # Still never emit PAD_PASS without verified PAD hardware.
                    print("DENY PAD_UNAVAILABLE")
                    return 1
            else:
                consecutive = 0
        print("DENY NO_MATCH")
        return 1
    finally:
        if cap is not None:
            cap.release()
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print("DENY INTERNAL")
        sys.exit(1)
