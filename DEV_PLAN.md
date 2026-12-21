# FaceLock Development Plan

Official application name: **FaceLock**
Official project/repository name: **FaceLock-for-Dynabook**
Executable/service prefix: **facelock**

Development host: CachyOS / Arch Linux, Dynabook Portégé X40-J, Hyprland,
hyprlock 0.9.8, Noctalia Greeter 1.7.2 (greetd), IR camera `/dev/video2`.

The canonical project directory is `~/FaceLock-for-Dynabook` (the historical
development path was `/home/shan/aegis-face`). Legacy Aegis Face files,
enrollment data and ONNX models are preserved; migration copies them and never
moves or deletes them.

---

## Phase 1 — Rename the project (in place)

- Add `facelock` Python package with the canonical engine, camera lifecycle,
  status formatting, paths/migration and CLI entry points.
- Add `facelock` executables (`facelock`, `facelock-enroll`, `facelock-status`,
  `facelock-lock`, `facelock-camera-check`).
- Add `facelock-ir.service` using the `facelock` prefix. Keep the legacy
  `aegis-face-ir.service` unit file on disk but stop/disable it after the new
  service is verified, so only one process owns the camera.
- Migrate data by **copying** (never moving/deleting):
  `~/.local/share/aegis-face/face-ir.npz` -> `~/.local/share/facelock/face-ir.npz`.
  Legacy status files keep being written as a compatibility bridge for existing
  lock-screen config until that config is updated.
- Update user-facing strings in all Python files, README, desktop launcher,
  installer/uninstaller/updater messages and hyprlock status label.
- Keep legacy `aegis_*.py` scripts as compatibility shims that delegate to the
  new code; do not delete historical backups.

**Exit criteria:** `facelock-status` prints FaceLock labels; old enrollment still
loads; tests pass; only one camera-owning engine is active.

## Phase 2 — Universal installer

Create `install.sh`, `uninstall.sh`, `update.sh`, `README.md`.

- Detect distro via `/etc/os-release` (ID/ID_LIKE) and map to pacman, apt/dpkg,
  dnf/yum.
- Dependency check with explicit consent before installing; never install silently.
- Isolated venv at `~/.local/share/facelock/venv` by default.
- Install application files and models; skip/reuse existing enrollment.
- Camera enumeration using OpenCV/V4L2; rank IR candidates (GREY/Y8 formats,
  "IR"/"Face Authentic" names, 640x360) and let the user confirm the device;
  persist choice to `~/.config/facelock/config.toml`.
- Detect desktop environment / display manager; configure only supported
  integrations (hyprlock for Hyprland; generic status-file integrations
  elsewhere); do not touch GDM/SDDM/Noctalia auth stacks.
- Refuse to overwrite existing user config unless `--force` or explicit prompt.
- Updates preserve enrollment and venv; uninstall supports `--keep-data` and
  writes a rollback manifest.

**Exit criteria:** installer/uninstaller tests in a sandbox pass; no user config
or enrollment is destroyed in dry-run mode.

## Phase 3 — Engine

- Preserve threshold `0.70`, dark-frame filtering (`MIN_FRAME_MEAN=28`),
  monotonic identity grace (`IDENTITY_HOLD_SECONDS=1.5`), and states
  `IDENTITY_MATCH`, `UNKNOWN`, `VERIFYING`, `NO_FACE`.
- Add `CameraManager`: open/close/health-check with a non-blocking `flock`
  camera lease at `~/.local/share/facelock/camera.lock`; signal-safe release.
- Guarantee single ownership: engine, enrollment and lock-session all take the
  same lease. Lock-launcher stops the service before starting a lock-session
  engine.

**Exit criteria:** state tests, other-person rejection tests, camera
startup/shutdown tests, and service-failure tests pass.

## Phase 4 — Lock screen integration

- `facelock-lock` starts the camera-owned engine, runs hyprlock, stops the
  engine on exit, with traps for signals.
- `facelock-status` maps states to display text:
  `NO_FACE` -> `LOOKING FOR FACE`, `UNKNOWN` -> `UNKNOWN PERSON`,
  `VERIFYING` -> `VERIFYING IDENTITY`,
  `IDENTITY_MATCH` -> `IDENTITY MATCHED`, plus confidence.
- Update hyprlock config with a backup. Status is visual only: it never calls
  PAM and cannot unlock the screen.

**Exit criteria:** lifecycle tests pass; hyprlock shows the new text; fingerprint
and password prompts remain unchanged.

## Phase 5 — Greeter integration (investigate, do not overclaim)

- Capability research for Noctalia Greeter, GDM, SDDM, greetd, others.
- Provide status-file output where a greeter supports reading arbitrary text;
  do **not** patch or replace greeter authentication stacks.
- Document unsupported combinations honestly in README.

**Exit criteria:** capability matrix documented; default greetd/Noctalia login
still works (tested by reboot-independent config validation and service checks).

## Phase 6 — Real face authentication (design only, disabled)

- No PAM module is installed or enabled by this work.
- Document a fail-closed architecture: root-owned privileged authenticator,
  `SO_PEERCRED`-checked local socket, no user-writable file as truth source,
  bounded request/response protocol, anti-replay, rate limiting, PAD/liveness
  evaluation, audit logging, explicit per-user opt-in, fingerprint/password
  fallback preserved.
- Explain why a status file or a shell script reading it must never be trusted.
- Mark as NOT SECURE / NOT ENABLED until independent security testing passes.

## Phase 7 — Tests

Implement `tests/` using stdlib `unittest` and shell harnesses:

- state transitions and other-person rejection;
- camera startup/shutdown with mocks;
- service failure and camera-lease contention;
- lock/unlock lifecycle;
- fail-closed PAM policy logic and fallback preservation;
- installer/uninstaller dry-run in a temp HOME;
- configuration and enrollment preservation.
- Greeter-specific tests only where a supported mechanism exists; report the
  rest as untestable/unsupported.

## Phase 8 — Delivery

Final README with exact install, update, test and uninstall commands, security
limitations, and an explicit list of what is and is not supported.

---

## Non-negotiable constraints

1. Back up before editing user/data/config files.
2. Never delete enrollment files or ONNX models.
3. Preserve current working recognition, fingerprint and password auth.
4. Do not break Hyprland.
5. Do not enable insecure PAM face authentication.
6. Do not claim secure authentication.
7. Report unfinished or unsupported items honestly.
