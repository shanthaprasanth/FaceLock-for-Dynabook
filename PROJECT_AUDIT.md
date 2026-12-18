# FaceLock-for-Dynabook — Repository Audit

Date: 2026-12-18
Target host: Toshiba Dynabook Portégé X40-J, CachyOS/Arch Linux, Hyprland, hyprlock, Noctalia Greeter, IR camera `/dev/video2` (`04f2:b6f0`, serial `0001`, interface `02`, `640x360` `GREY` @ 15 FPS).
Baseline test run (`/home/shan/aegis-face-env/bin/python -m unittest discover -s tests -v`): **34 tests passed**.

---

## 1. Repository Inventory

| Area | Files | Role |
|---|---|---|
| Core package | `facelock/__init__.py`, `paths.py`, `camera.py`, `state.py`, `status.py`, `engine.py`, `enroll.py`, `cli.py`, `security.py` | Recognition engine, camera lease/discovery, enrollment, CLI, status JSON, fail-closed policy |
| Executables | `bin/facelock`, `bin/facelock-lock`, `bin/facelock-enroll`, `bin/facelock-status`, `bin/facelock-camera-check`, `lock-launcher.sh` | Wrappers, lock lifecycle script, legacy shim |
| Auth scaffolding | `auth/facelock_protocol.h`, `auth/facelock_protocol.c`, `auth/pam_facelock.c`, `auth/test_protocol.c`, `auth/check_ir_device.py` | Fixed binary protocol prototype, `PAM_IGNORE` stub, IR USB identity check; prebuilt `.o`/`.so`/binary with no `Makefile` |
| Service & desktop | `services/facelock-ir.service`, `applications/facelock.desktop` | User systemd unit (manual/non-enabled), desktop entry |
| Installer scripts | `install.sh`, `uninstall.sh`, `update.sh` | Local user install/uninstall/update |
| Models | `models/face_detection_yunet_2023mar.onnx`, `models/face_recognition_sface_2021dec.onnx` | YuNet & SFace ONNX weights |
| Legacy scripts | `aegis_detector.py`, `aegis_engine.py`, `aegis_ir_engine.py`, `aegis_status.py`, `enroll.py`, `enroll_ir.py`, `recognize.py`, `recognize_ir.py`, `test_aegis_ir_engine.py` | Earlier prototypes & legacy state tests; backup `.bak*`/`.prefacelock*` files |
| Tests | `tests/test_*.py`, `tests/run_all.sh` | 34 FaceLock tests + 12 legacy tests |
| Docs | `README.md`, `DEV_PLAN.md`, `SECURITY.md`, `SECURITY_AUTH_DESIGN.md`, `GREETER_INTEGRATION.md`, `IMPLEMENTATION_REPORT.md` | Plans, threat model, greeter matrix |

---

## 2. Bugs & Defects Identified

### 2.1 Camera Discovery & Lifecycle (`facelock/camera.py`, `facelock/engine.py`, `facelock/cli.py`)
1. **`_v4l2_info()` never retrieves pixel format**: Runs `v4l2-ctl --device /dev/videoX --info` and parses `"Pixel Format"`, which `--info` never outputs (`--all` or `--get-fmt-video` is required). Consequently `info["pixel_format"]` is always `""` and `GREY` IR scoring never fires.
2. **Metadata video nodes not filtered**: `/dev/video1` and `/dev/video3` (`UVCH` Metadata Capture) are opened with `cv2.VideoCapture` during `detect_cameras()` even though their `Device Caps` lack `Video Capture`.
3. **No USB/hardware identity verification in `CameraManager`**: `CameraManager` opens `/dev/video{index}` without checking vendor/product/serial/interface (`04f2:b6f0`, `0001`, interface `02`) or `prefer_ir`, risking RGB or wrong-device capture if `/dev/video*` indices shift.
4. **No disconnect/recovery handling**: A single `CameraUnavailable` read failure in `engine.py` keeps the loop sleeping 50 ms forever writing `CAMERA_ERROR` without cleanly attempting bounded reopen or exiting cleanly on persistent device loss.
5. **Unused `--max-index` CLI option**: `facelock/cli.py` parses `--max-index` on `camera-check-json` but calls `detect_cameras()` without forwarding `max_index=args.max_index`.

### 2.2 Lock-Screen Wrapper (`bin/facelock-lock`)
6. **Unsafe `rm -f` on active `flock` lockfile**: `cleanup()` deletes `$HOME/.local/share/facelock/camera.lock` (also ignoring `FACELOCK_DATA_DIR`), which breaks `flock` mutual exclusion if another process opens a new inode at that path.
7. **Overbroad `pkill -f "facelock.cli engine"`**: Can match unrelated processes/shells containing that substring and ignores user UID scoping; `pgrep -x hyprlock` is also not UID-scoped.
8. **Blind `sleep 0.8` startup wait**: Does not verify the launched engine survived startup or became ready, and leaves dead `WAS_ACTIVE` variable in place.

