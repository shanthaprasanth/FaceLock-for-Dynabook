"""Unit and integration tests for FaceLock PAD architecture and attack evaluation."""

import json
import logging
import pathlib
import subprocess
import sys
import time
import unittest
from unittest import mock

import numpy as np

from facelock.pad import (
    DepthGeometryPadProvider,
    Dynabook2DIRProvider,
    PadCapabilities,
    PadDecision,
    PadEvidence,
    PadModality,
    PadProvider,
    PadResult,
    discover_pad_providers,
    evaluate_pad,
    select_pad_provider,
    validate_evidence,
    validate_pad_result,
)
from facelock.pad_eval import (
    AttackType,
    DatasetOrigin,
    build_synthetic_attack_suite,
    run_pad_evaluation,
)
from facelock.security import face_auth_decision


class _MockUnverifiedPassProvider(PadProvider):
    name = "mock_unverified"

    def discover(self, device_path: str) -> PadCapabilities:
        return PadCapabilities(
            provider_name=self.name,
            hardware_supported=True,
            validated=True,
            modalities=(PadModality.STEREO_DEPTH.value,),
            has_depth_stream=True,
            device_path=device_path,
        )

    def evaluate(self, evidence: PadEvidence, timeout_ms: int = 2500) -> PadResult:
        # Deliberately returns PASS with validated=False to test fail-closed coercion
        return PadResult(
            decision=PadDecision.PASS,
            reason="PAD_PASS",
            provider_name=self.name,
            validated=False,
        )


class _MockTimeoutProvider(PadProvider):
    name = "mock_timeout"

    def discover(self, device_path: str) -> PadCapabilities:
        return PadCapabilities(
            provider_name=self.name,
            hardware_supported=True,
            validated=True,
            modalities=(PadModality.TIME_OF_FLIGHT.value,),
            has_tof=True,
            device_path=device_path,
        )

    def evaluate(self, evidence: PadEvidence, timeout_ms: int = 2500) -> PadResult:
        raise TimeoutError("sensor stalled")


class _MockCrashProvider(PadProvider):
    name = "mock_crash"

    def discover(self, device_path: str) -> PadCapabilities:
        return PadCapabilities(
            provider_name=self.name,
            hardware_supported=True,
            validated=True,
            modalities=(PadModality.TIME_OF_FLIGHT.value,),
            has_tof=True,
            device_path=device_path,
        )

    def evaluate(self, evidence: PadEvidence, timeout_ms: int = 2500) -> PadResult:
        raise RuntimeError("unexpected driver fault")


def _probe_2d_ir(_path: str) -> dict[str, str]:
    return {
        "node": "/dev/video2",
        "usb_id": "04f2:b6f0",
        "interface": "02",
        "pixel_format": "GREY",
        "resolution": "640/360",
    }


def _probe_depth_z16(_path: str) -> dict[str, str]:
    return {
        "node": "/dev/video4",
        "usb_id": "8086:0b07",
        "interface": "00",
        "pixel_format": "Z16",
        "resolution": "640/360",
    }


