"""Installer / uninstaller / updater safety tests (sandboxed HOME)."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ["install.sh", "uninstall.sh", "update.sh"]


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.missing = [name for name in SCRIPTS if not (ROOT / name).exists()]
        if self.missing:
            self.skipTest(f"missing scripts: {', '.join(self.missing)}")

    def test_shell_syntax(self):
        for name in SCRIPTS:
            result = subprocess.run(["sh", "-n", str(ROOT / name)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, f"{name}: {result.stderr}")

    def test_help(self):
        for name in SCRIPTS:
            result = subprocess.run([str(ROOT / name), "--help"], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, f"{name}: {result.stderr}")
            self.assertIn("usage", (result.stdout + result.stderr).lower())

    def test_install_dry_run_does_not_change_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            env = os.environ.copy()
            env.update({
                "HOME": str(home),
                "FACELOCK_DATA_DIR": str(home / ".local/share/facelock"),
                "FACELOCK_BIN_DIR": str(home / ".local/bin"),
            })
            result = subprocess.run(
                [str(ROOT / "install.sh"), "--dry-run", "--yes"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((home / ".local/share/facelock").exists())
            self.assertFalse((home / ".local/bin").exists())

    def test_uninstall_dry_run_does_not_delete_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            data = home / ".local/share/facelock"
            data.mkdir(parents=True)
            enrollment = data / "face-ir.npz"
            enrollment.write_bytes(b"preserve-me")
            env = os.environ.copy()
            env.update({
                "HOME": str(home),
                "FACELOCK_DATA_DIR": str(data),
                "FACELOCK_BIN_DIR": str(home / ".local/bin"),
            })
            result = subprocess.run(
                [str(ROOT / "uninstall.sh"), "--dry-run", "--yes"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(enrollment.read_bytes(), b"preserve-me")


if __name__ == "__main__":
    unittest.main()
