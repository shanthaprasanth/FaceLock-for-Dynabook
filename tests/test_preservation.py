"""Enrollment and configuration preservation tests."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from facelock import paths, status
from facelock.state import State, VerificationState


class PreservationTests(unittest.TestCase):
    def test_migration_copies_without_deleting_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy = root / "legacy"
            new = root / "new"
            legacy.mkdir()
            new.mkdir()
            (legacy / "face-ir.npz").write_bytes(b"enrollment-bytes")

            with patch.multiple(
                paths,
                DATA_DIR=new,
                CONFIG_DIR=root / "config",
                BIN_DIR=root / "bin",
                LEGACY_DATA_DIR=legacy,
                ENROLLMENT=new / "face-ir.npz",
                LEGACY_ENROLLMENT=legacy / "face-ir.npz",
                STATUS=new / "status-ir.json",
                LEGACY_STATUS=legacy / "status-ir.json",
                MIGRATION_MARKER=new / ".migrated",
            ):
                first = paths.migrate_legacy_data()
                second = paths.migrate_legacy_data()

            self.assertEqual(first["enrollment"], "copied")
            self.assertEqual(second["enrollment"], "already-present")
            self.assertTrue((legacy / "face-ir.npz").exists())
            self.assertEqual((new / "face-ir.npz").read_bytes(), b"enrollment-bytes")

    def test_status_write_does_not_remove_enrollment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            new = root / "new"
            legacy = root / "legacy"
            new.mkdir()
            legacy.mkdir()
            enrollment = new / "face-ir.npz"
            enrollment.write_bytes(b"keep-me")

            with patch.multiple(
                status,
                STATUS=new / "status-ir.json",
                LEGACY_STATUS=legacy / "status-ir.json",
            ):
                status.write_status(State.VERIFYING, 100.0, VerificationState(), 0.65, 1)

            self.assertTrue(enrollment.exists())
            self.assertEqual(enrollment.read_bytes(), b"keep-me")

    def test_camera_config_not_overwritten_by_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text("[camera]\nindex = 2\nprefer_ir = false\n")
            before = config.read_bytes()
            from facelock.camera import read_camera_config

            parsed = read_camera_config(config)
            self.assertEqual(parsed["index"], 2)
            self.assertFalse(parsed["prefer_ir"])
            self.assertEqual(config.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
