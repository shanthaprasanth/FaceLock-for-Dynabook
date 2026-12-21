import time
import unittest

import numpy as np

from facelock.experimental_pad.challenge import plan_challenges, verify_challenge_response
from facelock.experimental_pad.evaluator import run_synthetic_evaluation
from facelock.experimental_pad.fusion import evaluate_experimental_pad
from facelock.experimental_pad.temporal import analyze_temporal
from facelock.experimental_pad.types import ChallengeKind, ExperimentalPadDecision, FrameObservation
from facelock.experimental_pad.validation import validate_observation, validate_sequence


def make_obs(i, *, now=None, mean=40, shift=0, box=True, landmarks=True, ts_step=100_000_000):
    now = time.monotonic_ns() if now is None else now
    frame = np.full((120, 160), mean + (i % 2) * 10, dtype=np.uint8)
    x = 55 + shift + (i % 2)
    y = 30 + (i % 3)
    frame[y:y+60, x:x+50] = 130 + ((np.arange(50)[None, :] * 3 + np.arange(60)[:, None] * 2 + i * 7) % 17)
    lm = None
    if landmarks:
        lm = np.array([[x+10,y+15],[x+40,y+15],[x+25 + (i%3)-1,y+30],[x+15,y+48],[x+35,y+48]], dtype=np.float32)
    return FrameObservation(
        timestamp_ns=now + i * ts_step,
        frame_index=i,
        gray=frame,
        face_box=(x, y, 50, 60) if box else None,
        landmarks=lm,
        identity_score=0.8,
        frame_mean=float(np.mean(frame)),
        frame_std=float(np.std(frame)),
        source="synthetic",
    )


class ExperimentalPadTests(unittest.TestCase):
    def test_validate_observation_rejects_bad_inputs(self):
        now = time.monotonic_ns()
        ok, _ = validate_observation(make_obs(0, now=now), now_ns=now)
        self.assertTrue(ok)
        bad = make_obs(0, now=now)
        self.assertEqual(validate_observation(FrameObservation(0, 0, bad.gray))[0], False)
        nan = FrameObservation(now, 0, np.full((120,160), np.nan, dtype=np.float32))
        self.assertEqual(validate_observation(nan, now_ns=now)[1], "NONFINITE_FRAME")
        stale = FrameObservation(now - 10_000_000_000, 0, np.full((120,160), 30, dtype=np.uint8))
        self.assertEqual(validate_observation(stale, now_ns=now)[1], "STALE_FRAME")

    def test_validate_sequence_rejects_non_monotonic_and_gaps(self):
        now = time.monotonic_ns()
        obs = [make_obs(0, now=now), make_obs(1, now=now)]
        obs[1] = FrameObservation(obs[0].timestamp_ns - 1, 1, obs[1].gray)
        self.assertEqual(validate_sequence(obs)[1], "NON_MONOTONIC_TIMESTAMPS")
        gap = [make_obs(0, now=now), make_obs(1, now=now, ts_step=2_000_000_000)]
        self.assertEqual(validate_sequence(gap)[1], "FRAME_GAP_TOO_LARGE")

    def test_challenge_plan_randomized_and_verifies_order(self):
        plan = plan_challenges(count=3)
        self.assertEqual(len(plan.challenges), 3)
        ok, reason = verify_challenge_response(list(plan.challenges), plan)
        self.assertTrue(ok)
        self.assertEqual(reason, "CHALLENGE_SEQUENCE_OK")
        bad, reason2 = verify_challenge_response([plan.challenges[0]], plan)
        self.assertFalse(bad)
        self.assertEqual(reason2, "CHALLENGE_SEQUENCE_INCOMPLETE")

    def test_challenge_expiration_replay_and_boolean_cannot_complete(self):
        plan = plan_challenges(count=2)
        expired = __import__("dataclasses").replace(plan, created_ns=plan.created_ns - 10_000_000_000)
        ok, reason = verify_challenge_response(list(plan.challenges), expired)
        self.assertFalse(ok)
        self.assertEqual(reason, "CHALLENGE_EXPIRED")

        seen = set()
        ok, reason = verify_challenge_response(list(plan.challenges), plan, seen_nonces=seen)
        self.assertTrue(ok)
        ok, reason = verify_challenge_response(list(plan.challenges), plan, seen_nonces=seen)
        self.assertFalse(ok)
        self.assertEqual(reason, "CHALLENGE_REPLAY")

        # A Boolean is never accepted as an observation sequence.
        ok, reason = verify_challenge_response(True, plan)
        self.assertFalse(ok)

    def test_temporal_detects_frozen_frames(self):
        now = time.monotonic_ns()
        frame = np.full((120,160), 40, dtype=np.uint8)
        frame[30:90,55:105] = 130
        lm = np.array([[65,45],[95,45],[80,60],[70,78],[90,78]], dtype=np.float32)
        obs = [FrameObservation(now+i*100_000_000, i, frame.copy(), (55,30,50,60), lm.copy(), source="synthetic") for i in range(6)]
        sig = analyze_temporal(obs, now_ns=now+700_000_000)
        self.assertTrue(sig.available)
        self.assertFalse(sig.passed)
        self.assertEqual(sig.reason, "FROZEN_OR_REPEATED_FRAMES")

    def test_fusion_live_like_passes_experimentally(self):
        now = time.monotonic_ns()
        obs = [make_obs(i, now=now) for i in range(8)]
        res = evaluate_experimental_pad(obs, now_ns=now + 900_000_000)
        self.assertIn(res.decision, (ExperimentalPadDecision.PASS, ExperimentalPadDecision.INSUFFICIENT_DATA))
        self.assertFalse(res.authenticates)
        self.assertIsNotNone(res.confidence)

    def test_fusion_static_spoof_fails(self):
        now = time.monotonic_ns()
        frame = np.full((120,160), 40, dtype=np.uint8)
        frame[30:90,55:105] = 130
        lm = np.array([[65,45],[95,45],[80,60],[70,78],[90,78]], dtype=np.float32)
        obs = [FrameObservation(now+i*100_000_000, i, frame.copy(), (55,30,50,60), lm.copy(), source="synthetic") for i in range(8)]
        res = evaluate_experimental_pad(obs, now_ns=now + 900_000_000)
        self.assertEqual(res.decision, ExperimentalPadDecision.FAIL)
        self.assertFalse(res.authenticates)

    def test_fusion_rejects_invalid_sequence(self):
        res = evaluate_experimental_pad([], now_ns=time.monotonic_ns())
        self.assertEqual(res.decision, ExperimentalPadDecision.INSUFFICIENT_DATA)
        self.assertFalse(res.authenticates)

    def test_synthetic_evaluator_runs(self):
        report = run_synthetic_evaluation()
        self.assertEqual(report["dataset"], "synthetic_controlled")
        self.assertEqual(report["physical_far_frr"], "NOT_MEASURED")
        self.assertEqual(report["counts"]["total"], 3)


if __name__ == "__main__":
    unittest.main()
