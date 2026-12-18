# FaceLock security limitations and future authentication design

## Current status

FaceLock is a **visual status tool only**.

- `~/.local/share/facelock/status-ir.json` (and its legacy copy) is user-writable
  display data. It must never be used as proof of identity.
- `facelock/security.py` deliberately fails closed: `face_auth_decision()` always
  returns `DENY`, and `status_is_authentication_evidence()` is always false.
- No PAM module, PAM config change, or greeter patch is installed.
- Fingerprint (`pam_fprintd`) and password authentication remain unchanged.
- Face authentication is not enabled during installation and requires explicit
  user consent plus an independent security review before it could ever be
  considered.

Any claim that FaceLock currently unlocks a session securely would be false.

## Why a status-file PAM script is unsafe

A PAM script that greps for `IDENTITY_MATCH` in a user-owned JSON file is
trivially bypassable: any process running as the user can write that file. It
also has no anti-replay protection, no proof that a camera frame was live, and
no binding between the observed face and the PAM conversation. It must never be
created.

## Requirements before real face authentication could be considered

1. **Privileged component.** A root-owned authenticator (native PAM module plus
   a small root daemon/helper) performs capture, feature extraction and the
   decision. The unprivileged GUI engine only publishes visual status.
2. **Secure IPC.** Local Unix socket with `SO_PEERCRED` uid/pid checks, fixed
   binary protocol, request nonces, short timeouts, anti-replay cache, rate
   limiting, and no user-writable path in the trust chain.
3. **Protected templates.** Enrollment templates owned by root/system, not
   writable by the user session; per-user isolation and audit logging.
4. **Fail closed.** Any error, timeout, stale camera frame, unknown identity,
   or missing PAD result returns `PAM_AUTH_ERR`. Fallback to fingerprint and
   password stays in the PAM stack.
5. **Presentation-attack detection.** Evaluate printed-photo, replayed-video,
   mask and deepfake attacks. IR capture helps but is not proof of liveness.
   Independent testing must pass before enabling.
6. **Explicit opt-in.** Per-user enrollment and a clear consent step. Never
   auto-enable during installation or updates.
7. **Independent tests.** Penetration testing of the IPC boundary, spoof tests,
   fallback tests, and PAM failure tests. Until then the feature stays off.

Existing projects such as Howdy demonstrate a PAM-based face auth architecture
but explicitly warn that face recognition is weaker than a password and is
vulnerable to lookalike/spoofing attacks. Their existence is not evidence that
FaceLock is secure.

## Current test coverage for the boundary

`tests/test_security.py` asserts that:

- a forged `IDENTITY_MATCH` status file is not authentication evidence;
- `face_auth_decision()` denies even when handed a status file and an
  attestation object;
- fingerprint/password fallback availability is preserved;
- no `facelock` or `pam_python` entry exists in the local PAM services used by
  hyprlock and greetd.
