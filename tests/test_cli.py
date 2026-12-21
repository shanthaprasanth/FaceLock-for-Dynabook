"""Tests for the visual-only operator and developer CLI commands."""

import contextlib
import io
import json
import os
import stat
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from facelock import cli
from facelock import paths


def _stdout(call, *args, **kwargs):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        code = call(*args, **kwargs)
    return code, buf.getvalue()


class FakeCameraManager:
    def __init__(self, index, lease_path=None):
        self.index = index
        self.frames = [np.full((8, 8, 3), 40 + i, dtype=np.uint8) for i in range(3)]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self):
        if not self.frames:
            raise RuntimeError("no more frames")
        return self.frames.pop(0)


class CliCommandTests(unittest.TestCase):
    def test_parser_exposes_documented_commands(self):
        parser = cli.build_parser()
        subparsers = next(a for a in parser._actions if getattr(a, "choices", None) and "engine" in a.choices)
        commands = set(subparsers.choices)
        for command in (
            "engine", "enroll", "status", "camera-check", "camera-info",
            "camera-test", "verify", "service-status", "config-check",
            "pad-check", "pad-evaluate", "diag", "lock",
        ):
            self.assertIn(command, commands, command)

    def test_device_to_index_is_strict(self):
        from facelock.camera import device_to_index

        self.assertEqual(device_to_index("/dev/video2"), 2)
        for bad in ("video2", "/dev/video2/../video1", "/dev/video99", "/tmp/video2"):
            with self.assertRaises(ValueError):
                device_to_index(bad)

    def test_camera_info_json_reports_metadata_without_opening_camera(self):
        info = {
            "card": "Web Camera - HD: Face Authentic",
            "pixel_format": "GREY",
            "bus_info": "usb-0000:00:14.0-6.2",
            "is_video_capture": True,
        }
        ident = {"vendor_id": "04f2", "product_id": "b6f0", "serial": "0001", "interface": "02"}
        with patch("facelock.camera._v4l2_info", return_value=info), \
             patch("facelock.camera._usb_identity", return_value=ident), \
             patch("os.path.exists", return_value=True):
            code, out = _stdout(cli.main, ["camera-info", "--json", "--device", "/dev/video2"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["index"], 2)
        self.assertEqual(data["pixel_format"], "GREY")
        self.assertTrue(data["ir_likely"])
        self.assertIn("not hardware attestation", data["security_note"])

    def test_camera_test_bounded_read_reports_fail_closed(self):
        with patch("facelock.camera._v4l2_info", return_value={"pixel_format": "GREY"}), \
             patch("facelock.camera.CameraManager", FakeCameraManager), \
             patch("os.path.exists", return_value=True):
            code, out = _stdout(
                cli.main,
                ["camera-test", "--json", "--device", "/dev/video2", "--frames", "3", "--seconds", "1"],
            )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["frames_read"], 3)
        self.assertGreaterEqual(data["read_wait_ms_total"], 0)
        self.assertIsNotNone(data["observed_fps"])

    def test_camera_test_reports_missing_device(self):
        with patch("os.path.exists", return_value=False):
            code, out = _stdout(cli.main, ["camera-test", "--json", "--device", "/dev/video7"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["reason"], "DEVICE_MISSING")

    def test_service_status_is_read_only(self):
        stdout = (
            "LoadState=loaded\nActiveState=inactive\nSubState=dead\n"
            "UnitFileState=disabled\nDescription=FaceLock IR Recognition Engine\n"
        )
        with patch("facelock.cli.subprocess.run", return_value=types.SimpleNamespace(
            returncode=0, stdout=stdout, stderr="",
        )) as mocked:
            code, out = _stdout(cli.main, ["service-status", "--json"])
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["active"])
        self.assertEqual(json.loads(out)["UnitFileState"], "disabled")
        self.assertEqual(mocked.call_args.args[0][:3], ["systemctl", "--user", "show"])

    def test_config_check_reports_missing_enrollment_without_writing(self):
        with __import__("tempfile").TemporaryDirectory() as tmp:
            root = Path(tmp)
            models = root / "models"
            models.mkdir()
            detector = models / "detector.onnx"
            recognizer = models / "recognizer.onnx"
            detector.write_bytes(b"d")
            recognizer.write_bytes(b"r")
            enrollment = root / "face-ir.npz"
            with patch.multiple(
                paths,
                CONFIG_FILE=root / "missing-config.toml",
                DETECTOR_MODEL=detector,
                RECOGNIZER_MODEL=recognizer,
                ENROLLMENT=enrollment,
                STATUS=root / "status-ir.json",
            ):
                code, out = _stdout(cli.main, ["config-check", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertFalse(data["enrollment_exists"])
        self.assertTrue(any("enrollment missing" in w for w in data["warnings"]))
        self.assertFalse(enrollment.exists())

    def test_verify_is_visual_only_and_returns_last_runtime_status(self):
        payload = {
            "status": "IDENTITY_MATCH",
            "score": 0.91,
            "ema_score": 0.88,
            "time": time.time(),
            "display_only": True,
        }
        with patch("facelock.engine.run_engine", return_value=payload) as mocked:
            code, out = _stdout(cli.main, ["verify", "--json", "--frames", "4"])
        self.assertEqual(code, 0)
        mocked.assert_called_once_with(camera_index=None, compat=False, max_frames=4)
        data = json.loads(out)
        self.assertTrue(data["visual_only"])
        self.assertEqual(data["last_visual_status"]["status"], "IDENTITY_MATCH")
        self.assertIn("remains locked", data["security_note"])

    def test_diagnostics_alias_runs_same_diagnostics(self):
        with patch("facelock.cli._run_diag", return_value=0) as mocked:
            code, _ = _stdout(cli.main, ["diagnostics"])
        self.assertEqual(code, 0)
        mocked.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
