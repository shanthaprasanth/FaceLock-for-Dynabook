# FaceLock-for-Dynabook — Project Status

Date: 2026-12-21
Host: Toshiba Dynabook Portégé X40-J (CachyOS / Arch Linux, Hyprland, hyprlock, IR `/dev/video2` `04f2:b6f0` interface `02` `GREY` 640x360)

---

## 0. Latest Integration & Debug Pass (2026-12-21)

- Fixed the experimental diagnostic self-check root cause: the fixture used a
  `20x30` face box while `MIN_FACE_BOX_PX = 40`. The fixture now uses a realistic
  `60x72` face box with in-frame landmarks and non-flat texture; `facelock
  pad-check --json --experimental` no longer reports `INSUFFICIENT_DATA /
  FACE_BOX_TOO_SMALL`. The minimum was NOT lowered.
- Added `facelock/experimental_pad/capture.py`: bounded real-IR camera adapter
  that creates `FrameObservation` objects from genuine frames, preserves frame
  dimensions, attaches monotonic timestamps/frame indices, computes frame
  mean/std, extracts YuNet 5-point landmarks when available, and honestly
  reports missing faces/landmarks/detector errors. No synthetic frames or crops
  are used in this path.
- Added `facelock pad-evaluate --json --camera` (with `--device`, `--frames`,
  `--seconds`) for real-camera experimental evaluation. It reports device path,
  pixel format, resolution, observed FPS, capture/valid/invalid counts, face
  detections, frame drops, capture errors, camera init/processing time, missing
  signals, and an `authenticates: false` experimental decision.
- Hardened challenge handling: plans carry creation time; verification rejects
  expired plans, nonce replay, malformed observation types and out-of-order or
  incomplete sequences. A caller-supplied Boolean can never complete a challenge.
- Tightened observation validation: bounding boxes and landmarks must be inside
  the actual frame; partially clipped/out-of-range coordinates are rejected.
- Strengthened conservative fusion: invalid input, hard-fail signals, missing
  strong signals, and challenge failures are distinguishable from experimental
  PASS. Missing signals are reported in result details.
- Real-camera evidence (2026-12-21, `/dev/video2`, GREY 640x360): 10/10 valid
  observations, 5 face detections, 0 invalid frames, 0 frame drops, 0 capture
  errors, ~9.3 FPS observed in this short run, camera init ~170 ms, processing
  ~219 ms total across 10 frames, clean release/no residual process. Decision:
  `EXPERIMENTAL_PAD_PASS`, `authenticates=false`. This is NOT proof of liveness
  and NOT authentication evidence.
- Full test suite: **95 Python tests OK** (system Python without OpenCV and
  project venv with OpenCV 5.1.0), legacy 12 tests OK, C build/protocol OK,
  shell syntax OK. Defaults do not require camera access.

---

## 0b. Persistence, Lifecycle and PAM Fail-Closed Hardening (2026-12-21)

Additional hardening after the deny-only release pass. No authentication path
was enabled and no PAM configuration was modified.

### Enrollment persistence (`facelock/enroll.py`)
- New enrollments are written to a uniquely named temporary file in the
  destination directory with mode 0600 from creation, fsynced, then atomically
  renamed with `os.replace()`; the directory is fsynced best-effort.
- An exclusive `flock` on `.enroll.lock` serializes enrollment for the whole
  operation; a second enrollment fails closed with `EnrollmentBusy` instead of
  replacing the first enrollment. `flock` is released on process exit.
- Destination symlinks are replaced, not followed; predictable legacy temp
  names are no longer used or followed. Save failures leave any existing
  enrollment byte-for-byte intact and remove temporary files.
- Embeddings must be 1-D, exactly 128 floats, finite, and nonzero-norm. The
  enrollment loader uses `allow_pickle=False`, rejects wrong-length/corrupt/
  non-finite files, and normalizes on load.
- `facelock/engine.py` rejects wrong-dimension/non-finite face features and
  corrupted enrollments instead of propagating NaNs into similarity math.

### Status files (`facelock/status.py`)
- Status and legacy-status writes use unpredictable 0600 temporary files in
  the destination directory and atomic rename; temp files are cleaned on
  failure. A legacy-write failure no longer kills the engine; the canonical
  status remains current (one-time warning on stderr).