### 2.3 Paths, Status, Enrollment (`facelock/paths.py`, `facelock/status.py`, `facelock/enroll.py`)
9. **`paths.ensure_dirs()` touches real `$HOME` during tests**: `test_preservation.py` patches `DATA_DIR` but not `CONFIG_DIR`/`BIN_DIR`, causing `ensure_dirs()` to attempt writing `~/.config/facelock` (fails in read-only sandbox).
10. **Enrollment lacks atomic write & headless fallback**: `facelock/enroll.py` writes directly to `ENROLLMENT` (non-atomic) and crashes if `DISPLAY`/`WAYLAND_DISPLAY` is absent without a headless option.
11. **`status.py` dead parameters & colliding temp filename**: `display_line(..., watch=False, interval=0.5)` ignores `watch` and `interval`; `_atomic_write` uses fixed `f"{path}.tmp"` rather than PID-unique/temp-file atomic replacement.

### 2.4 Installer, Uninstaller, Updater (`install.sh`, `uninstall.sh`, `update.sh`, `applications/facelock.desktop`)
12. **`install.sh` ignores `OS_RELEASE_FILE` override**: Line 9 defines `OS_RELEASE_FILE`, but `detect_distro()` reads `/etc/os-release` directly.
13. **`install.sh` enables `facelock-ir.service` despite no `[Install]` section**: `services/facelock-ir.service` intentionally omits `[Install]` so the camera stays off outside lock sessions, yet `install.sh` calls `systemctl --user enable` and prompts to start it persistently.
14. **`install.sh` and `uninstall.sh` omit `facelock-lock`**: `install_bins()` and `remove_bins()` manage `facelock`, `facelock-status`, `facelock-enroll`, `facelock-camera-check`, missing `facelock-lock`.
15. **`install.sh` skips `~/aegis-face-env` auto-detection** (unlike `bin/facelock` and `bin/facelock-lock`).
16. **Misleading help/behavior mismatches**: `uninstall.sh --help` claims `.facelock-bak-*` restoration while actually stripping managed blocks; `update.sh --help` claims `--force` is forwarded to `install.sh` while code explicitly blocks forwarding it; `update.sh` hardcodes `facelock/*.py` file list instead of compiling all `.py` files in `facelock/`.
17. **Repo `applications/facelock.desktop` hardcodes `/home/shan/...`**: Should be treated as template or use relative/placeholder guidance while `install.sh` generates user desktop entry.

### 2.5 Authentication & Security Gaps (`auth/`, `facelock/security.py`)
18. **No `Makefile` or clean build for `auth/`**: Prebuilt `.o`, `.so`, `test_protocol` exist without build automation or strict warning flags (`-Wall -Wextra -Werror -pedantic`).
19. **PAM module is a no-op (`PAM_IGNORE`)**: `auth/pam_facelock.c` does not read root-owned config, resolve/validate `PAM_USER`, generate cryptographic nonces, connect over `AF_UNIX`, verify `SO_PEERCRED`, or enforce timeouts.
20. **No privileged root authentication helper (`facelock-authd`)**: No daemon exists to accept `SO_PEERCRED`-verified root requests, enforce anti-replay/rate-limiting, verify model SHA-256 hashes and USB IR camera identity, load root-owned templates, capture fresh IR frames, run YuNet/SFace + PAD checks, and fail closed.
21. **Protocol header (`auth/facelock_protocol.h`) incomplete**: Lacks magic bytes, request/response error codes, PAD status fields, explicit deadline/timestamp fields, and length/framing validation helpers.
22. **No PAD / liveness protection**: Pulsed 2D IR `GREY` camera has no hardware depth or structured-light stream (`/dev/video2` is 2D `GREY`, `/dev/video3` is standard `UVCH` payload metadata). Face authentication must remain **disabled by default** (`enabled = false`, `FACE_AUTH_ENABLED = False`) and documented honestly.

### 2.6 Duplicate / Unused Code & Test Gaps
23. **Duplicate engine code**: `aegis_ir_engine.py` duplicates `facelock/state.py` + `facelock/engine.py` (kept only for legacy `test_aegis_ir_engine.py` compatibility).
2.4 **Missing test coverage**: No tests for `facelock.cli`, `facelock.status`, `facelock.enroll`, camera identity/metadata filtering, C protocol edge cases, PAM client + privileged helper IPC (`SO_PEERCRED`, nonce, replay, UID check, timeouts, invalid frames, camera failure, PAM return codes), or `facelock-lock` process cleanup/multi-display behavior.
