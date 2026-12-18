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

    def test_lock_preserves_camera_lock_inode_and_cleans_up_on_sigterm(self):
        import signal
        import time

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            stubdir = tmp / "stubs"
            stubdir.mkdir()
            data_dir = tmp / "data"
            data_dir.mkdir()
            lock_inode = data_dir / "camera.lock"
            lock_inode.write_text("")

            pid_record = tmp / "engine.pid"
            fake_systemctl = stubdir / "systemctl"
            fake_systemctl.write_text("#!/bin/sh\nexit 1\n")
            fake_systemctl.chmod(0o755)

            fake_python = stubdir / "fake-python"
            fake_python.write_text(
                "#!/bin/sh\n"
                f"printf '%s\\n' \"$$\" > {shlex_quote(str(pid_record))}\n"
                "trap 'exit 0' TERM\n"
                "while :; do sleep 0.05; done\n"
            )
            fake_python.chmod(0o755)

            slow_lock = stubdir / "slow-lock"
            slow_lock.write_text("#!/bin/sh\ntrap 'exit 0' TERM\nwhile :; do sleep 0.1; done\n")
            slow_lock.chmod(0o755)

            env = os.environ.copy()
            env["PATH"] = f"{stubdir}{os.pathsep}{env['PATH']}"
            env["FACELOCK_PYTHON"] = str(fake_python)
            env["FACELOCK_DATA_DIR"] = str(data_dir)
            env["XDG_RUNTIME_DIR"] = str(tmp)

            proc = subprocess.Popen(
                [str(LOCK_SCRIPT), str(slow_lock)],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            try:
                for _ in range(40):
                    if pid_record.exists():
                        break
                    time.sleep(0.05)
                self.assertTrue(pid_record.exists())
                engine_pid = int(pid_record.read_text().strip())
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=10)

                # Engine process must be dead and camera.lock file must NOT be unlinked.
                for _ in range(20):
                    try:
                        os.kill(engine_pid, 0)
                        time.sleep(0.05)
                    except OSError:
                        break
                with self.assertRaises(OSError):
                    os.kill(engine_pid, 0)
                self.assertTrue(lock_inode.exists())
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_shell_syntax(self):
        result = subprocess.run(["sh", "-n", str(LOCK_SCRIPT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


def shlex_quote(value):
    return "'" + value.replace("'", "'\\''") + "'"


if __name__ == "__main__":
    unittest.main()
