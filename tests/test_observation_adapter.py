"""Deterministic regression tests for real camera observation handling."""

import time
import types
import unittest

import numpy as np

from facelock.experimental_pad.capture import observation_from_frame
from facelock.experimental_pad.diagnostics import collect_experimental_diagnostics
from facelock.experimental_pad.fusion import evaluate_experimental_pad
from facelock.experimental_pad.types import ExperimentalPadDecision, FrameObservation
from facelock.experimental_pad.validation import validate_observation, validate_sequence


def _fake_cv2():
    return types.SimpleNamespace(
        COLOR_GRAY2BGR=8,
        cvtColor=lambda g, code=None: np.repeat(g[:, :, None], 3, axis=2),
    )


class FakeDetector:
    def __init__(self, faces=None, error=False):
        self.faces = faces
        self.error = error
        self.size = None

    def setInputSize(self, size):
        self.size = size

    def detect(self, bgr):
        if self.error:
            raise RuntimeError("detector failed")
        return 1, self.faces


def _face(arr, x=20, y=20, w=60, h=60):
    arr[y:y+h, x:x+w] = 120
    return np.array([[x, y, w, h, x+12, y+20, x+48, y+20, x+30, y+40, x+18, y+50, x+42, y+50, 0.9]], dtype=np.float32)


class ObservationValidationTests(unittest.TestCase):
    def test_minimum_valid_bounding_box(self):
        frame = np.full((120, 160), 40, dtype=np.uint8)
        obs = FrameObservation(time.monotonic_ns(), 0, frame, face_box=(10, 10, 40, 40))
        self.assertEqual(validate_observation(obs)[1], "OK")

    def test_undersized_box_rejected(self):
        frame = np.full((120, 160), 40, dtype=np.uint8)
        obs = FrameObservation(time.monotonic_ns(), 0, frame, face_box=(10, 10, 39, 40))
        self.assertEqual(validate_observation(obs)[1], "FACE_BOX_TOO_SMALL")

    def test_wrong_coordinate_scale_and_out_of_range_rejected(self):
        frame = np.full((120, 160), 40, dtype=np.uint8)
        now = time.monotonic_ns()
        obs = FrameObservation(now, 0, frame, face_box=(100, 100, 120, 120))
        self.assertEqual(validate_observation(obs)[1], "FACE_BOX_OUT_OF_RANGE")
        obs2 = FrameObservation(now, 0, frame, face_box=(-1, 10, 60, 60))
        self.assertEqual(validate_observation(obs2)[1], "FACE_BOX_OUT_OF_RANGE")
        obs3 = FrameObservation(now, 0, frame, face_box=(20, 20, 60, 60),
                                landmarks=np.array([[1600, 1200], [20, 20], [30, 30], [40, 40], [50, 50]], dtype=np.float32))
        self.assertEqual(validate_observation(obs3)[1], "LANDMARKS_OUT_OF_RANGE")

    def test_missing_landmarks_and_small_face_distinguished(self):
        now = time.monotonic_ns()
        frame = np.full((120, 160), 40, dtype=np.uint8)
        no_face = FrameObservation(now, 0, frame, face_box=None, landmarks=None)
        self.assertEqual(validate_observation(no_face)[1], "OK")
        small = FrameObservation(now, 1, frame, face_box=(0, 0, 10, 10), landmarks=None)
        self.assertEqual(validate_observation(small)[1], "FACE_BOX_TOO_SMALL")
        bad_lm = FrameObservation(now, 2, frame, face_box=(20, 20, 60, 60),
                                  landmarks=np.array([[np.nan, 1], [1, 1], [1, 1], [1, 1], [1, 1]], dtype=np.float32))
        self.assertEqual(validate_observation(bad_lm)[1], "NONFINITE_LANDMARKS")

    def test_sequence_order_freshness_and_resolutions(self):
        now = time.monotonic_ns()
        a = FrameObservation(now, 0, np.full((120, 160), 40, dtype=np.uint8))
        b = FrameObservation(now + 100_000_000, 1, np.full((240, 320), 40, dtype=np.uint8))
        # Different resolution is valid (validated per frame).
        self.assertTrue(validate_observation(a)[0])
        self.assertTrue(validate_observation(b)[0])
        stale = FrameObservation(now - 10_000_000_000, 2, np.full((120, 160), 40, dtype=np.uint8))
        self.assertEqual(validate_observation(stale, now_ns=now)[1], "STALE_FRAME")
        future = FrameObservation(now + 2_000_000_000, 2, np.full((120, 160), 40, dtype=np.uint8))
        self.assertEqual(validate_observation(future, now_ns=now)[1], "FUTURE_FRAME")


