"""Regression tests for status-file atomic writes and permissions."""

import contextlib
import io
import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from facelock import status as status_mod
from facelock.state import VerificationState, on_strong_match


class StatusWriteSecurityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.status = self.root / "status-ir.json"
        self.legacy = self.root / "legacy" / "status-ir.json"
        self.legacy.parent.mkdir()
        self.addCleanup(self._tmp.cleanup)

    def _state(self):
        state = VerificationState()
        on_strong_match(1000.0, state, 0.9)
        return state

    def _write(self):
        with patch.object(status_mod, "STATUS", self.status), \
             patch.object(status_mod, "LEGACY_STATUS", self.legacy):
            return status_mod.write_status("IDENTITY_MATCH", 1000.0, self._state(), score=0.9)

    def test_status_files_are_0600_atomic_and_clean(self):
        payload = self._write()
        self.assertTrue(self.status.is_file())
        self.assertEqual(stat.S_IMODE(self.status.stat().st_mode), 0o600)
        self.assertTrue(self.legacy.is_file())
        self.assertEqual(stat.S_IMODE(self.legacy.stat().st_mode), 0o600)
        self.assertTrue(payload["display_only"])
        self.assertFalse(list(self.root.rglob("*.tmp")))

    def test_status_write_failure_preserves_existing_and_cleans_temp(self):
        self.status.write_text('{"old": true}', encoding="utf-8")
        before = self.status.read_bytes()
        with patch.object(status_mod, "STATUS", self.status), \
             patch.object(status_mod, "LEGACY_STATUS", self.legacy), \
             patch("json.dump", side_effect=ValueError("boom")):
            with self.assertRaises(ValueError):
                status_mod.write_status("IDENTITY_MATCH", 1000.0, self._state(), score=0.9)
        self.assertEqual(self.status.read_bytes(), before)
        self.assertFalse(list(self.root.rglob("*.tmp")))

    def test_status_destination_symlink_is_replaced_not_followed(self):
        victim = self.root / "victim.json"
        victim.write_text('{"secret": true}', encoding="utf-8")
        self.status.symlink_to(victim)
        self._write()
        self.assertEqual(victim.read_text(encoding="utf-8"), '{"secret": true}')
        self.assertFalse(self.status.is_symlink())
        self.assertEqual(stat.S_IMODE(self.status.stat().st_mode), 0o600)

    def test_legacy_write_failure_does_not_break_canonical_status(self):
        self.legacy.mkdir()
        with contextlib.redirect_stderr(io.StringIO()):
            payload = self._write()
        self.assertTrue(self.status.is_file())
        self.assertEqual(stat.S_IMODE(self.status.stat().st_mode), 0o600)
        self.assertTrue(payload["display_only"])


if __name__ == "__main__":
    unittest.main()