### Camera lifecycle (`facelock/camera.py`, `facelock/engine.py`)
- The camera lease is created with 0600, refuses symlink leases
  (`O_NOFOLLOW`), and is re-checked on reopen.
- If the opened camera is the known Dynabook target (`04f2:b6f0` interface
  `02`), reopen verifies VID/PID/interface/serial and refuses to reuse the
  device node if it now refers to different hardware. Metadata-unavailable
  reopen is allowed (cannot prove substitution) but the original target was
  verified at open.
- A camera identity change raises `CameraIdentityChanged`; the engine stops
  immediately (no repeated reopen retries) and leaves a CAMERA_ERROR status
  before STOPPED.

### PAM fail-closed (`auth/pam_facelock.c`)
- When `enabled = true` and the privileged helper socket is missing or
  unreachable, `pam_sm_authenticate()` now returns `PAM_AUTH_ERR`. Previously
  it returned `PAM_IGNORE`, which could allow an all-ignored PAM stack to
  succeed. When `enabled = false`, the module still abstains with
  `PAM_IGNORE`, which is the intended "not configured" behavior.
- Regression tests cover enabled-missing-socket (AUTH_ERR) and
  disabled-missing-socket (IGNORE).

### Verification
- `./tests/run_all.sh`: 12 legacy tests + **139 FaceLock tests** OK; clean
  strict C build (`-std=c11 -Wall -Wextra -Werror -pedantic`) and protocol
  tests pass; shell syntax OK.
- Bounded live `/dev/video2` smoke: 6/6 GREY frames, ~9.9 FPS, clean lease
  release. No enrollment file was modified by testing.

---

## 1. Completed Work

### Repository Audit & Bug Fixes
- Audited full codebase (`PROJECT_AUDIT.md`).
- Fixed `facelock/camera.py`:
  - `_v4l2_info()` now uses `v4l2-ctl --all` so `GREY` pixel format and `Device Caps` (`Video Capture` vs `Metadata Capture`) are accurately detected.
  - Metadata video nodes (`/dev/video1`, `/dev/video3`) are excluded from camera candidates.
  - Fixed `YUYV` scoring bug so `/dev/video0` (RGB `YUYV`) is no longer marked `ir_likely=True`.
  - Added USB identity discovery (`vendor_id`, `product_id`, `serial`, `interface`), `verify_camera_identity()` (failing closed if `require_ir_format=True` and `pixel_format` is missing), `CAP_PROP_BUFFERSIZE = 1` for frame freshness, `CameraManager.reopen()`, and guaranteed `CameraLease` release in `close()`.
- Fixed `facelock/engine.py`: model/enrollment validation, bounded camera disconnect/reopen recovery, bounded `MAX_CONSECUTIVE_PROCESSING_ERRORS = 100` exit in daemon mode, `SIGHUP` handling.
- Fixed `facelock/enroll.py`: atomic `.npz` enrollment write (`0600`), non-overwrite guard, and `--headless` mode when no display is attached.
- Fixed `facelock/paths.py` and `facelock/status.py`: scoped directory creation during migration, PID-unique atomic temp status files, removed unused `display_line` parameters.
- Fixed `facelock/cli.py`: forwarded `--max-index`, added `--headless` to `enroll`, added `facelock diag` JSON diagnostic command.
- Fixed `bin/facelock-lock`: stopped unlinking `camera.lock` (preserves `flock` inode), replaced broad `pkill -f` with PID-file tracking, UID-scoped `pgrep`, clean `TERM`/`KILL` cleanup on exit/signals, never restarts background camera service.
- Fixed `install.sh`, `uninstall.sh`, `update.sh`: honored `FACELOCK_OS_RELEASE`, added `facelock-lock` symlink install/uninstall, avoided `sudo pacman` prompt when `FACELOCK_PYTHON`/`aegis-face-env` already provides `cv2`+`numpy`, stopped enabling `facelock-ir.service` persistently, backed up existing `config.toml` on `--force`, fixed `update.sh` dynamic `py_compile`.