class ObservationAdapterTests(unittest.TestCase):
    def test_mocked_camera_frame_creates_valid_observation(self):
        now = time.monotonic_ns()
        frame = np.full((120, 160), 40, dtype=np.uint8)
        faces = _face(frame)
        obs, face_ok, reason = observation_from_frame(
            frame, frame_index=0, timestamp_ns=now,
            detector=FakeDetector(faces), cv2_module=_fake_cv2(),
        )
        self.assertTrue(face_ok)
        self.assertEqual(reason, "FACE_DETECTED")
        self.assertEqual(obs.face_box, (20, 20, 60, 60))
        self.assertEqual(obs.landmarks.shape, (5, 2))
        self.assertEqual(obs.source, "camera")
        self.assertEqual(obs.frame_index, 0)

    def test_missing_face_is_honest_not_fabricated(self):
        frame = np.full((120, 160), 40, dtype=np.uint8)
        obs, face_ok, reason = observation_from_frame(
            frame, frame_index=1, timestamp_ns=time.monotonic_ns(),
            detector=FakeDetector(None), cv2_module=_fake_cv2(),
        )
        self.assertFalse(face_ok)
        self.assertIsNone(obs.face_box)
        self.assertIsNone(obs.landmarks)
        self.assertEqual(reason, "NO_FACE")

    def test_multiple_faces_reported_conservatively(self):
        frame = np.full((120, 160), 40, dtype=np.uint8)
        f1 = _face(frame, 10, 20, 50, 50)
        f2 = _face(frame, 70, 20, 60, 60)
        faces = np.vstack([f1, f2])
        obs, face_ok, reason = observation_from_frame(
            frame, frame_index=4, timestamp_ns=time.monotonic_ns(),
            detector=FakeDetector(faces), cv2_module=_fake_cv2(),
        )
        self.assertTrue(face_ok)
        self.assertEqual(reason, "MULTIPLE_FACES_LARGEST_USED")
        self.assertEqual(obs.face_box, (70, 20, 60, 60))

    def test_small_detected_face_reported_as_too_small_not_synthetic_crop(self):
        frame = np.full((120, 160), 40, dtype=np.uint8)
        faces = _face(frame, 20, 20, 20, 30)
        obs, face_ok, reason = observation_from_frame(
            frame, frame_index=2, timestamp_ns=time.monotonic_ns(),
            detector=FakeDetector(faces), cv2_module=_fake_cv2(),
        )
        self.assertFalse(face_ok)
        self.assertIsNone(obs.face_box)
        self.assertEqual(reason, "FACE_BOX_TOO_SMALL")

    def test_detector_error_does_not_fabricate_landmarks(self):
        frame = np.full((120, 160), 40, dtype=np.uint8)
        obs, face_ok, reason = observation_from_frame(
            frame, frame_index=3, timestamp_ns=time.monotonic_ns(),
            detector=FakeDetector(error=True), cv2_module=_fake_cv2(),
        )
        self.assertFalse(face_ok)
        self.assertIsNone(obs.landmarks)
        self.assertIn("DETECT_ERROR", reason)


class DiagnosticsTests(unittest.TestCase):
    def test_synthetic_self_check_uses_valid_face_box_and_remains_non_auth(self):
        data = collect_experimental_diagnostics("/dev/video2")
        self.assertFalse(data["hardware_pad_validated"])
        sc = data["synthetic_self_check"]
        self.assertNotEqual(sc["decision"], "INSUFFICIENT_DATA")
        self.assertNotIn("FACE_BOX_TOO_SMALL", sc["reason"])
        self.assertFalse(sc["authenticates"])

    def test_boolean_cannot_satisfy_required_challenge(self):
        now = time.monotonic_ns()
        frame = np.full((120, 160), 40, dtype=np.uint8)
        faces = _face(frame)
        obs = []
        for i in range(6):
            img = frame.copy()
            faces_i = faces.copy()
            faces_i[0] += i
            o, _, _ = observation_from_frame(img, frame_index=i, timestamp_ns=now + i * 100_000_000,
                                              detector=FakeDetector(faces_i), cv2_module=_fake_cv2())
            obs.append(o)
        res = evaluate_experimental_pad(obs, now_ns=now + 700_000_000,
                                        require_challenge=True, challenge_passed=True)
        self.assertEqual(res.decision, ExperimentalPadDecision.CHALLENGE_FAILED)

    def test_experimental_pass_never_authenticates(self):
        now = time.monotonic_ns()
        obs = []
        for i in range(8):
            frame = np.full((120, 160), 35 + (i % 2) * 10, dtype=np.uint8)
            x = 20 + (i % 4)
            y = 20 + (i % 2)
            frame[y:y+60, x:x+50] = 130 + ((np.arange(50)[None, :] * 3 + np.arange(60)[:, None] * 2 + i * 7) % 17)
            lm = np.array([[x+10,y+15],[x+40,y+15],[x+25+(i%3)-1,y+30],[x+15,y+48],[x+35,y+48]], dtype=np.float32)
            obs.append(FrameObservation(now + i*100_000_000, i, frame, (x,y,50,60), lm, 0.8,
                                        frame_mean=float(np.mean(frame)), frame_std=float(np.std(frame)), source="synthetic"))
        res = evaluate_experimental_pad(obs, now_ns=obs[-1].timestamp_ns + 1_000_000)
        self.assertEqual(res.decision, ExperimentalPadDecision.PASS)
        self.assertFalse(res.authenticates)
        self.assertFalse(res.to_dict()["authenticates"])


if __name__ == "__main__":
    unittest.main()
