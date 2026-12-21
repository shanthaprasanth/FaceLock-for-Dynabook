"""Engine service failure and shutdown tests."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

from facelock import engine as eng
from facelock.camera import CameraBusy, CameraUnavailable
from facelock.state import State

STORED = np.ones(4, dtype=np.float32) / 2.0


class FakeManager:
    closed = False
    frames = []

    def __init__(self, index, lease_path=None):
        self.index = index

    def __enter__(self):
        return self

    def read(self):
        if FakeManager.frames:
            return FakeManager.frames.pop(0)
        raise CameraUnavailable("fake read failure")

    def close(self):
        FakeManager.closed = True

    def __exit__(self, *args):
        self.close()


class ServiceFailureTests(unittest.TestCase):
    def setUp(self):
        FakeManager.closed = False
        FakeManager.frames = []

    def _run(self, frames=None):
        captured = []
        fake_cv2 = type("FakeCV2", (), {"COLOR_GRAY2BGR": 8, "cvtColor": lambda self, g, code=None: g})()
        with patch.dict(sys.modules, {"cv2": fake_cv2}), \
             patch.object(eng, "_load_enrollment", return_value=STORED), \
             patch.object(eng, "_load_models", return_value=(object(), object())), \
             patch.object(eng, "choose_camera", return_value=2), \
             patch.object(eng, "CameraManager", FakeManager), \
             patch.object(eng, "write_status", side_effect=lambda state, *a, **kw: captured.append(state)), \
             patch.object(eng.time, "sleep", return_value=None):
            eng.run_engine(max_frames=3 if frames is None else frames)
        return captured

    def test_camera_error_then_stopped(self):
        states = self._run()
        self.assertEqual(states[0], State.CAMERA_ERROR)
        self.assertEqual(states[-1], State.STOPPED)
        self.assertTrue(FakeManager.closed)

    def test_processing_error_then_stopped(self):
        class BadDetector:
            def setInputSize(self, size):
                pass

            def detect(self, frame):
                raise RuntimeError("fake cv2 error")

        frame = np.zeros((8, 8, 3), dtype=np.uint8) + 100
        FakeManager.frames = [frame, frame, frame]
        fake_cv2 = type("FakeCV2", (), {"COLOR_GRAY2BGR": 8, "cvtColor": lambda self=None, g=None, code=None: g})()
        with patch.dict(sys.modules, {"cv2": fake_cv2}), \
             patch.object(eng, "_load_enrollment", return_value=STORED), \
             patch.object(eng, "_load_models", return_value=(BadDetector(), object())), \
             patch.object(eng, "choose_camera", return_value=2), \
             patch.object(eng, "CameraManager", FakeManager), \
             patch.object(eng, "write_status", side_effect=lambda state, *a, **kw: None), \
             patch.object(eng.time, "sleep", return_value=None):
            eng.run_engine(max_frames=3)
        self.assertTrue(FakeManager.closed)

    def test_persistent_processing_error_stops_bounded_in_daemon_mode(self):
        class BadDetector:
            def setInputSize(self, size):
                pass

            def detect(self, frame):
                raise RuntimeError("persistent cv2 error")

        frame = np.zeros((8, 8, 3), dtype=np.uint8) + 100
        FakeManager.frames = [frame] * 10
        captured = []
        fake_cv2 = type("FakeCV2", (), {"COLOR_GRAY2BGR": 8, "cvtColor": lambda self=None, g=None, code=None: g})()
        with patch.dict(sys.modules, {"cv2": fake_cv2}), \
             patch.object(eng, "_load_enrollment", return_value=STORED), \
             patch.object(eng, "_load_models", return_value=(BadDetector(), object())), \
             patch.object(eng, "choose_camera", return_value=2), \
             patch.object(eng, "CameraManager", FakeManager), \
             patch.object(eng, "MAX_CONSECUTIVE_PROCESSING_ERRORS", 3), \
             patch.object(eng, "write_status", side_effect=lambda state, *a, **kw: captured.append(state)), \
             patch.object(eng.time, "sleep", return_value=None):
            eng.run_engine(max_frames=None)
        self.assertEqual(captured.count(State.PROCESSING_ERROR), 3)
        self.assertEqual(captured[-1], State.STOPPED)
        self.assertTrue(FakeManager.closed)

    def test_camera_busy_is_reported_and_lease_not_used(self):
        captured = []

        def boom(*args, **kwargs):
            raise CameraBusy("busy")

        fake_cv2 = type("FakeCV2", (), {"COLOR_GRAY2BGR": 8, "cvtColor": lambda self=None, g=None, code=None: g})()
        with patch.dict(sys.modules, {"cv2": fake_cv2}), \
             patch.object(eng, "_load_enrollment", return_value=STORED), \
             patch.object(eng, "_load_models", return_value=(object(), object())), \
             patch.object(eng, "choose_camera", return_value=2), \
             patch.object(eng, "CameraManager", side_effect=boom), \
             patch.object(eng, "write_status", side_effect=lambda state, *a, **kw: captured.append(state)):
            with self.assertRaises(CameraBusy):
                eng.run_engine(max_frames=1)
        self.assertIn(State.CAMERA_ERROR, captured)
        self.assertEqual(captured[-1], State.STOPPED)


class CameraIdentityChangeTests(unittest.TestCase):
    def test_identity_change_stops_engine_immediately(self):
        captured = []

        class Manager:
            def __init__(self, index, lease_path=None):
                pass

            def __enter__(self):
                return self

            def read(self):
                raise CameraUnavailable("unplugged")

            def reopen(self):
                raise eng.CameraIdentityChanged("camera identity changed")

            def close(self):
                pass

            def __exit__(self, *args):
                self.close()

        fake_cv2 = type("FakeCV2", (), {
            "COLOR_GRAY2BGR": 8,
            "cvtColor": lambda self, g, code=None: g,
        })()
        with patch.dict(sys.modules, {"cv2": fake_cv2}), \
             patch.object(eng, "_load_enrollment",
                          return_value=np.ones(128, dtype=np.float32) / np.sqrt(128)), \
             patch.object(eng, "_load_models", return_value=(object(), object())), \
             patch.object(eng, "choose_camera", return_value=2), \
             patch.object(eng, "CameraManager", Manager), \
             patch.object(eng, "write_status",
                          side_effect=lambda state, *a, **kw: captured.append(state)), \
             patch.object(eng.time, "sleep", return_value=None):
            eng.run_engine(max_frames=None)
        self.assertEqual(captured.count(State.CAMERA_ERROR), 10)
        self.assertEqual(captured[-1], State.STOPPED)

    def test_headless_enrollment_saves_atomically_and_blocks_overwrite(self):
        import tempfile
        import types
        from facelock import enroll as enr

        class FakeDetector:
            def setInputSize(self, sz):
                pass

            def detect(self, bgr):
                return 1, np.array([[10, 10, 50, 50, 0]], dtype=np.float32)

        class FakeRecognizer:
            def alignCrop(self, bgr, face):
                return bgr

            def feature(self, aligned):
                v = np.zeros((1, 128), dtype=np.float32)
                v[0, 0] = 3.0
                v[0, 1] = 4.0
                return v

        class FakeEnrCam:
            def __init__(self, index, lease_path=None):
                pass

            def __enter__(self):
                return self

            def read(self):
                return np.full((32, 32), 100, dtype=np.uint8)

            def __exit__(self, *args):
                pass

        fake_cv2 = types.SimpleNamespace(
            COLOR_GRAY2BGR=8,
            cvtColor=lambda g, code: np.repeat(g[:, :, None], 3, axis=2),
            destroyAllWindows=lambda: None,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "face-ir.npz"
            with patch.dict(sys.modules, {"cv2": fake_cv2}), \
                 patch.object(enr, "ENROLLMENT", target), \
                 patch.object(enr, "migrate_legacy_data", return_value={}), \
                 patch.object(enr, "_load_models", return_value=(FakeDetector(), FakeRecognizer())), \
                 patch.object(enr, "choose_camera", return_value=2), \
                 patch.object(enr, "CameraManager", FakeEnrCam), \
                 patch.object(enr.time, "sleep", return_value=None):
                ok = enr.run_enrollment(samples=3, force=False, headless=True)
                self.assertTrue(ok)
                self.assertTrue(target.exists())
                with np.load(target) as d:
                    emb = d["embedding"]
                    self.assertAlmostEqual(float(np.linalg.norm(emb)), 1.0, places=5)
                with self.assertRaises(SystemExit):
                    enr.run_enrollment(samples=3, force=False, headless=True)


if __name__ == "__main__":
    unittest.main()
