"""Lock/unlock camera lifecycle tests using stubbed engine and systemctl."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK_SCRIPT = ROOT / "bin" / "facelock-lock"


class LockLifecycleTests(unittest.TestCase):
    def test_lock_starts_camera_and_stops_on_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            stubdir = tmp / "stubs"
            stubdir.mkdir()
            markers = tmp / "markers"
            markers.mkdir()

            fake_systemctl = stubdir / "systemctl"
            fake_systemctl.write_text(
                "#!/bin/sh\n"
                f"printf '%s\\n' \"$*\" >> {shlex_quote(str(tmp / 'systemctl.log'))}\n"
                "case \"$*\" in *is-active*) exit 0;; esac\n"
                "exit 0\n"
            )
            fake_systemctl.chmod(0o755)

            fake_python = stubdir / "fake-python"
            fake_python.write_text(
                "#!/bin/sh\n"
                f"echo started > {shlex_quote(str(markers / 'engine-started'))}\n"
                "trap 'echo stopped > " + shlex_quote(str(markers / "engine-stopped")) + "; exit 0' TERM\n"
                "while :; do sleep 0.1; done\n"
            )
            fake_python.chmod(0o755)

            lock_cmd = stubdir / "fake-lock"
            lock_cmd.write_text(
                "#!/bin/sh\n"
                f"echo locked > {shlex_quote(str(markers / 'lock-started'))}\n"
                "exit 0\n"
            )
            lock_cmd.chmod(0o755)

            env = os.environ.copy()
            env["PATH"] = f"{stubdir}{os.pathsep}{env['PATH']}"
            env["FACELOCK_PYTHON"] = str(fake_python)

            result = subprocess.run(
                [str(LOCK_SCRIPT), str(lock_cmd)],
                env=env, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((markers / "engine-started").exists())
            self.assertTrue((markers / "engine-stopped").exists())
            self.assertTrue((markers / "lock-started").exists())

            calls = (tmp / "systemctl.log").read_text()
            self.assertIn("stop facelock-ir.service", calls)
            self.assertNotIn("start facelock-ir.service", calls)

    def test_shell_syntax(self):
        result = subprocess.run(["sh", "-n", str(LOCK_SCRIPT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


def shlex_quote(value):
    return "'" + value.replace("'", "'\\''") + "'"


if __name__ == "__main__":
    unittest.main()
