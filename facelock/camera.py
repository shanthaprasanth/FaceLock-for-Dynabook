"""Camera discovery, single-owner lease and lifecycle management."""

import errno
import fcntl
import os
import re
import subprocess
import time

from .paths import CAMERA_LEASE, CONFIG_FILE

MAX_PROBE_INDEX = 8
TARGET_USB_VENDOR = "04f2"
TARGET_USB_PRODUCT = "b6f0"
TARGET_USB_INTERFACE = "02"


def device_to_index(device_path, max_index=MAX_PROBE_INDEX):
    """Resolve a strict ``/dev/videoN`` path to its integer camera index."""
    match = re.fullmatch(r"/dev/video(\d+)", str(device_path).strip())
    if not match:
        raise ValueError(f"unsupported camera device path: {device_path!r}")
    index = int(match.group(1))
    if index > int(max_index):
        raise ValueError(f"camera index {index} exceeds configured maximum {max_index}")
    return index


class CameraBusy(RuntimeError):
    """Another FaceLock process already owns the camera lease."""


class CameraUnavailable(RuntimeError):
    """The requested camera could not be opened or read."""


class CameraIdentityChanged(CameraUnavailable):
    """The device node now refers to a different camera than at open time."""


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
        try:
            fd = os.open(
                self.path,
                os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                0o600,
            )
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise CameraUnavailable(
                    f"camera lease is not a regular file: {self.path}"
                ) from exc
            raise
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                raise CameraBusy(f"camera lease busy: {self.path}") from exc
            raise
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
    """Return dict with card, pixel_format, bus_info, is_video_capture using v4l2-ctl."""
    device = f"/dev/video{index}"
    result = {
        "card": None,
        "pixel_format": None,
        "bus_info": None,
        "is_video_capture": True,
    }
    if not os.path.exists(device):
        return result
    try:
        out = subprocess.run(
            ["v4l2-ctl", "--device", device, "--all"],
            capture_output=True, text=True, timeout=2,
        ).stdout
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return result
    in_device_caps = False
    has_video_cap = False
    saw_device_caps = False
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("Card type"):
            result["card"] = stripped.split(":", 1)[-1].strip()
        elif stripped.startswith("Bus info"):
            result["bus_info"] = stripped.split(":", 1)[-1].strip()
        elif stripped.startswith("Device Caps"):
            in_device_caps = True
            saw_device_caps = True
        elif in_device_caps and line.startswith("\t\t"):
            if stripped == "Video Capture":
                has_video_cap = True
        elif in_device_caps and not line.startswith("\t\t"):
            in_device_caps = False
        if "Pixel Format" in stripped and "'" in stripped:
            result["pixel_format"] = stripped.split("'", 1)[1].split("'", 1)[0]
    if saw_device_caps:
        result["is_video_capture"] = has_video_cap
    return result


def _usb_identity(index):
    """Return USB identity metadata (vendor_id, product_id, serial, interface) if available."""
    device = f"/dev/video{index}"
    ident = {"vendor_id": "", "product_id": "", "serial": "", "interface": ""}
    if not os.path.exists(device):
        return ident
    try:
        out = subprocess.run(
            ["udevadm", "info", "--query=property", "--name", device],
            capture_output=True, text=True, timeout=2,
        ).stdout
        for line in out.splitlines():
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k == "ID_VENDOR_ID":
                ident["vendor_id"] = v.strip().lower()
            elif k == "ID_MODEL_ID":
                ident["product_id"] = v.strip().lower()
            elif k == "ID_SERIAL_SHORT":
                ident["serial"] = v.strip()
            elif k == "ID_USB_INTERFACE_NUM":
                ident["interface"] = v.strip().lower()
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        pass
    return ident


def verify_camera_identity(
    index,
    expected_vendor=None,
    expected_product=None,
    expected_serial=None,
    expected_interface=None,
    require_ir_format=False,
):
    """Verify a V4L2 device node matches expected hardware/IR attributes."""
    device = f"/dev/video{int(index)}"
    if not os.path.exists(device):
        raise CameraUnavailable(f"camera device missing: {device}")
    vinfo = _v4l2_info(index)
    if not vinfo["is_video_capture"]:
        raise CameraUnavailable(f"{device} is not a Video Capture device")
    if require_ir_format:
        fmt = (vinfo.get("pixel_format") or "").upper()
        if fmt not in ("GREY", "Y8", "Y10", "Y16"):
            raise CameraUnavailable(f"{device} pixel format {vinfo.get('pixel_format')!r} is not IR greyscale")
    if any(v is not None for v in (expected_vendor, expected_product, expected_serial, expected_interface)):
        ident = _usb_identity(index)
        checks = [
            ("vendor_id", expected_vendor),
            ("product_id", expected_product),
            ("serial", expected_serial),
            ("interface", expected_interface),
        ]
        for key, expected in checks:
            if expected is not None and ident.get(key, "").lower() != str(expected).lower():
                raise CameraUnavailable(
                    f"{device} USB {key} mismatch: got {ident.get(key)!r}, expected {expected!r}"
                )
    return True


