"""State-transition tests for the IR engine (stdlib unittest, no camera/models)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import aegis_ir_engine as eng
from aegis_ir_engine import (
    IDENTITY_HOLD_SECONDS,
    MIN_MATCHES_IN_WINDOW,
    THRESHOLD,
    VERIFY_WINDOW_SECONDS,
    State,
    VerificationState,
    grace_active,
    on_dark_frame,
    on_no_face,
    on_strong_match,
    on_weak_match,
)


def confirm_identity(st, start=1000.0, count=None):
    """Produce `count` consecutive strong matches and return the last state."""
    count = MIN_MATCHES_IN_WINDOW if count is None else count
    state = None
    for i in range(count):
        state, _ = on_strong_match(start + 0.1 * i, st, 0.90)
    return state


class IdentityGraceTests(unittest.TestCase):
    def test_threshold_unchanged_and_weak_scores_are_not_matches(self):
        self.assertEqual(THRESHOLD, 0.70)
        st = VerificationState()
        for i in range(12):
            on_weak_match(600.0 + 0.1 * i, st, 0.69)
        self.assertEqual(st.match_times, [])
        self.assertIsNone(st.last_strong_match_time)

    def test_confirmation_requires_minimum_strong_matches(self):
        st = VerificationState()
        state = confirm_identity(st, start=1000.0, count=MIN_MATCHES_IN_WINDOW - 1)
        self.assertEqual(state, State.VERIFYING)
        state, _ = on_strong_match(1000.4, st, 0.90)
        self.assertEqual(state, State.IDENTITY_MATCH)

    def test_grace_measured_from_last_strong_match(self):
        st = VerificationState()
        self.assertEqual(confirm_identity(st, start=2000.0), State.IDENTITY_MATCH)
        anchor = st.last_strong_match_time
        self.assertIsNotNone(anchor)

        state, _ = on_weak_match(anchor + IDENTITY_HOLD_SECONDS - 0.01, st, 0.68)
        self.assertEqual(state, State.IDENTITY_MATCH)
        self.assertEqual(st.last_strong_match_time, anchor)

        state, _ = on_weak_match(anchor + IDENTITY_HOLD_SECONDS + 0.01, st, 0.68)
        self.assertIn(state, (State.VERIFYING, State.UNKNOWN))
        self.assertNotEqual(state, State.IDENTITY_MATCH)

    def test_weak_scores_do_not_refresh_anchor(self):
        st = VerificationState()
        confirm_identity(st, start=3000.0)
        anchor = st.last_strong_match_time

        for i in range(1, 20):
            now = anchor + 0.1 * i
            score = 0.57 + 0.006 * i  # 0.576 .. 0.684, all below THRESHOLD
            on_weak_match(now, st, score)
            self.assertEqual(st.last_strong_match_time, anchor)

        state, _ = on_weak_match(anchor + IDENTITY_HOLD_SECONDS + 0.1, st, 0.69)
        self.assertNotEqual(state, State.IDENTITY_MATCH)

    def test_dark_frame_during_initial_accumulation_is_not_identity_match(self):
        st = VerificationState()
        on_strong_match(1500.0, st, 0.90)
        self.assertFalse(st.identity_confirmed)
        state, _ = on_dark_frame(1500.1, st)
        self.assertEqual(state, State.VERIFYING)
        self.assertFalse(grace_active(1500.1, st))

    def test_dark_frames_do_not_extend_grace(self):
        st = VerificationState()
        confirm_identity(st, start=4000.0)
        anchor = st.last_strong_match_time

        for dt in (0.2, 0.5, 1.0, 1.4):
            state, _ = on_dark_frame(anchor + dt, st)
            self.assertEqual(state, State.IDENTITY_MATCH)
            self.assertEqual(st.last_strong_match_time, anchor)

        state, _ = on_dark_frame(anchor + IDENTITY_HOLD_SECONDS + 0.1, st)
        self.assertNotEqual(state, State.IDENTITY_MATCH)
        self.assertNotEqual(state, State.VERIFYING)  # no recent bright face either

    def test_no_face_after_grace_is_no_face(self):
        st = VerificationState()
        confirm_identity(st, start=5000.0)
        anchor = st.last_strong_match_time
        state, _ = on_no_face(anchor + IDENTITY_HOLD_SECONDS + 0.1, st)
        self.assertEqual(state, State.NO_FACE)
        self.assertIsNone(st.last_strong_match_time)

    def test_weak_scores_after_grace_eventually_unknown(self):
        st = VerificationState()
        confirm_identity(st, start=6000.0)
        anchor = st.last_strong_match_time
        unknown_seen = False
        for i in range(1, 50):
            now = anchor + 0.1 * i
            state, _ = on_weak_match(now, st, 0.65)
            if now >= anchor + VERIFY_WINDOW_SECONDS + 0.1:
                self.assertEqual(state, State.UNKNOWN)
                unknown_seen = True
                break
        self.assertTrue(unknown_seen)

    def test_new_strong_match_refreshes_anchor(self):
        st = VerificationState()
        confirm_identity(st, start=7000.0)
        old_anchor = st.last_strong_match_time

        state, _ = on_weak_match(old_anchor + 2.0, st, 0.69)
        self.assertNotEqual(state, State.IDENTITY_MATCH)

        new_time = old_anchor + 2.1
        state, _ = on_strong_match(new_time, st, 0.88)
        self.assertEqual(state, State.IDENTITY_MATCH)
        self.assertEqual(st.last_strong_match_time, new_time)
        self.assertTrue(grace_active(new_time + 0.5, st))

    def test_grace_requires_a_previous_confirmed_identity(self):
        st = VerificationState()
        st.last_strong_match_time = 1_000_000.0
        st.match_times = [1_000_000.0] * MIN_MATCHES_IN_WINDOW
        st.last_good_face_time = 1_000_000.0
        self.assertFalse(grace_active(1_000_000.2, st))

        st.identity_confirmed = True
        self.assertTrue(grace_active(1_000_000.2, st))

    def test_grace_uses_supplied_monotonic_now(self):
        st = VerificationState()
        anchor = 1_000_000.0
        st.last_strong_match_time = anchor
        st.match_times = [anchor] * MIN_MATCHES_IN_WINDOW
        st.last_good_face_time = anchor
        st.identity_confirmed = True

        self.assertTrue(grace_active(anchor + 0.5, st))
        self.assertFalse(grace_active(anchor + IDENTITY_HOLD_SECONDS + 0.01, st))

    def test_status_json_exposes_grace_state(self):
        st = VerificationState()
        confirm_identity(st, start=8000.0)
        anchor = st.last_strong_match_time

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(eng, "STATUS", str(Path(tmp) / "status-ir.json")):
                eng.write_status(State.IDENTITY_MATCH, anchor + 0.2, st, 0.68, 1, 35.0, "test")
                data = json.loads(Path(eng.STATUS).read_text())
                self.assertTrue(data["identity_grace_active"])
                self.assertGreater(data["identity_grace_remaining"], 0.0)
                self.assertEqual(data["threshold"], 0.70)

                eng.write_status(State.VERIFYING, anchor + 2.0, st, 0.68, 1, 35.0, "test")
                data = json.loads(Path(eng.STATUS).read_text())
                self.assertFalse(data["identity_grace_active"])
                self.assertEqual(data["identity_grace_remaining"], 0.0)


if __name__ == "__main__":
    unittest.main()
