# FaceLock implementation report

## Phase 1 — Rename (completed)

Done:
- New package `facelock/` with app name FaceLock, project FaceLock-for-Dynabook,
  prefix `facelock`.
- New executables in `bin/`: `facelock`, `facelock-status`, `facelock-enroll`,
  `facelock-camera-check`, `facelock-lock`.
- New user unit `facelock-ir.service`; old `aegis-face-ir.service` disabled, unit
  file kept.
- Legacy enrollment copied (not moved) to `~/.local/share/facelock/face-ir.npz`.
- User-facing strings in legacy scripts rebranded to FaceLock.
- hyprlock label and Hyprland `Super+L` binding now use `facelock`.

The canonical project directory is `~/FaceLock-for-Dynabook`. The historical
`/home/shan/aegis-face` path appears only in migration/compatibility notes;
no active launcher or service depends on it.

## Phase 2 — Installer

Created `install.sh`, `uninstall.sh`, `update.sh`, `README.md`,
`applications/facelock.desktop`.

Features: distro/package-manager detection, consent-gated dependency install,
isolated venv, camera detection and selection, systemd unit install, hyprlock
integration only when detected, config preservation, rollback manifest,
dry-run/yes/force modes. Verified with `sh -n` and sandboxed dry-run tests.

## Phase 3 — Engine

Preserved threshold 0.70, dark-frame filter, monotonic grace, four states.
Added `CameraManager` + `CameraLease` (`flock`) so engine/enroll/lock share one
camera owner. Verified by state, other-person, camera, service-failure and
lease-contention tests.

## Phase 4 — Lock screen

`facelock lock` starts the engine, runs hyprlock, stops the engine on exit;
status text maps to the four required labels plus similarity. Visual only.
Lifecycle verified with stubbed engine/systemctl and a live simulation.

## Phase 5 — Greeters

Investigated Noctalia Greeter, GDM, SDDM, greetd. See
`GREETER_INTEGRATION.md`. No supported custom status/auth hook exists for those
greeters without patching them, so no greeter configuration was changed.

## Phase 6 — Real authentication

Not implemented and not enabled. `facelock/security.py` fails closed.
See `SECURITY.md` for required privileged architecture and PAD requirements.

## Phase 7 — Tests

`tests/` contains 34 tests (4 installer tests skipped only before scripts
existed; they now pass). Covers state transitions, other-person rejection,
camera lifecycle/lease, service failure, lock lifecycle, fail-closed PAM policy,
config/data preservation, installer safety. Run with `./tests/run_all.sh`.

Greeter-specific auth tests are not applicable because no supported integration
exists.

## Phase 8 — Delivery

Commands and limitations are in `README.md`, `SECURITY.md`,
`GREETER_INTEGRATION.md` and this report.

## Remaining work

- Real face authentication: deliberately unimplemented; requires a native PAM
  module, root-owned helper, secure IPC, PAD and independent security testing.
- Visual status for Noctalia/GDM/SDDM: unsupported without patching those
  projects.
- Project directory rename: deferred until user approves final cutover.
