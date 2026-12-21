"""Experimental 2D-IR presentation-attack detection (PAD) research modules.

This package provides NON-AUTHENTICATING liveness/spoof-suspicion signals for
the Dynabook's existing 2D GREY IR camera. It is intentionally fail-closed for
authentication: no result from this package may authorize PAM, unlock, or any
privileged action. See facelock.security.
"""

from .types import (
    ChallengeKind,
    ExperimentalPadDecision,
    ExperimentalPadResult,
    FrameObservation,
    LivenessSignal,
)
from .fusion import evaluate_experimental_pad
from .diagnostics import collect_experimental_diagnostics

__all__ = [
    "ChallengeKind",
    "ExperimentalPadDecision",
    "ExperimentalPadResult",
    "FrameObservation",
    "LivenessSignal",
    "evaluate_experimental_pad",
    "collect_experimental_diagnostics",
]
