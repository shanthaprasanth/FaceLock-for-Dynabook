"""Recognition state-transition and identity-rejection tests."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

from facelock.state import (
    IDENTITY_HOLD_SECONDS,
    MIN_MATCHES_IN_WINDOW,
    THRESHOLD,
    VERIFY_WINDOW_SECONDS,
    State,
    VerificationState,
    display_status,
    grace_active,
    on_dark_frame,
    on_no_face,
    on_strong_match,
    on_weak_match,
)


def confirm(st, start=1000.0):
    state = None
    for i in range(MIN_MATCHES_IN_WINDOW):
        state, _ = on_strong_match(start + 0.1 * i, st, 0.90)
    return state


def cosine(a, b):
    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    return float(np.dot(a / np.linalg.norm(a), b / np.linalg.norm(b)))


class StateTransitionTests(unittest.TestCase):
    def test_threshold_is_070(self):
        self.assertEqual(THRESHOLD, 0.70)

    def test_verifying_to_identity_match(self):
        st = VerificationState()
        self.assertEqual(on_strong_match(100.0, st, 0.85)[0], State.VERIFYING)
        self.assertEqual(confirm(st, 100.0), State.IDENTITY_MATCH)

    def test_grace_expires_from_last_strong_match(self):
        st = VerificationState()
        confirm(st, 200.0)
        anchor = st.last_strong_match_time
        self.assertEqual(on_weak_match(anchor + IDENTITY_HOLD_SECONDS - 0.01, st, 0.68)[0],
                         State.IDENTITY_MATCH)
        self.assertNotEqual(on_weak_match(anchor + IDENTITY_HOLD_SECONDS + 0.01, st, 0.68)[0],
                            State.IDENTITY_MATCH)

    def test_weak_scores_and_dark_frames_do_not_refresh_anchor(self):
        st = VerificationState()
        confirm(st, 300.0)
        anchor = st.last_strong_match_time
        for i in range(1, 20):
            now = anchor + 0.1 * i
            on_weak_match(now, st, 0.57 + 0.006 * i)
            on_dark_frame(now + 0.01, st)
            self.assertEqual(st.last_strong_match_time, anchor)
        self.assertNotEqual(on_weak_match(anchor + IDENTITY_HOLD_SECONDS + 0.1, st, 0.69)[0],
                            State.IDENTITY_MATCH)

    def test_dark_frame_during_accumulation_is_not_identity(self):
        st = VerificationState()
        on_strong_match(400.0, st, 0.9)
        self.assertEqual(on_dark_frame(400.1, st)[0], State.VERIFYING)
        self.assertFalse(grace_active(400.1, st))

    def test_no_face_after_grace(self):
        st = VerificationState()
        confirm(st, 500.0)
        anchor = st.last_strong_match_time
        self.assertEqual(on_no_face(anchor + IDENTITY_HOLD_SECONDS + 0.1, st)[0], State.NO_FACE)
        self.assertIsNone(st.last_strong_match_time)

    def test_weak_scores_eventually_unknown(self):
        st = VerificationState()
        confirm(st, 600.0)
        anchor = st.last_strong_match_time
        for i in range(1, 50):
            now = anchor + 0.1 * i
            state, _ = on_weak_match(now, st, 0.65)
            if now >= anchor + VERIFY_WINDOW_SECONDS + 0.1:
                self.assertEqual(state, State.UNKNOWN)
                break

    def test_display_labels(self):
        expected = {
            State.IDENTITY_MATCH: "IDENTITY MATCHED",
            State.UNKNOWN: "UNKNOWN PERSON",
            State.VERIFYING: "VERIFYING IDENTITY",
            State.NO_FACE: "LOOKING FOR FACE",
        }
        for raw, label in expected.items():
            info = display_status({"status": raw, "score": 0.83, "time": 1e12}, wall_time=1e12)
            self.assertEqual(info["label"], label)

    def test_stale_status_is_offline(self):
        info = display_status({"status": "IDENTITY_MATCH", "score": 0.9, "time": 0}, wall_time=100)
        self.assertEqual(info["label"], "FACELOCK OFFLINE")


class OtherPersonRejectionTests(unittest.TestCase):
    def test_other_person_never_confirmed(self):
        rng = np.random.default_rng(7)
        enrolled = rng.normal(size=128).astype(np.float32)
        enrolled /= np.linalg.norm(enrolled)
        other = rng.normal(size=128).astype(np.float32)
        other /= np.linalg.norm(other)

        st = VerificationState()
        for i in range(60):
            score = cosine(enrolled, other)
            self.assertLess(score, THRESHOLD)
            state, _ = on_weak_match(1000.0 + 0.1 * i, st, score)
            self.assertNotEqual(state, State.IDENTITY_MATCH)
        self.assertIsNone(st.last_strong_match_time)

    def test_enrolled_person_confirms(self):
        rng = np.random.default_rng(11)
        enrolled = rng.normal(size=128).astype(np.float32)
        enrolled /= np.linalg.norm(enrolled)
        sample = enrolled + rng.normal(scale=0.01, size=128).astype(np.float32)
        score = cosine(enrolled, sample)
        self.assertGreaterEqual(score, THRESHOLD)
        st = VerificationState()
        self.assertEqual(confirm(st, 2000.0), State.IDENTITY_MATCH)


if __name__ == "__main__":
    unittest.main()
