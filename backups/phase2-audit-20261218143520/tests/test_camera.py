"""Camera lease and lifecycle tests with a mocked OpenCV capture."""

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from facelock.camera import CameraBusy, CameraLease, CameraManager, CameraUnavailable, choose_camera, read_camera_config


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


if __name__ == "__main__":
    unittest.main()
