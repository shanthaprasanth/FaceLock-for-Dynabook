"""Diagnostics for experimental PAD (non-privileged, no auth)."""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from .types import FrameObservation
from .fusion import evaluate_experimental_pad


def _probe_v4l2_safe(device_path: str) -> dict[str, str]:
    try:
        from ..pad import _probe_v4l2_device as p
        return p(device_path)
    except Exception:
        return {"node": device_path, "usb_id": "", "pixel_format": "", "resolution": ""}


def collect_experimental_diagnostics(device_path: str = "/dev/video2") -> dict[str, Any]:
    info = _probe_v4l2_safe(device_path)
    caps = {
        "device_path": device_path,
        "node": info.get("node", ""),
        "usb_id": info.get("usb_id", ""),
        "pixel_format": info.get("pixel_format", ""),
        "resolution": info.get("resolution", ""),
        "is_2d_grey_ir": info.get("pixel_format", "") in ("GREY", "Y8"),
        "hardware_pad_validated": False,
        "experimental_pad_available": True,
    }
    now = time.monotonic_ns()
    obs = []
    for i in range(6):
        frame = np.full((120, 160), 40 + (i % 2) * 12, dtype=np.uint8)
        # Keep a realistic face box (>= MIN_FACE_BOX_PX) and landmarks inside it.
        x = 45 + (i % 2)
        y = 20 + (i % 2)
        bw, bh = 60, 72
        frame[y:y+bh, x:x+bw] = 120 + ((np.arange(bw)[None, :] * 3 + np.arange(bh)[:, None] * 2 + i * 7) % 17)
        lm = np.array([
            [x + 18, y + 24],
            [x + 42, y + 24],
            [x + 30 + (i % 3) - 1, y + 40],
            [x + 22, y + 56],
            [x + 38, y + 56],
        ], dtype=np.float32)
        obs.append(FrameObservation(timestamp_ns=now + i * 100_000_000, frame_index=i, gray=frame,
                                    face_box=(x, y, bw, bh),
                                    landmarks=lm,
                                    frame_mean=float(np.mean(frame)), frame_std=float(np.std(frame)), source="synthetic"))
    res = evaluate_experimental_pad(obs, now_ns=now + 700_000_000)
    caps["synthetic_self_check"] = res.to_dict()
    caps["limitations"] = [
        "2D IR only; no depth/stereo/ToF/structured-light attestation",
        "Experimental software signals can be bypassed by adaptive attacks",
        "No real-world FAR/FRR measured by this diagnostics command",
        "Result does not authorize authentication",
    ]
    return caps