### Native C Authentication Architecture (`auth/`)
- `auth/facelock_protocol.h` & `auth/facelock_protocol.c`: fixed binary structs (`FLK1`, v1, `<= 128` bytes), constant-time 256-bit nonce comparison, `getrandom(2)` nonces, `poll()`-bounded exact socket I/O, config/permission validator (`lstat`, non-symlink, no group/world write), pure C SHA-256 + manifest checker.
- `auth/pam_facelock.c` -> `auth/pam_facelock.so`: native C PAM prototype, reads root-owned `/etc/facelock/auth.conf`, checks `enabled=true`, validates `PAM_USER` via `getpwnam_r` (`uid >= min_uid`, valid shell), verifies `SO_PEERCRED`, enforces a monotonic deadline and matching nonce. The release protocol is deny-only: no result can produce `PAM_SUCCESS`, and `FL_PAD_PASS` is rejected as unauthenticated evidence. Never installed or enabled automatically.
- `auth/facelock-authd.c` -> `auth/facelock-authd`: privileged authentication helper daemon, enforces `SO_PEERCRED`, 256-entry 60 s monotonic anti-replay cache, per-UID rate limiting, template & model SHA-256 verification, clean `execve` + `waitpid`/timeout kill of verifier worker, fail-closed `FL_RESULT_DENY`.
- `auth/facelock_verify_worker.py`: isolated verification worker (checks `04f2:b6f0` `GREY` 640x360 identity, root `camera.lock`, fresh frames, YuNet+SFace `>= 0.70` x5).
- `auth/Makefile`, `auth/auth.conf.example`, `auth/models.sha256`, `auth/facelock-auth.service`, `auth/pam_facelock.example`.

### Phase 13 PAD Architecture, Evaluation & Hardware Investigation
- `facelock/pad.py`: full PAD provider architecture (`PadProvider`, `Dynabook2DIRProvider`, `DepthGeometryPadProvider`), provider discovery (`discover_pad_providers`, `select_pad_provider`), frame/evidence validation (`validate_evidence`), fail-closed result validation (`validate_pad_result`), timeout/exception handling (`evaluate_pad`), and structured `facelock.pad` security logging.
- `facelock/pad_eval.py`: reproducible PAD attack evaluation framework separating `SYNTHETIC` from `PHYSICAL` datasets (`AttackType`, `run_pad_evaluation`, `build_synthetic_attack_suite`) with zero fabricated physical metrics.
- Integrated into `auth/facelock_verify_worker.py` (`check_hardware_pad` via `facelock.pad`) and `facelock/cli.py` (`facelock pad-check --json` and `facelock diag`). `facelock/security.py` ignores all caller-supplied PAD results and always returns `DENY`.
- `PAD_ANALYSIS.md`: exhaustive hardware & USB/UVC descriptor analysis (`04f2:b6f0` interface `02` `GREY` 640x360), 8-approach PAD evaluation matrix, external Linux PAD hardware research (RealSense ID F455, D435/D415, Orbbec Astra 2 / Femto Bolt, Luxonis OAK-D) with Indian pricing/availability, and explicit hardware blocker documentation.
- `tests/test_pad.py`: 10 unit/integration/attack-evaluation tests covering provider discovery, unverified-provider fail-closed coercion, evidence validation, timeouts, exceptions, security logging, CLI/worker integration, and synthetic attack evaluation.

---

## 2. Verification Results (Post-Final-Edit)

- `./tests/run_all.sh`: **PASSED**
  - `test_aegis_ir_engine`: **12 tests OK**
  - `tests/` (`unittest discover -s tests -v`): **112 tests OK at that point**
  (state, camera, lease, service, lock lifecycle, installer, security, CLI,
  repository hygiene, experimental PAD, PAD/attack evaluation, IPC, and C PAM
  harness tests); 139 after the 0b hardening pass.
  - `make -C auth clean && make -C auth all test` (`-std=c11 -Wall -Wextra -Werror -pedantic`): **0 warnings, `test_protocol` passed**
  - `sh -n` on `bin/facelock`, `bin/facelock-lock`, `install.sh`, `uninstall.sh`, `update.sh`: **OK**
