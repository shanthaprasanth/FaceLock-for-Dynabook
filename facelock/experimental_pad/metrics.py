"""Performance metrics for experimental PAD (synthetic/local only)."""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from .types import FrameObservation
from .fusion import evaluate_experimental_pad


def benchmark_synthetic(iterations: int = 50) -> dict[str, Any]:
    now = time.monotonic_ns()
    obs = []
    for i in range(8):
        frame = np.full((360, 640), 35 + (i % 2) * 10, dtype=np.uint8)
        x = 260 + (i % 4)
        y = 120 + (i % 2)
        frame[y:y+120, x:x+100] = 130
        lm = np.array([[x+20,y+30],[x+80,y+30],[x+50+(i%3)-1,y+65],[x+30,y+95],[x+70,y+95]], dtype=np.float32)
        obs.append(FrameObservation(now + i*100_000_000, i, frame, (x,y,100,120), lm, 0.8, frame_mean=float(np.mean(frame)), frame_std=float(np.std(frame)), source="synthetic"))
    # warmup
    evaluate_experimental_pad(obs, now_ns=now + 900_000_000)
    times = []
    for _ in range(max(1, iterations)):
        t0 = time.perf_counter()
        evaluate_experimental_pad(obs, now_ns=now + 900_000_000)
        times.append((time.perf_counter() - t0) * 1000.0)
    arr = np.array(times, dtype=np.float32)
    return {
        "iterations": len(times),
        "frames_per_eval": len(obs),
        "frame_size": "640x360",
        "avg_ms": float(np.mean(arr)),
        "p95_ms": float(np.percentile(arr, 95)),
        "max_ms": float(np.max(arr)),
        "min_ms": float(np.min(arr)),
        "note": "Synthetic in-memory benchmark; excludes camera capture/model inference.",
    }
