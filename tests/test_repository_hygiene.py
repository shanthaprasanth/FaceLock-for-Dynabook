"""Release hygiene regressions: no stale machine paths or dormant allow paths."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[1]


class RepositoryHygieneTests(unittest.TestCase):
    def _read(self, relpath):
        return (ROOT / relpath).read_text(encoding="utf-8", errors="replace")

    def test_desktop_and_service_templates_are_machine_independent(self):
        for relpath in ("applications/facelock.desktop", "services/facelock-ir.service"):
            text = self._read(relpath)
            self.assertNotIn("/home/shan", text, relpath)
            self.assertNotIn("/home/shan/aegis-face", text, relpath)
        desktop = self._read("applications/facelock.desktop")
        self.assertIn("Exec=facelock status --watch", desktop)

    def test_launchers_use_home_relative_python_paths(self):
        for relpath in ("bin/facelock", "bin/facelock-lock"):
            text = self._read(relpath)
            self.assertNotIn("/home/shan", text, relpath)
            self.assertIn("$HOME", text)

    def test_scripts_never_enable_privileged_auth_or_pam(self):
        for relpath in ("install.sh", "update.sh", "uninstall.sh"):
            text = self._read(relpath)
            self.assertNotIn("/etc/pam.d", text, relpath)
            self.assertNotIn("pam_facelock.so", text, relpath)
            self.assertNotIn("systemctl --user enable", text, relpath)
        installer = self._read("install.sh")
        self.assertIn("NOT installed or enabled automatically", installer)

    def test_auth_config_example_is_disabled_and_requires_pad(self):
        text = self._read("auth/auth.conf.example")
        self.assertIn("enabled = false", text)
        self.assertIn("require_pad = true", text)

    def test_auth_source_has_no_success_result_symbol(self):
        for relpath in (
            "auth/facelock_protocol.h",
            "auth/facelock_protocol.c",
            "auth/pam_facelock.c",
            "auth/facelock-authd.c",
        ):
            self.assertNotIn("FL_RESULT_ALLOW", self._read(relpath), relpath)

    def test_python_policy_stays_disabled(self):
        from facelock import security

        self.assertFalse(security.FACE_AUTH_ENABLED)
        self.assertEqual(security.face_auth_decision(), "DENY")


if __name__ == "__main__":
    unittest.main()