class PadProviderTests(unittest.TestCase):
    def test_dynabook_2d_ir_provider_reports_unsupported_and_denies(self):
        provider = Dynabook2DIRProvider(probe_fn=_probe_2d_ir)
        cap = provider.discover("/dev/video2")
        self.assertFalse(cap.hardware_supported)
        self.assertFalse(cap.validated)
        self.assertFalse(cap.has_depth_stream)
        self.assertFalse(cap.has_hardware_attestation)
        self.assertEqual(cap.usb_id, "04f2:b6f0")
        self.assertEqual(cap.pixel_format, "GREY")
        self.assertIn(PadModality.IR_2D_ONLY.value, cap.modalities)

        ev = PadEvidence(
            device_path="/dev/video2",
            timestamp_ns=time.monotonic_ns(),
            ir_frames=[np.full((360, 640), 40, dtype=np.uint8)],
            metadata={"source": "hardware"},
        )
        res = evaluate_pad("/dev/video2", evidence=ev, providers=[provider])
        self.assertEqual(res.decision, PadDecision.UNAVAILABLE)
        self.assertEqual(res.reason, "PAD_UNAVAILABLE")
        self.assertFalse(res.allow_auth)

    def test_unverified_provider_pass_is_coerced_to_deny(self):
        ev = PadEvidence(
            device_path="/dev/video4",
            timestamp_ns=time.monotonic_ns(),
            ir_frames=[np.full((360, 640), 40, dtype=np.uint8)],
            metadata={"source": "hardware"},
        )
        res = evaluate_pad("/dev/video4", evidence=ev, providers=[_MockUnverifiedPassProvider()])
        self.assertEqual(res.decision, PadDecision.UNAVAILABLE)
        self.assertEqual(res.reason, "UNVERIFIED_PROVIDER")
        self.assertFalse(res.allow_auth)

    def test_validate_pad_result_enforces_invariants(self):
        ok, reason = validate_pad_result(
            PadResult(decision=PadDecision.PASS, reason="PAD_PASS", provider_name="x", validated=False)
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "UNVERIFIED_PROVIDER")

        ok2, reason2 = validate_pad_result(
            PadResult(decision=PadDecision.PASS, reason="CUSTOM", provider_name="x", validated=True)
        )
        self.assertFalse(ok2)
        self.assertEqual(reason2, "INVALID_PASS_REASON")

        ok3, reason3 = validate_pad_result(
            PadResult(decision=PadDecision.PASS, reason="PAD_PASS", provider_name="x", validated=True)
        )
        self.assertTrue(ok3)
        self.assertEqual(reason3, "PAD_PASS")

    def test_evidence_validation_rejects_invalid_stale_and_nonfinite(self):
        now = time.monotonic_ns()
        self.assertEqual(validate_evidence(None), (False, "MISSING_EVIDENCE"))
        self.assertEqual(
            validate_evidence(PadEvidence(device_path="", timestamp_ns=now)),
            (False, "INVALID_DEVICE_PATH"),
        )
        self.assertEqual(
            validate_evidence(PadEvidence(device_path="/dev/video2", timestamp_ns=0)),
            (False, "INVALID_TIMESTAMP"),
        )
        self.assertEqual(
            validate_evidence(
                PadEvidence(device_path="/dev/video2", timestamp_ns=max(1, now - 10_000_000_000), metadata={"source": "hardware"}),
                now_ns=now,
            ),
            (False, "STALE_EVIDENCE"),
        )
        self.assertEqual(
            validate_evidence(
                PadEvidence(device_path="/dev/video2", timestamp_ns=now + 2_000_000_000, metadata={"source": "hardware"}),
                now_ns=now,
            ),
            (False, "FUTURE_EVIDENCE"),
        )
        self.assertEqual(
            validate_evidence(
                PadEvidence(
                    device_path="/dev/video2",
                    timestamp_ns=now,
                    ir_frames=[np.zeros((10, 10), dtype=np.uint8)],
                    metadata={"source": "hardware"},
                ),
                now_ns=now,
            ),
            (False, "ZERO_IR_FRAME"),
        )
        self.assertEqual(
            validate_evidence(
                PadEvidence(
                    device_path="/dev/video2",
                    timestamp_ns=now,
                    depth_frames=[np.full((10, 10), np.inf, dtype=np.float32)],
                    metadata={"source": "hardware"},
                ),
                now_ns=now,
            ),
            (False, "NONFINITE_DEPTH_FRAME"),
        )
        # Non-hardware source must be rejected (fail closed)
        self.assertEqual(
            validate_evidence(
                PadEvidence(device_path="/dev/video2", timestamp_ns=now, metadata={"source": "synthetic"}),
                now_ns=now,
            ),
            (False, "NON_HARDWARE_EVIDENCE"),
        )

    def test_timeout_and_exception_handling_and_security_logging(self):
        ev = PadEvidence(
            device_path="/dev/video4",
            timestamp_ns=time.monotonic_ns(),
            ir_frames=[np.full((16, 16), 30, dtype=np.uint8)],
            metadata={"source": "hardware"},
        )
        with self.assertLogs("facelock.pad", level="INFO") as cm:
            # Use isolated replay caches so cases don't interfere.
            res_invalid_to = evaluate_pad("/dev/video4", evidence=ev, timeout_ms=5, replay_cache=None)
            self.assertEqual(res_invalid_to.reason, "INVALID_TIMEOUT")
            self.assertFalse(res_invalid_to.allow_auth)

            res_to = evaluate_pad("/dev/video4", evidence=ev, providers=[_MockTimeoutProvider()], replay_cache=None)
            self.assertEqual(res_to.decision, PadDecision.FAIL)
            self.assertEqual(res_to.reason, "TIMEOUT")
            self.assertFalse(res_to.allow_auth)

            res_err = evaluate_pad("/dev/video4", evidence=ev, providers=[_MockCrashProvider()], replay_cache=None)
            self.assertEqual(res_err.decision, PadDecision.UNAVAILABLE)
            self.assertEqual(res_err.reason, "PROVIDER_ERROR")
            self.assertFalse(res_err.allow_auth)

        joined = "\n".join(cm.output)
        self.assertIn("INVALID_TIMEOUT", joined)
        self.assertIn("TIMEOUT", joined)
        self.assertIn("PROVIDER_ERROR", joined)

    def test_provider_discovery_and_selection(self):
        providers = [
            DepthGeometryPadProvider(trust_registry={}, probe_fn=_probe_2d_ir),
            Dynabook2DIRProvider(probe_fn=_probe_2d_ir),
        ]
        caps = discover_pad_providers("/dev/video2", providers=providers)
        self.assertEqual(len(caps), 2)
        self.assertFalse(any(c.validated for c in caps))

        selected, sel_cap = select_pad_provider("/dev/video2", providers=providers)
        self.assertIsNotNone(selected)
        self.assertFalse(sel_cap.validated)

    def test_security_policy_and_worker_integration(self):
        fake_pass = PadResult(
            decision=PadDecision.PASS,
            reason="PAD_PASS",
            provider_name="test",
            validated=True,
        )
        self.assertEqual(face_auth_decision(attestation=object(), pad_result=fake_pass), "DENY")

        worker = pathlib.Path(__file__).resolve().parent.parent / "auth" / "facelock_verify_worker.py"
        if pathlib.Path("/dev/video2").exists():
            proc = subprocess.run(
                [
                    sys.executable,
                    str(worker),
                    "--uid",
                    "1000",
                    "--template",
                    "/nonexistent",
                    "--model-dir",
                    "/nonexistent",
                    "--camera",
                    "/dev/video2",
                    "--require-pad",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.strip(), "DENY PAD_UNAVAILABLE")

    def test_cli_pad_check_json(self):
        from facelock import cli
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with mock.patch("facelock.pad._probe_v4l2_device", side_effect=_probe_2d_ir):
            with redirect_stdout(buf):
                cli.main(["pad-check", "--device", "/dev/video2", "--json"])
        data = json.loads(buf.getvalue())
        self.assertEqual(data["evaluation"]["decision"], "UNAVAILABLE")
        self.assertEqual(data["evaluation"]["reason"], "PAD_UNAVAILABLE")
        self.assertFalse(data["evaluation"]["allow_auth"])


class PadEvaluationFrameworkTests(unittest.TestCase):
    def test_synthetic_attack_suite_on_dynabook_2d_ir_fails_closed(self):
        cases = build_synthetic_attack_suite("/dev/video2")
        provider = Dynabook2DIRProvider(probe_fn=_probe_2d_ir)
        report = run_pad_evaluation(cases, providers=[provider], device_path="/dev/video2")

        self.assertEqual(report.dataset_origin, DatasetOrigin.SYNTHETIC)
        self.assertEqual(report.total_cases, len(cases))
        self.assertEqual(report.false_accepts, 0)
        self.assertEqual(report.far, 0.0)
        # All bona fide cases are also rejected on 2D IR because PAD is unavailable
        self.assertEqual(report.frr, 1.0)
        self.assertEqual(report.per_attack[AttackType.PRINTED_PHOTO.value]["allow"], 0)
        self.assertEqual(report.per_attack[AttackType.PHONE_REPLAY.value]["allow"], 0)
        self.assertEqual(report.per_attack[AttackType.VIDEO_REPLAY.value]["allow"], 0)

    def test_synthetic_attack_suite_on_calibrated_depth_provider(self):
        # Algorithm-only evaluation: measures geometry classifier on synthetic data.
        # This MUST NOT authorize authentication (auth_allows == 0).
        cases = build_synthetic_attack_suite("/dev/video4")
        depth_provider = DepthGeometryPadProvider(trust_registry={}, probe_fn=_probe_depth_z16)
        report = run_pad_evaluation(
            cases, providers=[depth_provider], device_path="/dev/video4", algorithm_eval_only=True
        )

        self.assertEqual(report.dataset_origin, DatasetOrigin.SYNTHETIC)
        self.assertEqual(report.auth_allows, 0)  # synthetic must never authorize auth
        self.assertEqual(report.false_accepts, 0)
        self.assertEqual(report.far, 0.0)
        self.assertEqual(report.false_rejects, 0)
        self.assertEqual(report.frr, 0.0)
        self.assertEqual(report.per_attack[AttackType.PRINTED_PHOTO.value]["deny"], 1)
        self.assertEqual(report.per_attack[AttackType.PHONE_REPLAY.value]["deny"], 1)
        self.assertEqual(report.per_attack[AttackType.MONITOR_REPLAY.value]["deny"], 1)
        self.assertEqual(report.per_attack[AttackType.VIDEO_REPLAY.value]["deny"], 1)
        self.assertEqual(report.per_attack[AttackType.STALE_EVIDENCE.value]["deny"], 1)
        self.assertEqual(report.per_attack[AttackType.FORGED_EVIDENCE.value]["deny"], 1)


if __name__ == "__main__":
    unittest.main()
