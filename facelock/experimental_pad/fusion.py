"""Fail-closed fusion for experimental 2D PAD signals.

This module NEVER authorizes authentication. It produces an experimental
spoof-suspicion assessment only.
"""

from __future__ import annotations

import time
from typing import Sequence

from .types import ExperimentalPadDecision, ExperimentalPadResult, FrameObservation, LivenessSignal
from .validation import validate_sequence
from .temporal import analyze_temporal
from .landmarks import analyze_landmarks
from .blink import analyze_blink
from .head_pose import analyze_head_pose
from .optical_flow import analyze_optical_flow
from .ir_analysis import analyze_ir
from .texture import analyze_texture


# Weights are intentionally conservative; no single weak 2D signal dominates.
WEIGHTS = {
    "temporal": 0.25,
    "landmarks": 0.15,
    "blink": 0.10,
    "head_pose": 0.10,
    "optical_flow": 0.15,
    "ir_analysis": 0.15,
    "texture": 0.10,
}


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def evaluate_experimental_pad(
    observations: Sequence[FrameObservation],
    *,
    now_ns: int | None = None,
    require_challenge: bool = False,
    challenge_passed: bool | None = None,
    challenge_verification: tuple[bool, str] | None = None,
) -> ExperimentalPadResult:
    now = time.monotonic_ns() if now_ns is None else now_ns
    obs = list(observations)
    ok, reason = validate_sequence(obs, now_ns=now)
    if not ok:
        return ExperimentalPadResult(
            decision=ExperimentalPadDecision.INSUFFICIENT_DATA,
            reason=reason,
            signals=(),
            confidence=0.0,
            details={"count": len(obs)},
        )

    signals = [
        analyze_temporal(obs, now_ns=now),
        analyze_landmarks(obs, now_ns=now),
        analyze_blink(obs, now_ns=now),
        analyze_head_pose(obs, now_ns=now),
        analyze_optical_flow(obs, now_ns=now),
        analyze_ir(obs, now_ns=now),
        analyze_texture(obs, now_ns=now),
    ]

    if require_challenge:
        # A caller-supplied Boolean is never sufficient to complete a challenge.
        ok = bool(challenge_verification and challenge_verification[0] is True)
        reason = challenge_verification[1] if challenge_verification else "CHALLENGE_NOT_PERFORMED"
        if ok:
            signals.append(LivenessSignal("challenge", True, 1.0, True, reason))
        else:
            signals.append(LivenessSignal("challenge", True, 0.0, False, reason))

    # Hard fails / unavailable
    hard_fail_reasons = [s.reason for s in signals if s.passed is False and s.name in (
        "temporal", "ir_analysis", "texture", "landmarks"
    )]
    # Very low optical flow over multiple frames is suspicious when available,
    # but pulsed IR / illumination changes can distort it; keep it weak evidence.

    if any(s.name == "challenge" and s.passed is False for s in signals):
        return ExperimentalPadResult(
            ExperimentalPadDecision.CHALLENGE_FAILED,
            "CHALLENGE_FAILED",
            tuple(signals),
            0.0,
            {"hard_fails": hard_fail_reasons},
        )
    if hard_fail_reasons:
        return ExperimentalPadResult(
            ExperimentalPadDecision.FAIL,
            hard_fail_reasons[0],
            tuple(signals),
            0.1,
            {"hard_fails": hard_fail_reasons},
        )

    available = [s for s in signals if s.available and s.score is not None]
    if not available:
        return ExperimentalPadResult(
            ExperimentalPadDecision.UNAVAILABLE,
            "NO_SIGNALS_AVAILABLE",
            tuple(signals),
            None,
            {"count": len(obs)},
        )

    total_w = 0.0
    weighted = 0.0
    for s in available:
        w = WEIGHTS.get(s.name, 0.05)
        total_w += w
        weighted += w * _clamp01(float(s.score))
    confidence = weighted / total_w if total_w > 0 else 0.0

    # Conservative decision: "PASS" means no strong spoof indicators in this limited 2D model.
    # It is still EXPERIMENTAL and never authenticates.
    names = {s.name for s in available}
    strong_available = [s for s in available if s.name in ("temporal", "optical_flow", "landmarks", "ir_analysis")]
    # OpenCV is optional in the default runtime; a conservative PASS can still be
    # reported when the two non-OpenCV strong signals agree.
    insufficient = len(strong_available) < 2 or "temporal" not in names or "landmarks" not in names
    # Threshold is intentionally conservative but must distinguish obvious static/replay
    # synthetic cases from small-motion live-like synthetic cases.
    threshold = 0.50
    if insufficient:
        decision = ExperimentalPadDecision.INSUFFICIENT_DATA
        reason_out = "INSUFFICIENT_STRONG_SIGNALS"
    elif confidence >= threshold and not hard_fail_reasons:
        decision = ExperimentalPadDecision.PASS
        reason_out = "EXPERIMENTAL_SIGNALS_CONSISTENT"
    else:
        decision = ExperimentalPadDecision.FAIL
        reason_out = "SPOOF_SUSPECTED"

    return ExperimentalPadResult(
        decision=decision,
        reason=reason_out,
        signals=tuple(signals),
        confidence=confidence,
        details={
            "count": len(obs),
            "available_signal_count": len(available),
            "confidence_threshold": threshold,
            "missing_signals": [s.name for s in signals if not s.available],
            "note": "2D IR only; not hardware PAD; not an auth decision",
        },
    )
