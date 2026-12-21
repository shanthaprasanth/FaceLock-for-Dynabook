"""Camera lease and lifecycle tests with a mocked OpenCV capture."""

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from facelock.camera import (
    CameraBusy,
    CameraLease,
    CameraManager,
    CameraUnavailable,
    _v4l2_info,
    choose_camera,
    detect_cameras,
    read_camera_config,
    verify_camera_identity,
)


class FakeCapture:
    instances = []

    def __init__(self, index):
        self.index = index
        self.released = False
        self.frames = 0
        FakeCapture.instances.append(self)

    def isOpened(self):
        return True

    def set(self, *args):
        return True

    def get(self, prop):
        return 640

    def read(self):
        self.frames += 1
        import numpy as np
        return True, np.zeros((10, 10, 3), dtype=np.uint8)

    def release(self):
        self.released = True


def fake_cv2():
    module = types.SimpleNamespace(
        VideoCapture=FakeCapture,
        CAP_PROP_FRAME_WIDTH=1,
        CAP_PROP_FRAME_HEIGHT=2,
        CAP_PROP_FPS=3,
    )
    return module


class CameraLeaseTests(unittest.TestCase):
    def test_lease_is_exclusive_and_releasable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "camera.lock"
            a = CameraLease(path)
            b = CameraLease(path)
            a.acquire()
            self.assertTrue(a.held)
            with self.assertRaises(CameraBusy):
                b.acquire()
            a.release()
            self.assertFalse(a.held)
            b.acquire()
            self.assertTrue(b.held)
            b.release()

    def test_context_manager_releases_on_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            lease = CameraLease(Path(tmp) / "camera.lock")
            with self.assertRaises(ValueError):
                with lease:
                    raise ValueError("boom")
            self.assertFalse(lease.held)


class CameraManagerTests(unittest.TestCase):
    def setUp(self):
        FakeCapture.instances.clear()

    def test_open_read_close_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(sys.modules, {"cv2": fake_cv2()}):
                with CameraManager(2, lease_path=Path(tmp) / "camera.lock") as cam:
                    self.assertTrue(cam.lease.held)
                    frame = cam.read()
                    self.assertEqual(frame.shape, (10, 10, 3))
                self.assertFalse(cam.lease.held)
                self.assertTrue(FakeCapture.instances[0].released)
                with self.assertRaises(CameraUnavailable):
                    cam.read()

    def test_open_failure_releases_lease(self):
        class BrokenCapture(FakeCapture):
            def isOpened(self):
                return False

        module = fake_cv2()
        module.VideoCapture = BrokenCapture
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(sys.modules, {"cv2": module}):
                cam = CameraManager(9, lease_path=Path(tmp) / "camera.lock")
                with self.assertRaises(CameraUnavailable):
                    cam.__enter__()
                self.assertFalse(cam.lease.held)

    def test_second_manager_cannot_open_same_camera(self):
        with tempfile.TemporaryDirectory() as tmp:
            lease_path = Path(tmp) / "camera.lock"
            with patch.dict(sys.modules, {"cv2": fake_cv2()}):
                with CameraManager(2, lease_path=lease_path):
                    with self.assertRaises(CameraBusy):
                        with CameraManager(2, lease_path=lease_path):
                            pass


