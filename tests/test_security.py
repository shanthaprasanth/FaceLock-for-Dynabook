"""Security-boundary tests: status is never authentication evidence."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from facelock import security
from facelock.security import (
    face_auth_decision,
    fallback_available,
    status_is_authentication_evidence,
)


class FailClosedTests(unittest.TestCase):
    def test_status_file_is_not_evidence(self):
        forged = {"status": "IDENTITY_MATCH", "score": 0.99, "time": 1e12}
        self.assertFalse(status_is_authentication_evidence(forged))

    def test_face_auth_always_denies(self):
        forged = {"status": "IDENTITY_MATCH", "score": 0.99}
        self.assertEqual(face_auth_decision(status_data=forged), "DENY")
        self.assertEqual(face_auth_decision(status_data=forged, attestation=object()), "DENY")

    def test_face_auth_stays_denied_with_forged_enable_and_pass(self):
        class FakePadResult:
            allow_auth = True
            decision = "PASS"
            reason = "PAD_PASS"

        with patch.object(security, "FACE_AUTH_ENABLED", True):
            self.assertEqual(
                face_auth_decision(
                    status_data={"status": "IDENTITY_MATCH"},
                    attestation=object(),
                    pad_result=FakePadResult(),
                ),
                "DENY",
            )

    def test_fallback_available(self):
        self.assertTrue(fallback_available())
        self.assertTrue(fallback_available(fingerprint=False, password=True))

    def test_no_facelock_pam_module_enabled(self):
        pam_files = [Path("/etc/pam.d/hyprlock"), Path("/etc/pam.d/greetd")]
        for path in pam_files:
            if not path.exists():
                continue
            text = path.read_text(errors="replace").lower()
            self.assertNotIn("facelock", text)
            self.assertNotIn("pam_python", text)
