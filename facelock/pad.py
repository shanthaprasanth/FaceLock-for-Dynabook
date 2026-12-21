"""Presentation Attack Detection (PAD) provider architecture and validation.

This module implements:
- Hardware capability discovery and reporting
- Hardware trust profile verification (no boolean trust flags)
- Frame and biometric evidence validation (anti-replay, source, dtype, shape)
- Liveness result validation (fail-closed)
- Timeout and exception handling
- Structured security logging

Security invariant:
An unverified, mocked, synthetic, or unsupported PAD provider MUST always fail
closed (DENY / PAD_UNAVAILABLE). Only a genuinely validated hardware PAD
provider with a registered HardwareTrustProfile and hardware-sourced evidence
returning both ``PadDecision.PASS`` and ``validated=True`` may authorize
authentication.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import OrderedDict
from dataclasses import dataclass, field
from enum import Enum
import hashlib
import logging
import os
import pathlib
import subprocess
import time
from typing import Any, Sequence

import numpy as np

DEFAULT_PAD_TIMEOUT_MS = 2500
MIN_PAD_TIMEOUT_MS = 100
MAX_PAD_TIMEOUT_MS = 10000
MAX_EVIDENCE_AGE_NS = 5_000_000_000  # 5 seconds
MAX_FUTURE_SKEW_NS = 500_000_000     # 500 ms
REPLAY_CACHE_CAPACITY = 256

logger = logging.getLogger("facelock.pad")


class PadDecision(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNAVAILABLE = "UNAVAILABLE"


class PadModality(str, Enum):
    HARDWARE_ATTESTATION = "hardware_attestation"
    STRUCTURED_LIGHT = "structured_light"
    TIME_OF_FLIGHT = "time_of_flight"
    STEREO_DEPTH = "stereo_depth"
    IR_2D_ONLY = "ir_2d_only"
    RGB_2D_ONLY = "rgb_2d_only"


@dataclass(frozen=True)
class HardwareTrustProfile:
    """Verified hardware identity and calibration record for a PAD sensor.

    A sensor is only eligible to return validated=True if its USB ID, driver,
    and calibration manifest hash match an entry in TRUSTED_PAD_HARDWARE.
    """

    usb_id: str
    model_name: str
    kernel_driver: str
    calibration_sha256: str
    independent_pad_validated: bool = False

    def is_valid_format(self) -> bool:
        return (
            bool(self.usb_id)
            and ":" in self.usb_id
            and bool(self.model_name)
            and bool(self.kernel_driver)
            and len(self.calibration_sha256) == 64
            and all(c in "0123456789abcdef" for c in self.calibration_sha256.lower())
            and self.independent_pad_validated is True
        )


# Registry of hardware sensors that have completed physical PAD calibration
# and independent spoofing validation. Intentionally empty on this host:
# Dynabook 04f2:b6f0 is 2D IR only, and no external PAD sensor is attached.
TRUSTED_PAD_HARDWARE: dict[str, HardwareTrustProfile] = {}


@dataclass(frozen=True)
class PadCapabilities:
    provider_name: str
    hardware_supported: bool
    validated: bool
    modalities: tuple[str, ...]
    has_depth_stream: bool = False
    has_stereo_ir: bool = False
    has_tof: bool = False
    has_structured_light: bool = False
    has_hardware_attestation: bool = False
    device_path: str = ""
    usb_id: str = ""
    pixel_format: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_name": self.provider_name,
            "hardware_supported": self.hardware_supported,
            "validated": self.validated,
            "modalities": list(self.modalities),
            "has_depth_stream": self.has_depth_stream,
            "has_stereo_ir": self.has_stereo_ir,
            "has_tof": self.has_tof,
            "has_structured_light": self.has_structured_light,
            "has_hardware_attestation": self.has_hardware_attestation,
            "device_path": self.device_path,
            "usb_id": self.usb_id,
            "pixel_format": self.pixel_format,
            "reason": self.reason,
        }


@dataclass
class PadEvidence:
    device_path: str
    timestamp_ns: int
    ir_frames: list[np.ndarray] | None = None
    depth_frames: list[np.ndarray] | None = None
    attestation_token: bytes | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PadResult:
    decision: PadDecision
    reason: str
    provider_name: str
    validated: bool
    confidence: float | None = None
    elapsed_ms: float = 0.0
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def allow_auth(self) -> bool:
        """Return True only for a validated PASS result."""
        return (
            self.decision == PadDecision.PASS
            and self.validated is True
            and self.reason == "PAD_PASS"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.value,
            "reason": self.reason,
            "provider_name": self.provider_name,
            "validated": self.validated,
            "allow_auth": self.allow_auth,
            "confidence": self.confidence,
            "elapsed_ms": round(self.elapsed_ms, 3),
            "details": dict(self.details),
        }


class EvidenceReplayCache:
    """Bounded monotonic anti-replay cache for biometric PAD evidence."""

    def __init__(self, capacity: int = REPLAY_CACHE_CAPACITY):
        self._capacity = max(1, int(capacity))
        self._seen: OrderedDict[str, int] = OrderedDict()

    @staticmethod
    def evidence_digest(evidence: PadEvidence) -> str:
        h = hashlib.sha256()
        h.update(evidence.device_path.encode("utf-8", errors="replace"))
        h.update(evidence.timestamp_ns.to_bytes(8, "little", signed=False))
        for group in (evidence.ir_frames, evidence.depth_frames):
            if group:
                for arr in group:
                    h.update(str(arr.shape).encode("ascii"))
                    h.update(str(arr.dtype).encode("ascii"))
                    h.update(np.ascontiguousarray(arr).tobytes())
        if evidence.attestation_token:
            h.update(bytes(evidence.attestation_token))
        return h.hexdigest()

    def check_and_insert(self, evidence: PadEvidence, now_ns: int | None = None) -> bool:
        """Return True if fresh and inserted; False if replayed."""
        current_ns = time.monotonic_ns() if now_ns is None else now_ns
        cutoff_ns = current_ns - MAX_EVIDENCE_AGE_NS
        while self._seen:
            _, ts = next(iter(self._seen.items()))
            if ts < cutoff_ns:
                self._seen.popitem(last=False)
            else:
                break

        digest = self.evidence_digest(evidence)
        if digest in self._seen:
            return False
        if len(self._seen) >= self._capacity:
            self._seen.popitem(last=False)
        self._seen[digest] = evidence.timestamp_ns
        return True


_DEFAULT_REPLAY_CACHE = EvidenceReplayCache()


def _probe_v4l2_device(device_path: str) -> dict[str, str]:
    """Inspect udevadm and v4l2-ctl properties for a V4L2 device node."""
    info: dict[str, str] = {"node": "", "usb_id": "", "interface": "", "pixel_format": "", "resolution": ""}
    if not device_path:
        return info
    path = pathlib.Path(device_path)
    if not path.exists():
        return info
    node = str(path.resolve())
    info["node"] = node

    try:
        props = subprocess.run(
            ["udevadm", "info", "--query=property", "--name", node],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout.splitlines()
        prop_map: dict[str, str] = {}
        for line in props:
            if "=" in line:
                k, v = line.split("=", 1)
                prop_map[k] = v.strip().lower()
        vid = prop_map.get("ID_VENDOR_ID", "")
        pid = prop_map.get("ID_MODEL_ID", "")
        if vid and pid:
            info["usb_id"] = f"{vid}:{pid}"
        info["interface"] = prop_map.get("ID_USB_INTERFACE_NUM", "")
    except Exception:
        pass

    try:
        fmt_out = subprocess.run(
            ["v4l2-ctl", "--device", node, "--get-fmt-video"],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout
        for line in fmt_out.splitlines():
            stripped = line.strip()
            if stripped.startswith("Pixel Format"):
                if "'" in stripped:
                    info["pixel_format"] = stripped.split("'", 2)[1]
            elif stripped.startswith("Width/Height"):
                parts = stripped.split(":", 1)
                if len(parts) == 2:
                    info["resolution"] = parts[1].strip()
    except Exception:
        pass

    return info


def validate_evidence(
    evidence: PadEvidence | None,
    *,
    now_ns: int | None = None,
    max_age_ns: int = MAX_EVIDENCE_AGE_NS,
    require_frames: bool = False,
    require_hardware_source: bool = True,
) -> tuple[bool, str]:
    """Validate frame and biometric evidence before PAD evaluation."""
    if evidence is None:
        return False, "MISSING_EVIDENCE"
    if not isinstance(evidence.device_path, str) or not evidence.device_path.strip():
        return False, "INVALID_DEVICE_PATH"
    if not isinstance(evidence.timestamp_ns, int) or evidence.timestamp_ns <= 0:
        return False, "INVALID_TIMESTAMP"

    if require_hardware_source:
        src = evidence.metadata.get("source") if isinstance(evidence.metadata, dict) else None
        if src != "hardware":
            return False, "NON_HARDWARE_EVIDENCE"

    current_ns = time.monotonic_ns() if now_ns is None else now_ns
    age_ns = current_ns - evidence.timestamp_ns
    if age_ns > max_age_ns:
        return False, "STALE_EVIDENCE"
    if age_ns < -MAX_FUTURE_SKEW_NS:
        return False, "FUTURE_EVIDENCE"

    has_any_payload = bool(evidence.ir_frames or evidence.depth_frames or evidence.attestation_token)
    if require_frames and not has_any_payload:
        return False, "EMPTY_EVIDENCE"

    for frame_group, label in ((evidence.ir_frames, "IR"), (evidence.depth_frames, "DEPTH")):
        if frame_group is None:
            continue
        if not isinstance(frame_group, (list, tuple)) or len(frame_group) == 0:
            return False, f"EMPTY_{label}_FRAMES"
        ref_shape = None
        ref_dtype = None
        for frame in frame_group:
            if not isinstance(frame, np.ndarray) or frame.ndim < 2 or frame.size == 0:
                return False, f"INVALID_{label}_FRAME"
            if label == "DEPTH" and frame.dtype == np.uint8:
                return False, "INVALID_DEPTH_DTYPE"
            if ref_shape is None:
                ref_shape = frame.shape
                ref_dtype = frame.dtype
            elif frame.shape != ref_shape or frame.dtype != ref_dtype:
                return False, f"INCONSISTENT_{label}_FRAMES"
            if not np.all(np.isfinite(frame)):
                return False, f"NONFINITE_{label}_FRAME"
            if float(np.max(frame)) <= 0.0 and float(np.min(frame)) >= 0.0:
                return False, f"ZERO_{label}_FRAME"

    if evidence.attestation_token is not None:
        if not isinstance(evidence.attestation_token, (bytes, bytearray)) or len(evidence.attestation_token) == 0:
            return False, "INVALID_ATTESTATION_TOKEN"

    return True, "OK"


def validate_pad_result(result: PadResult | None) -> tuple[bool, str]:
    """Enforce fail-closed invariants on a PAD provider result."""
    if result is None:
        return False, "PAD_UNAVAILABLE"
    if not isinstance(result.decision, PadDecision):
        return False, "PAD_UNAVAILABLE"
    if result.decision == PadDecision.PASS:
        if not result.validated:
            return False, "UNVERIFIED_PROVIDER"
        if result.reason != "PAD_PASS":
            return False, "INVALID_PASS_REASON"
        return True, "PAD_PASS"
    if result.decision == PadDecision.FAIL:
        return False, result.reason or "PAD_FAILED"
    return False, result.reason or "PAD_UNAVAILABLE"


class PadProvider(ABC):
    """Abstract base class for Presentation Attack Detection providers."""

    name: str = "base"

    @abstractmethod
    def discover(self, device_path: str) -> PadCapabilities:
        """Probe hardware and report PAD capabilities."""

    @abstractmethod
    def evaluate(self, evidence: PadEvidence, timeout_ms: int = DEFAULT_PAD_TIMEOUT_MS) -> PadResult:
        """Evaluate liveness from captured evidence within timeout_ms."""


class Dynabook2DIRProvider(PadProvider):
    """PAD probe provider for the integrated Dynabook X40-J 2D IR sensor.

    The Chicony 04f2:b6f0 interface 02 sensor only outputs 8-bit GREY frames
    at 640x360 with alternating pulsed IR illumination. It has no depth stream,
    no stereo IR pair, no ToF/structured-light hardware, and no hardware liveness
    attestation. It therefore always reports hardware_supported=False and fails
    closed with PAD_UNAVAILABLE.
    """

    name = "dynabook_2d_ir_probe"

    def __init__(self, probe_fn=None):
        self._probe_fn = probe_fn or _probe_v4l2_device

    def discover(self, device_path: str) -> PadCapabilities:
        info = self._probe_fn(device_path)
        usb_id = info.get("usb_id", "")
        fmt = info.get("pixel_format", "")
        return PadCapabilities(
            provider_name=self.name,
            hardware_supported=False,
            validated=False,
            modalities=(PadModality.IR_2D_ONLY.value,),
            has_depth_stream=False,
            has_stereo_ir=False,
            has_tof=False,
            has_structured_light=False,
            has_hardware_attestation=False,
            device_path=info.get("node", "") or device_path,
            usb_id=usb_id,
            pixel_format=fmt,
            reason=(
                "2D 8-bit GREY IR sensor with pulsed LED only; no depth stream, "
                "stereo IR, ToF, structured light, or hardware liveness attestation"
            ),
        )

    def evaluate(self, evidence: PadEvidence, timeout_ms: int = DEFAULT_PAD_TIMEOUT_MS) -> PadResult:
        start_ns = time.monotonic_ns()
        elapsed_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
        return PadResult(
            decision=PadDecision.UNAVAILABLE,
            reason="PAD_UNAVAILABLE",
            provider_name=self.name,
            validated=False,
            elapsed_ms=elapsed_ms,
            details={"blocker": "2d_ir_hardware_lacks_depth_or_attestation"},
        )


class DepthGeometryPadProvider(PadProvider):
    """Depth-map geometry analyzer for external depth/ToF/structured-light sensors.

    Checks depth-map validity, physical face distance bounds (200mm - 1200mm),
    and 3D facial surface relief (rejecting flat planes such as printed photos
    and phone/monitor replay screens).

    Security policy:
    Cannot be enabled by a caller Boolean. Hardware validation requires BOTH:
    1) A live depth stream (Z16/D16/INVZ/DEPTH) discovered on the device.
    2) A matching, independently validated HardwareTrustProfile registered in
       ``trust_registry`` (defaulting to ``TRUSTED_PAD_HARDWARE``, which is
       empty until physical PAD validation is completed for a specific sensor).
    """

    name = "depth_geometry_pad"
    MIN_DEPTH_MM = 200.0
    MAX_DEPTH_MM = 1200.0
    MIN_VALID_PIXEL_RATIO = 0.60
    MIN_RELIEF_SPAN_MM = 18.0
    MIN_RELIEF_STD_MM = 5.0

    def __init__(
        self,
        *,
        trust_registry: dict[str, HardwareTrustProfile] | None = None,
        probe_fn=None,
    ):
        self._trust_registry = TRUSTED_PAD_HARDWARE if trust_registry is None else trust_registry
        self._probe_fn = probe_fn or _probe_v4l2_device

    def _is_trusted_hardware(self, info: dict[str, str]) -> bool:
        fmt = info.get("pixel_format", "")
        usb_id = info.get("usb_id", "")
        if fmt not in ("Z16", "D16", "INVZ", "DEPTH"):
            return False
        profile = self._trust_registry.get(usb_id)
        if profile is None or not profile.is_valid_format():
            return False
        return profile.usb_id == usb_id

    def discover(self, device_path: str) -> PadCapabilities:
        info = self._probe_fn(device_path)
        fmt = info.get("pixel_format", "")
        has_depth = fmt in ("Z16", "D16", "INVZ", "DEPTH")
        trusted = self._is_trusted_hardware(info)
        if not has_depth:
            reason = "No V4L2 depth stream (Z16/D16) available on device"
        elif not trusted:
            reason = "Depth stream present but sensor lacks registered HardwareTrustProfile"
        else:
            reason = "Verified depth sensor with registered HardwareTrustProfile"
        return PadCapabilities(
            provider_name=self.name,
            hardware_supported=has_depth,
            validated=trusted,
            modalities=(PadModality.STEREO_DEPTH.value,) if has_depth else (),
            has_depth_stream=has_depth,
            has_stereo_ir=has_depth,
            has_tof=False,
            has_structured_light=False,
            has_hardware_attestation=False,
            device_path=info.get("node", "") or device_path,
            usb_id=info.get("usb_id", ""),
            pixel_format=fmt,
            reason=reason,
        )

    def evaluate_geometry_only(self, evidence: PadEvidence, timeout_ms: int = DEFAULT_PAD_TIMEOUT_MS) -> PadResult:
        """Run geometry classification for offline/synthetic evaluation only.

        Always sets validated=False so synthetic/offline evaluation can never
        produce an authentication-authorizing PASS (allow_auth is always False).
        """
        res = self._classify_depth(evidence, timeout_ms=timeout_ms, hardware_validated=False)
        if res.decision == PadDecision.PASS:
            return PadResult(
                decision=PadDecision.UNAVAILABLE,
                reason="SYNTHETIC_ALGO_PASS_NOT_AUTH",
                provider_name=self.name,
                validated=False,
                confidence=res.confidence,
                elapsed_ms=res.elapsed_ms,
                details={**res.details, "algorithm_decision": "PASS"},
            )
        return res

    def _classify_depth(
        self,
        evidence: PadEvidence,
        *,
        timeout_ms: int,
        hardware_validated: bool,
    ) -> PadResult:
        start_ns = time.monotonic_ns()
        deadline_ns = start_ns + int(timeout_ms) * 1_000_000

        if not evidence.depth_frames:
            return PadResult(
                decision=PadDecision.UNAVAILABLE,
                reason="PAD_UNAVAILABLE",
                provider_name=self.name,
                validated=False,
                elapsed_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
                details={"error": "missing_depth_frames"},
            )

        depth = evidence.depth_frames[-1].astype(np.float32)
        if time.monotonic_ns() > deadline_ns:
            return PadResult(
                decision=PadDecision.FAIL,
                reason="TIMEOUT",
                provider_name=self.name,
                validated=False,
                elapsed_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
            )

        valid_mask = (depth >= self.MIN_DEPTH_MM) & (depth <= self.MAX_DEPTH_MM)
        valid_ratio = float(np.mean(valid_mask))
        if valid_ratio < self.MIN_VALID_PIXEL_RATIO:
            return PadResult(
                decision=PadDecision.FAIL,
                reason="PAD_FAILED",
                provider_name=self.name,
                validated=hardware_validated,
                elapsed_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
                details={"failure": "insufficient_valid_depth", "valid_ratio": round(valid_ratio, 4)},
            )

        valid_vals = depth[valid_mask]
        p5, p95 = np.percentile(valid_vals, [5, 95])
        relief_span = float(p95 - p5)
        relief_std = float(np.std(valid_vals))
        elapsed_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0

        if relief_span < self.MIN_RELIEF_SPAN_MM or relief_std < self.MIN_RELIEF_STD_MM:
            return PadResult(
                decision=PadDecision.FAIL,
                reason="PAD_FAILED",
                provider_name=self.name,
                validated=hardware_validated,
                confidence=0.0,
                elapsed_ms=elapsed_ms,
                details={
                    "failure": "flat_surface_spoof_detected",
                    "relief_span_mm": round(relief_span, 2),
                    "relief_std_mm": round(relief_std, 2),
                },
            )

        if not hardware_validated:
            # Geometry-only classification: good 3D relief detected but hardware
            # is not trusted/validated, so this can never authorize authentication.
            return PadResult(
                decision=PadDecision.PASS,
                reason="PAD_PASS",
                provider_name=self.name,
                validated=False,
                elapsed_ms=elapsed_ms,
                details={
                    "blocker": "unvalidated_depth_sensor",
                    "relief_span_mm": round(relief_span, 2),
                    "relief_std_mm": round(relief_std, 2),
                },
            )

        return PadResult(
            decision=PadDecision.PASS,
            reason="PAD_PASS",
            provider_name=self.name,
            validated=True,
            confidence=min(1.0, relief_span / 40.0),
            elapsed_ms=elapsed_ms,
            details={
                "relief_span_mm": round(relief_span, 2),
                "relief_std_mm": round(relief_std, 2),
                "valid_ratio": round(valid_ratio, 4),
            },
        )

    def evaluate(self, evidence: PadEvidence, timeout_ms: int = DEFAULT_PAD_TIMEOUT_MS) -> PadResult:
        cap = self.discover(evidence.device_path)
        if not (cap.hardware_supported and cap.validated):
            return PadResult(
                decision=PadDecision.UNAVAILABLE,
                reason="PAD_UNAVAILABLE",
                provider_name=self.name,
                validated=False,
                details={"blocker": cap.reason},
            )
        return self._classify_depth(evidence, timeout_ms=timeout_ms, hardware_validated=True)


def default_pad_providers() -> list[PadProvider]:
    """Return the ordered list of PAD providers (hardware-backed first, 2D probe last)."""
    return [
        DepthGeometryPadProvider(),
        Dynabook2DIRProvider(),
    ]


def discover_pad_providers(
    device_path: str,
    providers: Sequence[PadProvider] | None = None,
) -> list[PadCapabilities]:
    """Discover and report capabilities for all configured PAD providers."""
    provider_list = list(providers) if providers is not None else default_pad_providers()
    caps: list[PadCapabilities] = []
    for provider in provider_list:
        try:
            caps.append(provider.discover(device_path))
        except Exception as exc:
            caps.append(
                PadCapabilities(
                    provider_name=getattr(provider, "name", type(provider).__name__),
                    hardware_supported=False,
                    validated=False,
                    modalities=(),
                    device_path=device_path,
                    reason=f"discovery_error: {type(exc).__name__}",
                )
            )
    return caps


def select_pad_provider(
    device_path: str,
    providers: Sequence[PadProvider] | None = None,
) -> tuple[PadProvider | None, PadCapabilities | None]:
    """Select the strongest supported and validated PAD provider, if any."""
    provider_list = list(providers) if providers is not None else default_pad_providers()
    first_probe: tuple[PadProvider, PadCapabilities] | None = None
    for provider in provider_list:
        try:
            cap = provider.discover(device_path)
        except Exception:
            continue
        if first_probe is None or (cap.pixel_format == "GREY" and cap.usb_id == "04f2:b6f0"):
            first_probe = (provider, cap)
        if cap.hardware_supported and cap.validated:
            return provider, cap
    return first_probe if first_probe is not None else (None, None)


def _devices_match(expected_path: str, evidence_path: str) -> bool:
    if expected_path == evidence_path:
        return True
    try:
        return os.path.realpath(expected_path) == os.path.realpath(evidence_path)
    except OSError:
        return False


def evaluate_pad(
    device_path: str,
    evidence: PadEvidence | None = None,
    *,
    timeout_ms: int = DEFAULT_PAD_TIMEOUT_MS,
    providers: Sequence[PadProvider] | None = None,
    pad_logger: logging.Logger | None = None,
    replay_cache: EvidenceReplayCache | None = _DEFAULT_REPLAY_CACHE,
) -> PadResult:
    """Discover PAD provider, validate evidence, enforce timeout, and fail closed."""
    log = pad_logger or logger
    start_ns = time.monotonic_ns()

    if timeout_ms < MIN_PAD_TIMEOUT_MS or timeout_ms > MAX_PAD_TIMEOUT_MS:
        res = PadResult(
            decision=PadDecision.UNAVAILABLE,
            reason="INVALID_TIMEOUT",
            provider_name="none",
            validated=False,
            elapsed_ms=0.0,
        )
        log.warning("pad_eval decision=%s reason=%s device=%s", res.decision.value, res.reason, device_path)
        return res

    if evidence is not None:
        ev_ok, ev_reason = validate_evidence(evidence, require_hardware_source=True)
        if not ev_ok:
            res = PadResult(
                decision=PadDecision.FAIL,
                reason=ev_reason,
                provider_name="none",
                validated=False,
                elapsed_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
            )
            log.warning(
                "pad_eval decision=%s reason=%s device=%s",
                res.decision.value,
                res.reason,
                device_path,
            )
            return res
        if not _devices_match(device_path, evidence.device_path):
            res = PadResult(
                decision=PadDecision.FAIL,
                reason="DEVICE_MISMATCH",
                provider_name="none",
                validated=False,
                elapsed_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
            )
            log.warning("pad_eval decision=FAIL reason=DEVICE_MISMATCH device=%s", device_path)
            return res
        if replay_cache is not None and not replay_cache.check_and_insert(evidence):
            res = PadResult(
                decision=PadDecision.FAIL,
                reason="REPLAYED_EVIDENCE",
                provider_name="none",
                validated=False,
                elapsed_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
            )
            log.warning("pad_eval decision=FAIL reason=REPLAYED_EVIDENCE device=%s", device_path)
            return res

    provider, cap = select_pad_provider(device_path, providers=providers)
    if provider is None or cap is None or not cap.hardware_supported or not cap.validated:
        reason = "PAD_UNAVAILABLE"
        pname = cap.provider_name if cap is not None else "none"
        details = {"cap_reason": cap.reason} if cap is not None else {}
        res = PadResult(
            decision=PadDecision.UNAVAILABLE,
            reason=reason,
            provider_name=pname,
            validated=False,
            elapsed_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
            details=details,
        )
        log.info(
            "pad_eval provider=%s decision=%s reason=%s device=%s",
            pname,
            res.decision.value,
            res.reason,
            device_path,
        )
        return res

    if evidence is None:
        res = PadResult(
            decision=PadDecision.FAIL,
            reason="MISSING_EVIDENCE",
            provider_name=provider.name,
            validated=False,
            elapsed_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
        )
        log.warning("pad_eval provider=%s decision=FAIL reason=MISSING_EVIDENCE", provider.name)
        return res

    try:
        raw_result = provider.evaluate(evidence, timeout_ms=timeout_ms)
    except TimeoutError:
        res = PadResult(
            decision=PadDecision.FAIL,
            reason="TIMEOUT",
            provider_name=provider.name,
            validated=False,
            elapsed_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
        )
        log.warning("pad_eval provider=%s decision=FAIL reason=TIMEOUT", provider.name)
        return res
    except Exception as exc:
        res = PadResult(
            decision=PadDecision.UNAVAILABLE,
            reason="PROVIDER_ERROR",
            provider_name=provider.name,
            validated=False,
            elapsed_ms=(time.monotonic_ns() - start_ns) / 1_000_000.0,
            details={"error": type(exc).__name__},
        )
        log.error(
            "pad_eval provider=%s decision=UNAVAILABLE reason=PROVIDER_ERROR error=%s",
            provider.name,
            type(exc).__name__,
        )
        return res

    elapsed_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
    if elapsed_ms > float(timeout_ms):
        res = PadResult(
            decision=PadDecision.FAIL,
            reason="TIMEOUT",
            provider_name=provider.name,
            validated=False,
            elapsed_ms=elapsed_ms,
        )
        log.warning("pad_eval provider=%s decision=FAIL reason=TIMEOUT elapsed_ms=%.1f", provider.name, elapsed_ms)
        return res

    if raw_result.provider_name != provider.name:
        res = PadResult(
            decision=PadDecision.UNAVAILABLE,
            reason="PROVIDER_MISMATCH",
            provider_name=provider.name,
            validated=False,
            elapsed_ms=elapsed_ms,
        )
        log.warning("pad_eval provider=%s coerced_to=UNAVAILABLE reason=PROVIDER_MISMATCH", provider.name)
        return res

    valid_ok, valid_reason = validate_pad_result(raw_result)
    if not valid_ok and raw_result.decision == PadDecision.PASS:
        res = PadResult(
            decision=PadDecision.UNAVAILABLE,
            reason=valid_reason,
            provider_name=provider.name,
            validated=False,
            elapsed_ms=elapsed_ms,
        )
        log.warning("pad_eval provider=%s coerced_to=UNAVAILABLE reason=%s", provider.name, valid_reason)
        return res

    log.info(
        "pad_eval provider=%s decision=%s reason=%s validated=%s elapsed_ms=%.1f",
        raw_result.provider_name,
        raw_result.decision.value,
        raw_result.reason,
        raw_result.validated,
        elapsed_ms,
    )
    return raw_result
