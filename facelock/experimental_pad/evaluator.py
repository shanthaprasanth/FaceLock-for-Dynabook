"""Offline evaluator for experimental PAD signals (synthetic/controlled only)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from .types import ExperimentalPadDecision, FrameObservation
from .fusion import evaluate_experimental_pad


@dataclass
class EvalCase:
    name: str
    label: str  # "live_like" or "spoof_like"
    observations: list[FrameObservation]


def _make_live_like(now_ns: int) -> list[FrameObservation]:
    obs = []
    for i in range(8):
        frame = np.full((120, 160), 35 + (i % 2) * 10, dtype=np.uint8)
        x = 55 + (i % 4) - 1  # small natural motion
        y = 30 + (i % 2)
        frame[y:y+60, x:x+50] = 130 + ((i * 7 + np.arange(50)[None, :] * 3 + np.arange(60)[:, None] * 2) % 17)
        lm = np.array([[x+10,y+15],[x+40,y+15],[x+25 + (i%3)-1,y+30],[x+15,y+48],[x+35,y+48]], dtype=np.float32)
        obs.append(FrameObservation(now_ns + i*100_000_000, i, frame, (x,y,50,60), lm, 0.8, frame_mean=float(np.mean(frame)), frame_std=float(np.std(frame)), source="synthetic"))
    return obs


def _make_static_spoof(now_ns: int) -> list[FrameObservation]:
    obs = []
    frame = np.full((120, 160), 40, dtype=np.uint8)
    x, y = 55, 30
    frame[y:y+60, x:x+50] = 130
    lm = np.array([[x+10,y+15],[x+40,y+15],[x+25,y+30],[x+15,y+48],[x+35,y+48]], dtype=np.float32)
    for i in range(8):
        obs.append(FrameObservation(now_ns + i*100_000_000, i, frame.copy(), (x,y,50,60), lm.copy(), 0.9, frame_mean=float(np.mean(frame)), frame_std=float(np.std(frame)), source="synthetic"))
    return obs


def _make_replay_static_loop(now_ns: int) -> list[FrameObservation]:
    """Simulated replay: a short static sequence looped (obvious duplicate frames)."""
    base = []
    for i in range(2):
        frame = np.full((120, 160), 40, dtype=np.uint8)
        x, y = 55, 30
        frame[y:y+60, x:x+50] = 130 + ((np.arange(50)[None, :] * 3 + np.arange(60)[:, None] * 2) % 17)
        lm = np.array([[x+10,y+15],[x+40,y+15],[x+25,y+30],[x+15,y+48],[x+35,y+48]], dtype=np.float32)
        base.append((frame, (x, y, 50, 60), lm))
    obs = []
    for i in range(8):
        frame, box, lm = base[i % len(base)]
        obs.append(FrameObservation(now_ns + i*100_000_000, i, frame.copy(), box, lm.copy(), 0.9, frame_mean=float(np.mean(frame)), frame_std=float(np.std(frame)), source="synthetic"))
    return obs


def default_synthetic_cases() -> list[EvalCase]:
    now = time.monotonic_ns()
    return [
        EvalCase("live_like_motion", "live_like", _make_live_like(now)),
        EvalCase("static_photo_like", "spoof_like", _make_static_spoof(now)),
        EvalCase("replay_static_loop", "spoof_like", _make_replay_static_loop(now)),
    ]


def run_synthetic_evaluation() -> dict[str, Any]:
    cases = default_synthetic_cases()
    rows = []
    fp = fn = tp = tn = 0
    for case in cases:
        res = evaluate_experimental_pad(case.observations, now_ns=case.observations[-1].timestamp_ns + 1_000_000)
        predicted_spoof = res.decision in (ExperimentalPadDecision.FAIL, ExperimentalPadDecision.CHALLENGE_FAILED)
        actual_spoof = case.label == "spoof_like"
        if predicted_spoof and actual_spoof:
            tp += 1
        elif predicted_spoof and not actual_spoof:
            fp += 1
        elif (not predicted_spoof) and actual_spoof:
            fn += 1
        else:
            tn += 1
        rows.append({"name": case.name, "label": case.label, "decision": res.decision.value, "reason": res.reason, "confidence": res.confidence})
    return {
        "dataset": "synthetic_controlled",
        "measured": True,
        "physical_far_frr": "NOT_MEASURED",
        "counts": {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "total": len(cases)},
        "cases": rows,
        "note": "Synthetic-only sanity check. Not real-world PAD performance.",
    }
