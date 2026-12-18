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

    def test_sandboxed_install_and_uninstall_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            home = tmp / "home"
            home.mkdir()
            (home / ".config/hypr").mkdir(parents=True)
            hypr_conf = home / ".config/hypr/hyprlock.conf"
            hypr_conf.write_text("# user config\ngeneral {\n}\n")

            os_rel = tmp / "os-release"
            os_rel.write_text('ID=cachyos\nID_LIKE=arch\nPRETTY_NAME="CachyOS"\n')

            stubdir = tmp / "stubs"
            stubdir.mkdir()
            for cmd in ("v4l2-ctl", "systemctl"):
                s = stubdir / cmd
                s.write_text("#!/bin/sh\nexit 0\n")
                s.chmod(0o755)
            sudo_stub = stubdir / "sudo"
            sudo_stub.write_text("#!/bin/sh\necho 'sudo forbidden in test' >&2\nexit 99\n")
            sudo_stub.chmod(0o755)
            fake_py = stubdir / "fake-py"
            fake_py.write_text(
                "#!/bin/sh\n"
                "case \"$*\" in\n"
                "  *camera-check-json*) echo '[{\"index\":2,\"ir_likely\":true,\"accessible\":true}]';;\n"
                "  *choose_camera*) echo '2';;\n"
                "  *) exit 0;;\n"
                "esac\n"
            )
            fake_py.chmod(0o755)

            data_dir = home / ".local/share/facelock"
            data_dir.mkdir(parents=True)
            enrollment = data_dir / "face-ir.npz"
            enrollment.write_bytes(b"real-enrollment")

            env = os.environ.copy()
            env.update({
                "HOME": str(home),
                "PATH": f"{stubdir}{os.pathsep}{env['PATH']}",
                "FACELOCK_DATA_DIR": str(data_dir),
                "FACELOCK_CONFIG_DIR": str(home / ".config/facelock"),
                "FACELOCK_BIN_DIR": str(home / ".local/bin"),
                "FACELOCK_PYTHON": str(fake_py),
                "FACELOCK_OS_RELEASE": str(os_rel),
                "XDG_CURRENT_DESKTOP": "Hyprland",
            })

            res_in = subprocess.run(
                [str(ROOT / "install.sh"), "--yes"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(res_in.returncode, 0, res_in.stdout + res_in.stderr)
            self.assertIn("cachyos", res_in.stdout.lower())
            self.assertTrue((home / ".local/bin/facelock").is_symlink())
            self.assertTrue((home / ".local/bin/facelock-lock").is_symlink())
            self.assertTrue((home / ".config/facelock/config.toml").exists())
            self.assertIn("# BEGIN FACELOCK VISUAL STATUS", hypr_conf.read_text())
            self.assertEqual(enrollment.read_bytes(), b"real-enrollment")

            res_out = subprocess.run(
                [str(ROOT / "uninstall.sh"), "--keep-data", "--yes"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(res_out.returncode, 0, res_out.stdout + res_out.stderr)
            self.assertFalse((home / ".local/bin/facelock").exists())
            self.assertFalse((home / ".local/bin/facelock-lock").exists())
            self.assertNotIn("# BEGIN FACELOCK VISUAL STATUS", hypr_conf.read_text())
            self.assertIn("general {", hypr_conf.read_text())
            self.assertEqual(enrollment.read_bytes(), b"real-enrollment")


if __name__ == "__main__":
    unittest.main()
