"""Security regression tests for enrollment persistence and PAM fail-closed behavior."""

import os
import stat
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from facelock import enroll as enr
from facelock import engine as eng


def _valid_embedding(seed=0.0):
    vec = np.zeros(128, dtype=np.float32)
    vec[0] = 3.0 + seed
    vec[1] = 4.0
    return vec


class EmbeddingValidationTests(unittest.TestCase):
    def test_accepts_normalized_128_float_embedding(self):
        saved = enr._validate_embedding(_valid_embedding())
        self.assertEqual(saved.shape, (128,))
        self.assertAlmostEqual(float(np.linalg.norm(saved)), 1.0, places=6)

    def test_rejects_wrong_length(self):
        with self.assertRaises(ValueError):
            enr._validate_embedding(np.zeros(127, dtype=np.float32))

    def test_rejects_non_finite_values(self):
        bad = _valid_embedding().flatten()
        bad[10] = np.nan
        with self.assertRaises(ValueError):
            enr._validate_embedding(bad)

    def test_rejects_zero_norm(self):
        with self.assertRaises(ValueError):
            enr._validate_embedding(np.zeros(128, dtype=np.float32))


class SaveEnrollmentSecurityTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.target = self.root / "face-ir.npz"
        self.addCleanup(self._tmp.cleanup)

    def _write_existing(self, payload=b"existing-enrollment"):
        self.target.write_bytes(payload)
        return payload

    def test_save_creates_0600_regular_file_and_cleans_temp(self):
        enr._save_enrollment_atomic(self.target, _valid_embedding())
        self.assertTrue(self.target.is_file())
        self.assertFalse(self.target.is_symlink())
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)
        with np.load(self.target, allow_pickle=False) as data:
            emb = data["embedding"]
        self.assertEqual(emb.shape, (128,))
        self.assertAlmostEqual(float(np.linalg.norm(emb)), 1.0, places=6)
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_save_failure_preserves_existing_and_cleans_temp(self):
        before = self._write_existing(b"do-not-replace")
        with patch.object(enr.np, "savez_compressed", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                enr._save_enrollment_atomic(self.target, _valid_embedding())
        self.assertEqual(self.target.read_bytes(), before)
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_invalid_embedding_preserves_existing(self):
        before = self._write_existing(b"keep-me")
        for bad in (
            np.zeros(127, dtype=np.float32),
            np.full(128, np.nan, dtype=np.float32),
            np.zeros(128, dtype=np.float32),
        ):
            with self.subTest(bad=bad.shape):
                with self.assertRaises(ValueError):
                    enr._save_enrollment_atomic(self.target, bad)
        self.assertEqual(self.target.read_bytes(), before)

    def test_destination_symlink_is_replaced_not_followed(self):
        victim = self.root / "victim.bin"
        victim.write_bytes(b"secret")
        self.target.symlink_to(victim)
        enr._save_enrollment_atomic(self.target, _valid_embedding())
        self.assertEqual(victim.read_bytes(), b"secret")
        self.assertFalse(self.target.is_symlink())
        self.assertTrue(self.target.is_file())
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)

    def test_predictable_temp_symlink_is_not_followed(self):
        victim = self.root / "victim2.bin"
        victim.write_bytes(b"secret2")
        legacy_tmp = Path(f"{self.target}.tmp.{os.getpid()}.npz")
        legacy_tmp.symlink_to(victim)
        try:
            enr._save_enrollment_atomic(self.target, _valid_embedding())
            self.assertEqual(victim.read_bytes(), b"secret2")
            self.assertTrue(self.target.is_file())
            self.assertFalse(list(self.root.glob("*.tmp")))
        finally:
            if legacy_tmp.is_symlink():
                legacy_tmp.unlink()


