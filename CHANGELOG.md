# Changelog

All notable changes to FaceLock are documented here. FaceLock remains a
**visual-only** release; face authentication is not enabled.

## 2026-12-21 — Deny-only release hardening

### Security

- Made `facelock.security.face_auth_decision()` unconditionally deny. A
  monkeypatched `FACE_AUTH_ENABLED = True`, forged status file, fake attestation,
  or caller-supplied PAD result with `allow_auth=True` cannot produce ALLOW.
- Removed the success result from the C authentication protocol. Responses may
  only be `FL_RESULT_DENY`; a numeric legacy `ALLOW=1` or any `FL_PAD_PASS`
  response is rejected by protocol validation.
- Removed the PAM module's `PAM_SUCCESS` branch. FaceLock never returns success
  from the authentication path in this release.
- Removed the daemon's dead 2D-camera classification call and the verifier's
  misleading `--no-require-pad` opt-out. PAD is mandatory and unavailable on the
  tested hardware.
- Added regressions for forged enable/PASS data, numeric ALLOW, PAD opt-out,
  fake verifier tokens, and repository hygiene.

### CLI and reliability

- Added read-only `camera-info`, `config-check`, and `service-status` commands.
- Added bounded `camera-test` and visual-only `verify` commands with explicit
  JSON reports and fail-closed exit codes.
- Added `diagnostics` as an alias for `diag`.
- Made `/dev/videoN` parsing strict; camera index resolution no longer guesses
  from arbitrary trailing digits.
- Split capture timing into camera init, read-wait, and frame-processing values
  in experimental PAD reports.
- `verify` now reports the last runtime visual state instead of the final
  `STOPPED` bookkeeping write.

### Repository and documentation

- Replaced the hardcoded machine path in `applications/facelock.desktop` with
  the canonical `facelock` launcher.
- Updated stale `/home/shan/aegis-face` statements in development documents.
- Added `INSTALL.md`, `TROUBLESHOOTING.md`, `DEVELOPMENT.md`,
  `HARDWARE_LIMITATIONS.md`, and this changelog.
- Added repository hygiene tests that reject stale machine paths, PAM edits,
  privileged service enablement, and dormant ALLOW symbols.

### Persistence, lifecycle and PAM fail-closed hardening (follow-up)

- Enrollment writes now use a unique 0600 temporary file in the destination
  directory, fsyncs before atomic `os.replace()`, and fsyncs the directory
  best-effort. An exclusive `flock` on `.enroll.lock` serializes whole
  enrollments; a second enrollment fails closed instead of replacing the first.
  Destination symlinks are replaced, not followed, and save failures preserve
  the existing enrollment and clean temporary files.
- Enrollment and engine loading now require finite, nonzero-norm 128-float
  embeddings; loading uses `allow_pickle=False` and rejects corrupted or
  wrong-length files.
- Status and legacy-status writes use unpredictable 0600 temporary files and
  atomic rename, clean up on failure, and no longer abort the engine when a
  legacy write fails (canonical status remains current).
- The camera lease is 0600, refuses symlinks, and is re-checked on reopen.
  If the opened device is the known Dynabook IR target, reopen verifies
  VID/PID/interface/serial and refuses to reuse a substituted device node; the
  engine stops immediately on identity change instead of retrying.
- PAM now returns `PAM_AUTH_ERR` when enabled but the privileged helper is
  missing/unreachable, rather than `PAM_IGNORE` (which could allow an
  all-ignored stack to succeed). Disabled configuration still returns
  `PAM_IGNORE`.
- Added regressions for secure/symlink-safe enrollment saves, 0600 status
  writes, camera lease symlink rejection, reopen identity changes, engine
  stop-on-identity-change, and PAM enabled/disabled missing-socket return
  codes.

## 2026-12-20 — Experimental PAD research

- Added isolated `facelock/experimental_pad/` research components with
  observation validation, challenge planning, temporal/freeze detection,
  landmark motion and IR/texture proxies, conservative fusion, diagnostics,
  synthetic evaluation, and bounded real-camera capture.
- Experimental results always expose `authenticates=false`; no PAD module is
  imported by the engine, policy layer, PAM module, daemon, or installer.
- Real-world FAR/FRR remain NOT MEASURED.

## 2026-12-18 — Camera and engine reliability

- Hardened camera discovery, single-owner lease, disconnect/reopen handling,
  enrollment validation, atomic writes, and Hyprlock lock-session lifecycle.
- Added deny-only native PAM/daemon prototype sources under `auth/`; they are
  not installed or enabled automatically.
- Preserved fingerprint and password authentication unchanged.

## Known limitations

- Face authentication, hardware-backed liveness, Windows Hello equivalence,
  physical FAR/FRR claims, and spoof resistance are not supported.
- Hyprlock shows visual status only; an identity match leaves the session
  locked.
- The experimental 2D-IR PAD subsystem cannot establish hardware-backed liveness.