def detect_cameras(max_index=MAX_PROBE_INDEX, probe_frames=True):
    """Probe cameras and rank likely IR devices first.

    Returns a list of dicts: index, device, card, pixel_format, width, height,
    ir_likely, score, accessible, vendor_id, product_id, serial, interface.
    """
    import cv2

    found = []
    for index in range(max_index + 1):
        device = f"/dev/video{index}"
        if not os.path.exists(device):
            continue
        vinfo = _v4l2_info(index)
        if not vinfo["is_video_capture"]:
            continue
        ident = _usb_identity(index)
        info = {
            "index": index,
            "device": device,
            "card": vinfo["card"] or "",
            "pixel_format": vinfo["pixel_format"] or "",
            "width": 0,
            "height": 0,
            "ir_likely": False,
            "score": 0,
            "accessible": False,
            "vendor_id": ident["vendor_id"],
            "product_id": ident["product_id"],
            "serial": ident["serial"],
            "interface": ident["interface"],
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
        if any(token in fmt for token in ("GREY", "Y8", "Y16", "Y10")):
            score += 10
            info["ir_likely"] = True
        if any(token in name for token in ("ir", "authentic", "face", "depth", "infrared")):
            score += 8
            info["ir_likely"] = True
        # Known Dynabook IR interface bonus
        if info["vendor_id"] == "04f2" and info["product_id"] == "b6f0" and info["interface"] == "02":
            score += 12
            info["ir_likely"] = True
        # Negative signals for RGB cameras
        if any(token in name for token in ("rgb", "bgr", "color", "webcam", "integrated")):
            score -= 5
            info["ir_likely"] = False
        if any(token in fmt for token in ("RGB", "BGR", "YUYV", "MJPG", "MJPEG", "H264")):
            score -= 3
            if fmt in ("RGB", "BGR", "MJPG", "MJPEG", "H264"):
                info["ir_likely"] = False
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


def _is_target_identity(ident):
    """True when metadata identifies the known Dynabook IR camera (VID/PID/if)."""
    return (
        (ident.get("vendor_id") or "").lower() == TARGET_USB_VENDOR
        and (ident.get("product_id") or "").lower() == TARGET_USB_PRODUCT
        and (ident.get("interface") or "").lower() == TARGET_USB_INTERFACE
    )


def _same_target_identity(current, expected):
    if not current:
        # udevadm metadata unavailable: cannot prove substitution, but the
        # original device was already verified as the target at open time.
        return True
    return (
        (current.get("vendor_id") or "").lower() == (expected.get("vendor_id") or "").lower()
        and (current.get("product_id") or "").lower() == (expected.get("product_id") or "").lower()
        and (current.get("interface") or "").lower() == (expected.get("interface") or "").lower()
    ) and not (
        (current.get("serial") or "")
        and (expected.get("serial") or "")
        and (current.get("serial") or "").lower() != (expected.get("serial") or "").lower()
    )


class CameraManager:
    """Open/close a camera under a shared single-owner lease."""

    def __init__(self, index, lease_path=None, width=640, height=360, fps=15):
        self.index = int(index)
        self.lease = CameraLease(lease_path)
        self.width = width
        self.height = height
        self.fps = fps
        self.cap = None
        self.expected_identity = None

    def _open_capture(self, verify_identity=True):
        import cv2

        cap = cv2.VideoCapture(self.index)
        if not cap.isOpened():
            cap.release()
            raise CameraUnavailable(f"cannot open /dev/video{self.index}")
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        cap.set(cv2.CAP_PROP_FPS, self.fps)
        if hasattr(cv2, "CAP_PROP_BUFFERSIZE"):
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        time.sleep(0.05)
        if verify_identity:
            ident = _usb_identity(self.index)
            if _is_target_identity(ident):
                self.expected_identity = ident
        return cap

    def __enter__(self):
        self.lease.acquire()
        try:
            self.cap = self._open_capture()
            return self
        except Exception:
            self.lease.release()
            raise

    def reopen(self):
        """Release and reopen the underlying VideoCapture while retaining the lease."""
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None
        if self.expected_identity is not None:
            current = _usb_identity(self.index)
            if not _same_target_identity(current, self.expected_identity):
                raise CameraIdentityChanged(
                    f"camera identity changed on /dev/video{self.index}; refusing to reuse"
                )
        self.cap = self._open_capture(verify_identity=False)
        return self

    def read(self):
        if self.cap is None:
            raise CameraUnavailable("camera is not open")
        ok, frame = self.cap.read()
        if not ok or frame is None:
            raise CameraUnavailable(f"read failed on /dev/video{self.index}")
        return frame

    def close(self):
        try:
            if self.cap is not None:
                self.cap.release()
        finally:
            self.cap = None
            self.lease.release()

    def __exit__(self, exc_type, exc, tb):
        self.close()