class EnrollmentLockTests(unittest.TestCase):
    def test_second_lock_is_busy_and_first_releases(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / ".enroll.lock"
            with enr.enrollment_lock(lock_path):
                with self.assertRaises(enr.EnrollmentBusy):
                    with enr.enrollment_lock(lock_path):
                        pass
            with enr.enrollment_lock(lock_path):
                pass

    def test_run_enrollment_refuses_while_lock_held(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "face-ir.npz"
            np.savez(target, embedding=_valid_embedding().flatten())
            before = target.read_bytes()

            fake_cv2 = types.SimpleNamespace(
                COLOR_GRAY2BGR=8,
                cvtColor=lambda g, code: np.repeat(g[:, :, None], 3, axis=2),
                destroyAllWindows=lambda: None,
            )
            with patch.dict(sys.modules, {"cv2": fake_cv2}), \
                 patch.object(enr, "ENROLLMENT", target), \
                 patch.object(enr, "migrate_legacy_data", return_value={}):
                with enr.enrollment_lock():
                    with self.assertRaises(enr.EnrollmentBusy):
                        enr.run_enrollment(samples=3, force=True, headless=True)
            self.assertEqual(target.read_bytes(), before)


class RunEnrollmentTests(unittest.TestCase):
    def _patch_runtime(self, target, frame_value=100, feature=None):
        fake_cv2 = types.SimpleNamespace(
            COLOR_GRAY2BGR=8,
            cvtColor=lambda g, code: np.repeat(g[:, :, None], 3, axis=2),
            destroyAllWindows=lambda: None,
        )

        class FakeDetector:
            def setInputSize(self, size):
                pass

            def detect(self, bgr):
                return 1, np.array(
                    [[10, 10, 50, 50, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]],
                    dtype=np.float32,
                )

        class FakeRecognizer:
            def alignCrop(self, bgr, face):
                return bgr

            def feature(self, aligned):
                return (_valid_embedding() if feature is None else feature).copy()

        class FakeCamera:
            def __init__(self, index, lease_path=None):
                pass

            def __enter__(self):
                return self

            def read(self):
                return np.full((64, 64), frame_value, dtype=np.uint8)

            def __exit__(self, *args):
                pass

        return [
            patch.dict(sys.modules, {"cv2": fake_cv2}),
            patch.object(enr, "ENROLLMENT", target),
            patch.object(enr, "migrate_legacy_data", return_value={}),
            patch.object(enr, "_load_models", return_value=(FakeDetector(), FakeRecognizer())),
            patch.object(enr, "choose_camera", return_value=2),
            patch.object(enr, "CameraManager", FakeCamera),
            patch.object(enr.time, "sleep", return_value=None),
        ]

    def test_successful_enrollment_is_0600_128_dim_and_lock_released(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "face-ir.npz"
            patchers = self._patch_runtime(target)
            for patcher in patchers:
                patcher.start()
            try:
                self.assertTrue(enr.run_enrollment(samples=3, force=False, headless=True))
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
                with np.load(target, allow_pickle=False) as data:
                    emb = data["embedding"]
                self.assertEqual(emb.shape, (128,))
                self.assertAlmostEqual(float(np.linalg.norm(emb)), 1.0, places=6)
                self.assertFalse(list(Path(tmp).glob("*.tmp")))
                with enr.enrollment_lock():
                    pass
            finally:
                for patcher in patchers:
                    patcher.stop()

    def test_failed_capture_preserves_existing_enrollment(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "face-ir.npz"
            target.write_bytes(b"keep-existing")
            before = target.read_bytes()
            patchers = self._patch_runtime(target, frame_value=5)
            for patcher in patchers:
                patcher.start()
            try:
                self.assertFalse(enr.run_enrollment(samples=3, force=True, headless=True))
            finally:
                for patcher in patchers:
                    patcher.stop()
            self.assertEqual(target.read_bytes(), before)
            self.assertFalse(list(Path(tmp).glob("*.tmp")))


class EnrollmentLoadTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _load(self, path):
        with patch.object(eng, "ENROLLMENT", path), \
             patch.object(eng, "migrate_legacy_data", return_value={}):
            return eng._load_enrollment()

    def test_load_valid_normalized_embedding(self):
        path = self.root / "face-ir.npz"
        np.savez(path, embedding=_valid_embedding().flatten())
        loaded = self._load(path)
        self.assertEqual(loaded.shape, (128,))
        self.assertAlmostEqual(float(np.linalg.norm(loaded)), 1.0, places=6)

    def test_load_rejects_wrong_length(self):
        path = self.root / "wrong.npz"
        np.savez(path, embedding=np.zeros(127, dtype=np.float32))
        with self.assertRaises(RuntimeError):
            self._load(path)

    def test_load_rejects_non_finite(self):
        path = self.root / "nan.npz"
        bad = _valid_embedding().flatten()
        bad[3] = np.nan
        np.savez(path, embedding=bad)
        with self.assertRaises(RuntimeError):
            self._load(path)

    def test_load_rejects_corrupt_file(self):
        path = self.root / "corrupt.npz"
        path.write_bytes(b"not an npz")
        with self.assertRaises(RuntimeError):
            self._load(path)

    def test_load_does_unpickle_object_arrays(self):
        path = self.root / "object.npz"
        np.savez(path, embedding=np.array([object()], dtype=object))
        with self.assertRaises(RuntimeError):
            self._load(path)


if __name__ == "__main__":
    unittest.main()