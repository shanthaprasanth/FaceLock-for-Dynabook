"""Camera discovery, single-owner lease and lifecycle management."""

import fcntl
import os
import re
import subprocess
import time

from .paths import CAMERA_LEASE, CONFIG_FILE

MAX_PROBE_INDEX = 8


class CameraBusy(RuntimeError):
    """Another FaceLock process already owns the camera lease."""


class CameraUnavailable(RuntimeError):
    """The requested camera could not be opened or read."""


class CameraLease:
    """Non-blocking advisory file lock shared by all FaceLock processes."""

    def __init__(self, path=None):
        self.path = str(path or CAMERA_LEASE)
        self.fd = None

    @property
    def held(self):
        return self.fd is not None

    def acquire(self):
        if self.held:
            return self
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            raise CameraBusy(f"camera lease busy: {self.path}") from exc
        self.fd = fd
        return self

    def release(self):
        if self.fd is None:
            return
        try:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
        finally:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc, tb):
        self.release()


def _v4l2_info(index):
    """Return (card, pixel_format) using v4l2-ctl when available."""
    device = f"/dev/video{index}"
    if not os.path.exists(device):
        return None, None
    try:
        out = subprocess.run(
            ["v4l2-ctl", "--device", device, "--info"],
            capture_output=True, text=True, timeout=2,
        ).stdout
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return None, None
    card = None
    pix = None
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("Card type"):
            card = stripped.split(":", 1)[-1].strip()
        if "Pixel Format" in stripped:
            pix = stripped.split("'", 1)[1].split("'", 1)[0] if "'" in stripped else None
    return card, pix


def detect_cameras(max_index=MAX_PROBE_INDEX, probe_frames=True):
    """Probe cameras and rank likely IR devices first.

    Returns a list of dicts: index, device, card, pixel_format, width, height,
    ir_likely, score, accessible.
    """
    import cv2

    found = []
    for index in range(max_index + 1):
        device = f"/dev/video{index}"
        if not os.path.exists(device):
            continue
        card, pix = _v4l2_info(index)
        info = {
            "index": index,
            "device": device,
            "card": card or "",
            "pixel_format": pix or "",
            "width": 0,
            "height": 0,
            "ir_likely": False,
            "score": 0,
            "accessible": False,
        }

        cap = cv2.VideoCapture(index)
        if cap.isOpened():
            info["accessible"] = True
            info["width"] = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            info["height"] = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            if probe_frames:
                cap.read()
            cap.release()
        found.append(info)

    for info in found:
        name = f"{info['card']} {info['device']}".lower()
        fmt = info["pixel_format"].upper()
        score = 0
        # Strong positive signals for IR cameras
        if any(token in fmt for token in ("GREY", "Y8", "Y16", "Y10", "YUYV")):
            score += 10
            info["ir_likely"] = True
        if any(token in name for token in ("ir", "authentic", "face", "depth", "infrared")):
            score += 8
            info["ir_likely"] = True
        # Negative signals for RGB cameras
        if any(token in name for token in ("rgb", "bgr", "color", "webcam", "integrated")):
            score -= 5
            info["ir_likely"] = False
        if any(token in fmt for token in ("RGB", "BGR", "YUYV", "MJPG", "MJPEG", "H264")):
            score -= 3
        # Resolution bonus for typical IR camera resolution
        if info["width"] == 640 and info["height"] == 360:
            score += 2
        # Accessibility penalty (but don't let it override strong IR signals)
        if not info["accessible"]:
            score -= 4
        info["score"] = score

    found.sort(key=lambda item: (-item["score"], item["index"]))
    return found


def read_camera_config(path=None):
    """Minimal parser for [camera] index / prefer_ir settings (no tomllib need)."""
    config = {"index": None, "prefer_ir": True}
    path = path or CONFIG_FILE
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return config
    section = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        if section != "camera" or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.split("#", 1)[0].strip().strip('"').strip("'")
        if key == "index":
            try:
                config["index"] = int(value)
            except ValueError:
                pass
        elif key in ("prefer_ir", "ir"):
            config["prefer_ir"] = value.lower() not in ("false", "0", "no", "off")
    return config


def choose_camera(config=None, cameras=None, explicit_index=None):
    """Return the configured camera index, or the best IR candidate."""
    if explicit_index is not None:
        return int(explicit_index)
    config = config or read_camera_config()
    if config.get("index") is not None:
        return int(config["index"])

    cameras = cameras if cameras is not None else detect_cameras()
    accessible = [c for c in cameras if c["accessible"]]
    pool = accessible if accessible else cameras
    if not pool:
        raise CameraUnavailable("no cameras detected")
    if config.get("prefer_ir", True):
        ir = [c for c in pool if c["ir_likely"]]
        if ir:
            return ir[0]["index"]
    return pool[0]["index"]


class CameraManager:
    """Open/close a camera under a shared single-owner lease."""

    def __init__(self, index, lease_path=None, width=640, height=360, fps=15):
        self.index = int(index)
        self.lease = CameraLease(lease_path)
        self.width = width
        self.height = height
        self.fps = fps
        self.cap = None

    def __enter__(self):
        self.lease.acquire()
        try:
            import cv2

            cap = cv2.VideoCapture(self.index)
            if not cap.isOpened():
                cap.release()
                raise CameraUnavailable(f"cannot open /dev/video{self.index}")
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            cap.set(cv2.CAP_PROP_FPS, self.fps)
            time.sleep(0.05)
            self.cap = cap
            return self
        except Exception:
            self.lease.release()
            raise

    def read(self):
        if self.cap is None:
            raise CameraUnavailable("camera is not open")
        ok, frame = self.cap.read()
        if not ok or frame is None:
            raise CameraUnavailable(f"read failed on /dev/video{self.index}")
        return frame

    def close(self):
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        self.lease.release()

    def __exit__(self, exc_type, exc, tb):
        self.close()
