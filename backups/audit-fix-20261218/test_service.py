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
        with patch.object(eng, "_load_enrollment", return_value=STORED), \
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
        with patch.object(eng, "_load_enrollment", return_value=STORED), \
             patch.object(eng, "_load_models", return_value=(BadDetector(), object())), \
             patch.object(eng, "choose_camera", return_value=2), \
             patch.object(eng, "CameraManager", FakeManager), \
             patch.object(eng, "write_status", side_effect=lambda state, *a, **kw: None), \
             patch.object(eng.time, "sleep", return_value=None):
            eng.run_engine(max_frames=3)
        self.assertTrue(FakeManager.closed)

    def test_camera_busy_is_reported_and_lease_not_used(self):
        captured = []

        def boom(*args, **kwargs):
            raise CameraBusy("busy")

        with patch.object(eng, "_load_enrollment", return_value=STORED), \
             patch.object(eng, "_load_models", return_value=(object(), object())), \
             patch.object(eng, "choose_camera", return_value=2), \
             patch.object(eng, "CameraManager", side_effect=boom), \
             patch.object(eng, "write_status", side_effect=lambda state, *a, **kw: captured.append(state)):
            with self.assertRaises(CameraBusy):
                eng.run_engine(max_frames=1)
        self.assertIn(State.CAMERA_ERROR, captured)
        self.assertEqual(captured[-1], State.STOPPED)


if __name__ == "__main__":
    unittest.main()
