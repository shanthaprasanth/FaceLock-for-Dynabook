"""Types for experimental PAD. No authentication authority."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np


class ChallengeKind(str, Enum):
    BLINK = "blink"
    TURN_LEFT = "turn_left"
    TURN_RIGHT = "turn_right"
    LOOK_UP = "look_up"
    RETURN_CENTER = "return_center"


class ExperimentalPadDecision(str, Enum):
    # Non-authenticating outcomes only.
    PASS = "EXPERIMENTAL_PAD_PASS"
    FAIL = "SPOOF_SUSPECTED"
    CHALLENGE_FAILED = "CHALLENGE_FAILED"
    UNAVAILABLE = "PAD_UNAVAILABLE"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    ERROR = "ERROR"


@dataclass(frozen=True)
class FrameObservation:
    """One validated camera/frame observation."""

    timestamp_ns: int
    frame_index: int
    gray: np.ndarray  # 2D uint8/float grayscale frame
    face_box: tuple[int, int, int, int] | None = None  # x,y,w,h
    landmarks: np.ndarray | None = None  # (5,2) or (68,2) float
    identity_score: float | None = None
    frame_mean: float | None = None
    frame_std: float | None = None
    source: str = "camera"  # camera|synthetic|test

    def age_ns(self, now_ns: int) -> int:
        return now_ns - self.timestamp_ns


@dataclass(frozen=True)
class LivenessSignal:
    name: str
    available: bool
    score: float | None  # 0..1 confidence/suspicion contribution, semantics per name
    passed: bool | None
    reason: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExperimentalPadResult:
    decision: ExperimentalPadDecision
    reason: str
    signals: tuple[LivenessSignal, ...] = ()
    confidence: float | None = None
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def authenticates(self) -> bool:
        # Hard invariant: experimental result never authenticates.
        return False

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.value,
            "reason": self.reason,
            "confidence": self.confidence,
            "authenticates": False,
            "security_note": "Experimental 2D-IR PAD only; NOT hardware-backed and NOT an authentication decision.",
            "signals": [
                {
                    "name": s.name,
                    "available": s.available,
                    "score": s.score,
                    "passed": s.passed,
                    "reason": s.reason,
                    "details": s.details,
                }
                for s in self.signals
            ],
            "details": dict(self.details),
        }
