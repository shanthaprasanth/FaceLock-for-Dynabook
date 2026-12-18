# FaceLock-for-Dynabook — Project Status

Date: 2026-12-18
Host: Toshiba Dynabook Portégé X40-J (CachyOS / Arch Linux, Hyprland, hyprlock, IR `/dev/video2` `04f2:b6f0` interface `02` `GREY` 640x360)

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
- `auth/pam_facelock.c` -> `auth/pam_facelock.so`: native C PAM module, reads root-owned `/etc/facelock/auth.conf`, checks `enabled=true`, validates `PAM_USER` via `getpwnam_r` (`uid >= min_uid`, valid shell), verifies `SO_PEERCRED` (`uid == 0, gid == 0` as root), enforces monotonic deadline, requires `FL_RESULT_ALLOW` + `FL_PAD_PASS` + `FL_REASON_OK` + matching nonce. Never installed or enabled automatically.
- `auth/facelock-authd.c` -> `auth/facelock-authd`: privileged authentication helper daemon, enforces `SO_PEERCRED`, 256-entry 60 s monotonic anti-replay cache, per-UID rate limiting, template & model SHA-256 verification, clean `execve` + `waitpid`/timeout kill of verifier worker, fail-closed `FL_RESULT_DENY`.
- `auth/facelock_verify_worker.py`: isolated verification worker (checks `04f2:b6f0` `GREY` 640x360 identity, root `camera.lock`, fresh frames, YuNet+SFace `>= 0.70` x5).
- `auth/Makefile`, `auth/auth.conf.example`, `auth/models.sha256`, `auth/facelock-auth.service`, `auth/pam_facelock.example`.

### PAD & Greeter Documentation
- `PAD_ANALYSIS.md`: verified `/dev/video2` is 2D `GREY` with standard `UVCH` metadata (`/dev/video3`) and no depth/ToF/hardware liveness. Documented risks across photo, screen, video, mask, lookalike, sensor injection, and camera substitution attacks. Face authentication stays **disabled by default** (`enabled = false`, `require_pad = true`).
- `GREETER_INTEGRATION.md`: documented future PAM-layer integration design for Noctalia Greeter (`greetd`), GDM, and SDDM (untested; disabled by default).

---

## 2. Verification Results (Post-Final-Edit)

- `./tests/run_all.sh`: **PASSED**
  - `test_aegis_ir_engine`: **12 tests OK**
  - `tests/` (`unittest discover -s tests -v`): **62 tests OK** (covering state transitions, other-person rejection, camera discovery/identity/`reopen()`/lease release, lease contention, headless enrollment, service failures & bounded processing-error exit, lock lifecycle & `SIGTERM` cleanup, preservation, fail-closed security, sandboxed install/uninstall round-trip, C protocol, `SO_PEERCRED`, replay attacks, rate limits, UID validation, permissions/SHA-256 tamper, timeouts, forged response nonces, and real C PAM return codes via `test_pam_harness`)
  - `make -C auth clean && make -C auth all test` (`-std=c11 -Wall -Wextra -Werror -pedantic`): **0 warnings, `test_protocol` passed**
  - `sh -n` on `bin/facelock`, `bin/facelock-lock`, `install.sh`, `uninstall.sh`, `update.sh`: **OK**
- `./bin/facelock camera-check` & `./bin/facelock diag` & `auth/check_ir_device.py` & live `/dev/video2` capture:
  - `/dev/video2` (`Web Camera - HD: Face Authentic`, `GREY 640x360`, `04f2:b6f0`, `if=02`, `serial=0001`) selected first (`score=32`, `ir_likely=true`).
  - `/dev/video0` (`YUYV 640x480`, `if=00`) properly marked `ir_likely=false` (`score=-3`).
  - Live 10-frame capture on `/dev/video2` via `CameraManager(2)`: `(360, 640, 3)` `uint8`, `0.999s` elapsed, alternating IR pulse means (`~17.06–17.11` dark / `~34.95–39.36` bright), non-zero frame diffs (`17.8–22.3`), clean lease release & re-acquisition.
  - `auth/facelock_verify_worker.py --require-pad` on `/dev/video2`: returned `DENY PAD_UNAVAILABLE` (exit `1`).
  - `/etc/pam.d/hyprlock` and `/etc/pam.d/greetd` remain untouched; fingerprint (`pam_fprintd.so`) and password fallback intact.

---

## 3. Remaining Out-of-Scope / Manual Root Steps (Requires Explicit Approval + PAD Validation)

1. Face authentication remains **disabled** (`FACE_AUTH_ENABLED = False`, `auth.conf.example` has `enabled = false`, `require_pad = true`).
2. Do **not** install `pam_facelock.so` or edit `/etc/pam.d/*` until either validated PAD hardware/algorithm is integrated and independently security-tested, or the user explicitly accepts the 2D IR spoofing risk.
3. Live `hyprlock` / `greetd` PAM transaction testing requires root installation and `pamtester` (not run automatically to avoid modifying system PAM state).