class CameraConfigTests(unittest.TestCase):
    def test_config_preserves_explicit_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text("# FaceLock config\n[camera]\nindex = 4\nprefer_ir = true\n")
            self.assertEqual(read_camera_config(path)["index"], 4)
            self.assertEqual(choose_camera(config=read_camera_config(path), explicit_index=7), 7)

    def test_missing_config_defaults_to_ir_preference(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = read_camera_config(Path(tmp) / "missing.toml")
            self.assertTrue(config["prefer_ir"])
            self.assertIsNone(config["index"])

    def test_v4l2_info_parses_grey_and_excludes_metadata_nodes(self):
        ir_out = (
            "Driver Info:\n"
            "\tCard type        : Web Camera - HD: Face Authentic\n"
            "\tBus info         : usb-0000:00:14.0-6\n"
            "\tDevice Caps      : 0x04200001\n"
            "\t\tVideo Capture\n"
            "\t\tStreaming\n"
            "Format Video Capture:\n"
            "\tPixel Format      : 'GREY' (8-bit Greyscale)\n"
        )
        meta_out = (
            "Driver Info:\n"
            "\tCard type        : Web Camera - HD: Face Authentic\n"
            "\tDevice Caps      : 0x04a00000\n"
            "\t\tMetadata Capture\n"
            "\t\tStreaming\n"
        )
        with patch("facelock.camera.os.path.exists", return_value=True), \
             patch("facelock.camera.subprocess.run", side_effect=[
                 types.SimpleNamespace(stdout=ir_out),
                 types.SimpleNamespace(stdout=meta_out),
             ]):
            ir_info = _v4l2_info(2)
            meta_info = _v4l2_info(3)
        self.assertEqual(ir_info["pixel_format"], "GREY")
        self.assertTrue(ir_info["is_video_capture"])
        self.assertFalse(meta_info["is_video_capture"])

    def test_detect_cameras_prefers_ir_over_rgb_yuyv(self):
        def fake_exists(path):
            return path in ("/dev/video0", "/dev/video2", "/dev/video3")

        def fake_v4l2(idx):
            if idx == 0:
                return {"card": "Web Camera - HD", "pixel_format": "YUYV", "bus_info": "usb", "is_video_capture": True}
            if idx == 2:
                return {"card": "Web Camera - HD: Face Authentic", "pixel_format": "GREY", "bus_info": "usb", "is_video_capture": True}
            return {"card": "Meta", "pixel_format": "", "bus_info": "usb", "is_video_capture": False}

        def fake_usb(idx):
            if idx == 2:
                return {"vendor_id": "04f2", "product_id": "b6f0", "serial": "0001", "interface": "02"}
            return {"vendor_id": "04f2", "product_id": "b6f0", "serial": "0001", "interface": "00"}

        with patch.dict(sys.modules, {"cv2": fake_cv2()}), \
             patch("facelock.camera.os.path.exists", side_effect=fake_exists), \
             patch("facelock.camera._v4l2_info", side_effect=fake_v4l2), \
             patch("facelock.camera._usb_identity", side_effect=fake_usb):
            cams = detect_cameras(max_index=4, probe_frames=False)
        self.assertEqual([c["index"] for c in cams], [2, 0])
        self.assertTrue(cams[0]["ir_likely"])
        self.assertFalse(cams[1]["ir_likely"])
        self.assertEqual(choose_camera(config={"index": None, "prefer_ir": True}, cameras=cams), 2)

    def test_verify_camera_identity_rejects_mismatch(self):
        with patch("facelock.camera.os.path.exists", return_value=True), \
             patch("facelock.camera._v4l2_info", return_value={"card": "Cam", "pixel_format": "YUYV", "bus_info": "usb", "is_video_capture": True}), \
             patch("facelock.camera._usb_identity", return_value={"vendor_id": "04f2", "product_id": "b6f0", "serial": "0001", "interface": "00"}):
            with self.assertRaises(CameraUnavailable):
                verify_camera_identity(0, expected_vendor="04f2", expected_interface="02", require_ir_format=True)

    def test_verify_camera_identity_rejects_missing_pixel_format_when_ir_required(self):
        with patch("facelock.camera.os.path.exists", return_value=True), \
             patch("facelock.camera._v4l2_info", return_value={"card": "Cam", "pixel_format": None, "bus_info": "usb", "is_video_capture": True}):
            with self.assertRaises(CameraUnavailable):
                verify_camera_identity(2, require_ir_format=True)

    def test_close_releases_lease_even_if_capture_release_fails(self):
        class FailingReleaseCapture(FakeCapture):
            def release(self):
                raise RuntimeError("release failure")

        module = fake_cv2()
        module.VideoCapture = FailingReleaseCapture
        with tempfile.TemporaryDirectory() as tmp:
            lease_path = Path(tmp) / "camera.lock"
            with patch.dict(sys.modules, {"cv2": module}):
                cam = CameraManager(2, lease_path=lease_path).__enter__()
                self.assertTrue(cam.lease.held)
                with self.assertRaises(RuntimeError):
                    cam.close()
                self.assertFalse(cam.lease.held)
                self.assertIsNone(cam.cap)

    def test_reopen_replaces_capture_keeping_lease(self):
        FakeCapture.instances.clear()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(sys.modules, {"cv2": fake_cv2()}):
                with CameraManager(2, lease_path=Path(tmp) / "camera.lock") as cam:
                    first = FakeCapture.instances[0]
                    cam.reopen()
                    self.assertTrue(first.released)
                    self.assertTrue(cam.lease.held)
                    self.assertEqual(len(FakeCapture.instances), 2)


class CameraLeaseHardeningTests(unittest.TestCase):
    def test_lease_symlink_is_rejected_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            victim = Path(tmp) / "victim"
            victim.write_text("keep", encoding="utf-8")
            lease = Path(tmp) / "camera.lock"
            lease.symlink_to(victim)
            with self.assertRaises(CameraUnavailable):
                CameraLease(lease).acquire()
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep")
            self.assertTrue(lease.is_symlink())


class CameraReopenIdentityTests(unittest.TestCase):
    TARGET = {"vendor_id": "04f2", "product_id": "b6f0", "serial": "0001", "interface": "02"}
    OTHER = {"vendor_id": "04f2", "product_id": "b6f0", "serial": "0002", "interface": "02"}

    def test_reopen_rejects_camera_identity_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(sys.modules, {"cv2": fake_cv2()}), \
                 patch("facelock.camera._usb_identity", side_effect=[self.TARGET, self.OTHER]):
                cam = CameraManager(2, lease_path=Path(tmp) / "camera.lock")
                try:
                    with cam:
                        self.assertIsNotNone(cam.expected_identity)
                        with self.assertRaises(CameraUnavailable):
                            cam.reopen()
                finally:
                    cam.close()
                self.assertFalse(cam.lease.held)

    def test_reopen_allows_when_metadata_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(sys.modules, {"cv2": fake_cv2()}), \
                 patch("facelock.camera._usb_identity", side_effect=[self.TARGET, {}]):
                cam = CameraManager(2, lease_path=Path(tmp) / "camera.lock")
                try:
                    with cam:
                        cam.reopen()
                        self.assertIsNotNone(cam.cap)
                finally:
                    cam.close()


if __name__ == "__main__":
    unittest.main()
