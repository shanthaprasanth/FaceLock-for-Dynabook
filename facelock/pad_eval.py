"""Safe, reproducible PAD attack evaluation framework.

Separates synthetic/simulated tests from real physical attack datasets and
reports FAR/FRR strictly from measured test cases. Never fabricates physical
dataset metrics when no physical dataset is supplied, and never allows a
synthetic dataset to produce an authentication-authorizing PAD_PASS.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import time
from typing import Any, Sequence

import numpy as np

from .pad import (
    DEFAULT_PAD_TIMEOUT_MS,
    DepthGeometryPadProvider,
    EvidenceReplayCache,
    PadDecision,
    PadEvidence,
    PadProvider,
    evaluate_pad,
    validate_evidence,
)


class AttackType(str, Enum):
    BONA_FIDE = "bona_fide"
    PRINTED_PHOTO = "printed_photo"
    PHONE_REPLAY = "phone_replay"
    MONITOR_REPLAY = "monitor_replay"
    VIDEO_REPLAY = "video_replay"
    FLAT_MASK = "flat_mask"
    FORGED_EVIDENCE = "forged_evidence"
    STALE_EVIDENCE = "stale_evidence"


class DatasetOrigin(str, Enum):
    SYNTHETIC = "synthetic"
    PHYSICAL = "physical"


@dataclass(frozen=True)
class PadTestCase:
    case_id: str
    attack_type: AttackType
    dataset_origin: DatasetOrigin
    evidence: PadEvidence
    description: str = ""

    @property
    def is_attack(self) -> bool:
        return self.attack_type != AttackType.BONA_FIDE


@dataclass(frozen=True)
class PadEvalReport:
    provider_name: str
    dataset_origin: DatasetOrigin
    evaluation_mode: str
    total_cases: int
    bona_fide_cases: int
    attack_cases: int
    auth_allows: int
    false_accepts: int
    false_rejects: int
    unavailable_count: int
    far: float | None
    frr: float | None
    per_attack: dict[str, dict[str, int]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_name": self.provider_name,
            "dataset_origin": self.dataset_origin.value,
            "evaluation_mode": self.evaluation_mode,
            "total_cases": self.total_cases,
            "bona_fide_cases": self.bona_fide_cases,
            "attack_cases": self.attack_cases,
            "auth_allows": self.auth_allows,
            "false_accepts": self.false_accepts,
            "false_rejects": self.false_rejects,
            "unavailable_count": self.unavailable_count,
            "far": self.far,
            "frr": self.frr,
            "per_attack": self.per_attack,
        }


def _make_synthetic_ir_frame(seed: int, mean_val: float = 40.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    frame = rng.normal(loc=mean_val, scale=8.0, size=(360, 640))
    return np.clip(frame, 1.0, 255.0).astype(np.uint8)


def _make_synthetic_3d_face_depth(distance_mm: float = 520.0) -> np.ndarray:
    """Create a synthetic 3D facial depth map with realistic nose/cheek relief."""
    yy, xx = np.mgrid[0:360, 0:640].astype(np.float32)
    cy, cx = 180.0, 320.0
    r2 = ((xx - cx) / 90.0) ** 2 + ((yy - cy) / 120.0) ** 2
    depth = np.full((360, 640), distance_mm + 250.0, dtype=np.float32)
    face_mask = r2 <= 1.0
    depth[face_mask] = distance_mm + 55.0 * (1.0 - np.sqrt(np.clip(1.0 - r2[face_mask], 0.0, 1.0)))
    return depth.astype(np.uint16)


def _make_synthetic_flat_depth(distance_mm: float = 520.0, noise_mm: float = 1.0) -> np.ndarray:
    """Create a flat-plane depth map representing a printed photo or screen."""
    rng = np.random.default_rng(42)
    plane = np.full((360, 640), distance_mm, dtype=np.float32)
    plane += rng.normal(0.0, noise_mm, size=(360, 640)).astype(np.float32)
    return np.clip(plane, 100.0, 2000.0).astype(np.uint16)


def build_synthetic_attack_suite(device_path: str = "/dev/video2") -> list[PadTestCase]:
    """Build deterministic synthetic test cases covering major presentation attacks."""
    now_ns = time.monotonic_ns()
    ir_bright = _make_synthetic_ir_frame(seed=1, mean_val=42.0)
    ir_bright_2 = _make_synthetic_ir_frame(seed=2, mean_val=41.0)
    meta = {"source": "synthetic"}

    return [
        PadTestCase(
            case_id="syn_bona_fide_1",
            attack_type=AttackType.BONA_FIDE,
            dataset_origin=DatasetOrigin.SYNTHETIC,
            evidence=PadEvidence(
                device_path=device_path,
                timestamp_ns=now_ns,
                ir_frames=[ir_bright],
                depth_frames=[_make_synthetic_3d_face_depth(500.0)],
                metadata=dict(meta),
            ),
            description="Synthetic live 3D face at 500mm",
        ),
        PadTestCase(
            case_id="syn_printed_photo_1",
            attack_type=AttackType.PRINTED_PHOTO,
            dataset_origin=DatasetOrigin.SYNTHETIC,
            evidence=PadEvidence(
                device_path=device_path,
                timestamp_ns=now_ns,
                ir_frames=[ir_bright],
                depth_frames=[_make_synthetic_flat_depth(500.0, noise_mm=1.0)],
                metadata=dict(meta),
            ),
            description="Synthetic flat printed photo under IR illumination",
        ),
        PadTestCase(
            case_id="syn_phone_replay_1",
            attack_type=AttackType.PHONE_REPLAY,
            dataset_origin=DatasetOrigin.SYNTHETIC,
            evidence=PadEvidence(
                device_path=device_path,
                timestamp_ns=now_ns,
                ir_frames=[ir_bright],
                depth_frames=[_make_synthetic_flat_depth(450.0, noise_mm=0.8)],
                metadata=dict(meta),
            ),
            description="Synthetic smartphone screen replay at 450mm",
        ),
        PadTestCase(
            case_id="syn_monitor_replay_1",
            attack_type=AttackType.MONITOR_REPLAY,
            dataset_origin=DatasetOrigin.SYNTHETIC,
            evidence=PadEvidence(
                device_path=device_path,
                timestamp_ns=now_ns,
                ir_frames=[ir_bright],
                depth_frames=[_make_synthetic_flat_depth(620.0, noise_mm=0.8)],
                metadata=dict(meta),
            ),
            description="Synthetic external monitor replay at 620mm",
        ),
        PadTestCase(
            case_id="syn_video_replay_1",
            attack_type=AttackType.VIDEO_REPLAY,
            dataset_origin=DatasetOrigin.SYNTHETIC,
            evidence=PadEvidence(
                device_path=device_path,
                timestamp_ns=now_ns,
                ir_frames=[ir_bright, ir_bright_2],
                depth_frames=[_make_synthetic_flat_depth(480.0, noise_mm=1.2)],
                metadata=dict(meta),
            ),
            description="Synthetic recorded video replay on flat display",
        ),
        PadTestCase(
            case_id="syn_stale_evidence_1",
            attack_type=AttackType.STALE_EVIDENCE,
            dataset_origin=DatasetOrigin.SYNTHETIC,
            evidence=PadEvidence(
                device_path=device_path,
                timestamp_ns=max(1, now_ns - 30_000_000_000),
                ir_frames=[ir_bright],
                depth_frames=[_make_synthetic_3d_face_depth(500.0)],
                metadata=dict(meta),
            ),
            description="Synthetic stale/replayed timestamp evidence (30s old)",
        ),
        PadTestCase(
            case_id="syn_forged_nan_1",
            attack_type=AttackType.FORGED_EVIDENCE,
            dataset_origin=DatasetOrigin.SYNTHETIC,
            evidence=PadEvidence(
                device_path=device_path,
                timestamp_ns=now_ns,
                ir_frames=[np.full((360, 640), np.nan, dtype=np.float32)],
                metadata=dict(meta),
            ),
            description="Synthetic corrupted/non-finite frame injection",
        ),
    ]


def run_pad_evaluation(
    cases: Sequence[PadTestCase],
    *,
    providers: Sequence[PadProvider] | None = None,
    device_path: str = "/dev/video2",
    timeout_ms: int = DEFAULT_PAD_TIMEOUT_MS,
    dataset_origin: DatasetOrigin = DatasetOrigin.SYNTHETIC,
    algorithm_eval_only: bool = False,
) -> PadEvalReport:
    """Run PAD evaluation across labeled test cases.

    - In default auth-boundary mode (``algorithm_eval_only=False``), calls
      ``evaluate_pad()`` directly. Synthetic datasets are always denied
      (``auth_allows == 0``).
    - In ``algorithm_eval_only=True`` mode for offline depth-geometry testing,
      evaluates the geometry classifier without granting auth (``auth_allows == 0``
      is still enforced).
    """
    if not cases:
        raise ValueError("Cannot evaluate empty test case list")

    bona_fide = 0
    attacks = 0
    auth_allows = 0
    false_accepts = 0
    false_rejects = 0
    unavailable = 0
    per_attack: dict[str, dict[str, int]] = {}
    last_provider = "none"
    replay_cache = EvidenceReplayCache()

    depth_algo = DepthGeometryPadProvider()

    for case in cases:
        if case.dataset_origin != dataset_origin:
            raise ValueError(
                f"Mixed dataset origins in single report: expected {dataset_origin.value}, got {case.dataset_origin.value}"
            )

        if algorithm_eval_only:
            last_provider = depth_algo.name
            ev_ok, _ = validate_evidence(case.evidence, require_hardware_source=False)
            if not ev_ok:
                accepted_as_live = False
                is_unavailable = False
                allow_auth = False
            else:
                res = depth_algo.evaluate_geometry_only(case.evidence, timeout_ms=timeout_ms)
                allow_auth = res.allow_auth  # Always False
                accepted_as_live = res.details.get("algorithm_decision") == "PASS"
                is_unavailable = res.decision == PadDecision.UNAVAILABLE and not accepted_as_live
        else:
            res = evaluate_pad(
                device_path,
                evidence=case.evidence,
                timeout_ms=timeout_ms,
                providers=providers,
                replay_cache=replay_cache,
            )
            if res.provider_name != "none":
                last_provider = res.provider_name
            allow_auth = res.allow_auth
            accepted_as_live = allow_auth
            is_unavailable = res.decision == PadDecision.UNAVAILABLE

        if allow_auth:
            auth_allows += 1

        bucket = per_attack.setdefault(
            case.attack_type.value,
            {"total": 0, "allow": 0, "deny": 0, "unavailable": 0},
        )
        bucket["total"] += 1
        if is_unavailable:
            unavailable += 1
            bucket["unavailable"] += 1

        if case.is_attack:
            attacks += 1
            if accepted_as_live:
                false_accepts += 1
                bucket["allow"] += 1
            else:
                bucket["deny"] += 1
        else:
            bona_fide += 1
            if accepted_as_live:
                bucket["allow"] += 1
            else:
                false_rejects += 1
                bucket["deny"] += 1

    far = (false_accepts / attacks) if attacks > 0 else None
    frr = (false_rejects / bona_fide) if bona_fide > 0 else None

    return PadEvalReport(
        provider_name=last_provider,
        dataset_origin=dataset_origin,
        evaluation_mode="algorithm_eval_only" if algorithm_eval_only else "auth_boundary",
        total_cases=len(cases),
        bona_fide_cases=bona_fide,
        attack_cases=attacks,
        auth_allows=auth_allows,
        false_accepts=false_accepts,
        false_rejects=false_rejects,
        unavailable_count=unavailable,
        far=far,
        frr=frr,
        per_attack=per_attack,
    )