- `./bin/facelock camera-check` & `./bin/facelock diag` & `auth/check_ir_device.py` & live `/dev/video2` capture:
  - `/dev/video2` (`Web Camera - HD: Face Authentic`, `GREY 640x360`, `04f2:b6f0`, `if=02`, `serial=0001`) selected first (`score=32`, `ir_likely=true`).
  - `/dev/video0` (`YUYV 640x480`, `if=00`) properly marked `ir_likely=false` (`score=-3`).
  - Live 10-frame capture on `/dev/video2` via `CameraManager(2)`: `(360, 640, 3)` `uint8`, `0.999s` elapsed, alternating IR pulse means (`~17.06–17.11` dark / `~34.95–39.36` bright), non-zero frame diffs (`17.8–22.3`), clean lease release & re-acquisition.
  - `auth/facelock_verify_worker.py --require-pad` on `/dev/video2`: returned `DENY PAD_UNAVAILABLE` (exit `1`).
  - `/etc/pam.d/hyprlock` and `/etc/pam.d/greetd` remain untouched; fingerprint (`pam_fprintd.so`) and password fallback intact.

### Final validation (2026-12-21)

- `make -C auth clean && make -C auth all test`: **0 warnings**, all five C targets rebuilt, `test_protocol` passed.
- `./tests/run_all.sh`: **PASSED** — 12 legacy tests + 139 Python tests (current; 112 before the 0b hardening pass) + C protocol + shell syntax.
- `./install.sh --dry-run --yes`, `./uninstall.sh --dry-run --yes`, `./update.sh --dry-run --yes`: **PASSED**; no privileged install or PAM change performed.
- `facelock camera-info --device /dev/video2 --json`: `04f2:b6f0`, interface `02`, `GREY`, `640x360`, `ir_likely=true`, metadata only (no camera open).
- `facelock camera-test --device /dev/video2 --frames 12 --seconds 2 --json`: 12/12 frames, `11.90 FPS`, init `238.772 ms`, read-wait `80.895 ms/frame`, `ok=true`, clean lease release.
- `facelock pad-evaluate --json --camera --device /dev/video2 --frames 8 --seconds 2`: 8/8 valid observations, 4 faces detected, init `169.410 ms`, read-wait `71.575 ms/frame`, processing `23.193 ms/frame`; experimental decision `EXPERIMENTAL_PAD_PASS / EXPERIMENTAL_SIGNALS_CONSISTENT` with `authenticates=false`; physical FAR/FRR `NOT_MEASURED`.
- No FaceLock/python camera process or `/dev/video2` holder remained after bounded tests.

---


## 2b. Experimental 2D-IR PAD (Software-only, Non-authenticating) — 2026-12-20

- Added `facelock/experimental_pad/` (EXPERIMENTAL): observation validation, randomized challenge planning/verification, temporal frozen-frame detection, 5-point-landmark motion/blink/pose proxies, optical-flow (OpenCV when available), IR intensity/texture stats, conservative fusion, diagnostics, synthetic evaluator, and synthetic benchmark.
- New CLI: `facelock pad-check --json --experimental` and `facelock pad-evaluate --json [--benchmark]`.
- Safety invariant preserved: experimental PAD result has `authenticates=False` and is never wired into PAM/daemon auth decisions; `FACE_AUTH_ENABLED=False`; C daemon still denies plain-text `ALLOW PAD_PASS`.
- Evidence quality: **EXPERIMENTAL**. Signals are weak 2D-IR heuristics (no depth/stereo/ToF/attestation). They may detect obvious static/repeated-frame cases in synthetic tests but cannot provide real-world anti-spoofing guarantees.
- Measured (synthetic/local): `pad-evaluate` synthetic cases pass/fail as expected for static/replay-like synthetic cases; benchmark ~81ms avg / ~87ms p95 per 8-frame 640x360 evaluation on this host (in-memory, excludes camera/model). Real physical FAR/FRR: **NOT MEASURED / BLOCKED** (no controlled physical attack capture performed in this session).

## 3. Remaining Out-of-Scope / Manual Root Steps (Requires Explicit Approval + PAD Validation)

1. Face authentication remains **disabled** (`FACE_AUTH_ENABLED = False`, `auth.conf.example` has `enabled = false`, `require_pad = true`).
2. Do **not** install `pam_facelock.so` or edit `/etc/pam.d/*` until either validated PAD hardware/algorithm is integrated and independently security-tested, or the user explicitly accepts the 2D IR spoofing risk.
3. Live `hyprlock` / `greetd` PAM transaction testing requires root installation and `pamtester` (not run automatically to avoid modifying system PAM state).
