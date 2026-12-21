# FaceLock — Secure Native PAM Authentication Design

**Status: DENY-ONLY PROTOTYPE. Face authentication is NOT enabled.**
Source for a native PAM module, daemon, protocol and verifier exists under
`auth/`, but no PAM file was modified, no PAM module was installed, and no root
helper is activated by the installer. The release protocol has no success
result; even a forged `ALLOW PAD_PASS` token returns `PAM_AUTH_ERR`. FaceLock
shows visual status only. Any claim that FaceLock unlocks a session is false.

Date: 2026-12-18
Project: FaceLock-for-Dynabook (`/home/shan/FaceLock-for-Dynabook`)
Host: CachyOS/Arch, Hyprland 0.57.2, hyprlock 0.9.8, greetd + Noctalia Greeter
1.7.2, IR camera `/dev/video2` (GREY/Y8, 640x360, 15 fps, pulsed IR).

---

## 1. Audit of the current authentication architecture

### 1.1 PAM stacks (read-only inspection)

| PAM service | Current `auth` stack (verbatim, abbreviated) | Meaning |
|---|---|---|
| `/etc/pam.d/hyprlock` | `auth sufficient pam_fprintd.so`<br>`auth include login`<br>first line: `# TEMP DISABLED: Aegis bridge needs secure validation` | Fingerprint can unlock; otherwise password via `login` → `system-local-login` → `system-login` → `system-auth`. No face module. |
| `/etc/pam.d/greetd` | `pam_securetty`, `pam_nologin`, `auth sufficient pam_fprintd.so max-tries=1 timeout=10`, `auth include system-local-login` | Greeter login: fingerprint or password. No face module. |
| `/etc/pam.d/system-login` | `pam_shells`, `pam_nologin`, `auth include system-auth` | Standard local login policy. |
| `/etc/pam.d/system-local-login` | `auth include system-login` | Used by greetd and `login`. |
| `/etc/pam.d/login` | `pam_nologin`, `auth include system-local-login` | Console login. |
| `/etc/pam.d/sudo` | `auth sufficient pam_fprintd.so`, `auth include system-auth` | Fingerprint or password for sudo. |

`grep -RniE 'facelock|howdy|pam_python|face' /etc/pam.d/` returned **no matches**.
No face-related PAM module is installed on this host. `fprintd.service` is
currently inactive but is D-Bus activated on demand by `pam_fprintd.so`, which
matches the working fingerprint unlock reported by the user.

### 1.2 Lock-screen path

1. `Super+L` runs `$HOME/FaceLock-for-Dynabook/bin/facelock lock`
   (`~/.config/hypr/config/binds.lua`).
2. `facelock lock` stops `facelock-ir.service` if active, starts a user-owned
   FaceLock engine under a `flock` camera lease, runs `hyprlock`, then kills the
   engine and restores the service.
3. `hyprlock.conf` shows a label fed by
   `cmd[update:500] /home/shan/FaceLock-for-Dynabook/bin/facelock-status`.
   This label reads `~/.local/share/facelock/status-ir.json`.
4. Unlock is decided exclusively by hyprlock's PAM service above. The label has
   no authentication capability and cannot call PAM successfully.

The reported continuous `IDENTITY MATCHED` while the enrolled face is visible is
the visual state machine in `facelock/state.py`: strong matches (`score >= 0.70`)
re-anchor a 1.5 s grace on every frame. That is display behavior, not proof of
identity, and it must not be reused as an authentication result.

### 1.3 Current FaceLock trust boundaries

| Component | Owner/mode | Trust for authentication? |
|---|---|---|
| `~/.local/share/facelock/status-ir.json` | `shan:shan 0644`; atomic user writes | **No.** User-writable, display-only, marked `"display_only": true`. |
| `~/.local/share/aegis-face/status-ir.json` | user-writable legacy copy | **No.** Same reason. |
| `~/.local/share/facelock/face-ir.npz` | `shan:shan 0644` (byte-identical copy of the legacy enrollment) | **No.** User can replace it; no root chain of custody. |
| `models/*.onnx` in project dir | user-writable | **No** for auth; must be root-owned and hash-pinned in the target design. |
| `~/.local/share/facelock/camera.lock` | `shan:shan 0600` user lease | Only coordinates user processes; not a security boundary. |
| `facelock/security.py` | user-owned code | Deliberately fails closed: `FACE_AUTH_ENABLED = False`, `face_auth_decision()` always `DENY`, `status_is_authentication_evidence()` always false. |
| `facelock-ir.service` | user systemd unit, `NoNewPrivileges=yes` | Visual status engine only; untrusted for auth. |
| hyprlock status label | runs as `shan` | Cosmetic only. |
| PAM stack | root-owned `/etc/pam.d/*` | The only legitimate unlock decision path; untouched. |

No liveness, PAD, depth, or anti-spoof logic exists anywhere in the current
`facelock/` package or legacy scripts (`grep` for liveness/PAD found no
implementation). No root-owned helper, socket, privileged enrollment tool, or
native PAM module exists on this host.

### 1.4 Incidental findings from the audit (not changed)

The project directory was renamed from `/home/shan/aegis-face` to
`/home/shan/FaceLock-for-Dynabook`. As a result:

- `~/.local/bin/facelock*` symlinks still point at `/home/shan/aegis-face/...`
  and are now broken.
- `~/.local/share/applications/facelock.desktop` still uses the old path.
- `~/.config/systemd/user/facelock-ir.service` still has
  `ExecStart=%h/aegis-face/bin/facelock engine`; the unit is `enabled` but in
  `activating`/auto-restart and fails to start. The old
  `aegis-face-ir.service` remains disabled with its unit file preserved.

The lock screen still works because `hyprlock.conf` and `binds.lua` were updated
to absolute paths in the new directory, and `facelock lock` starts its own
engine. These path repairs are **out of scope for this design-only task** and
were not performed; enrollment, models and all backups were left untouched.

---

## 2. Threat model and non-negotiable rules

Adversary assumed: any process running as the desktop user can read, write and
replace files under `$HOME`, inject keystrokes into that session, read status
files, and talk to user-owned sockets. Physical adversary may present a photo,
video, mask or lookalike to the camera.

Rules carried into the design:

1. Never trust `status-ir.json` (or any user-writable file) as identity evidence.
2. Never use a PAM script/shell helper that greps a status file or simulates
   password/fingerprint success.
3. Never bypass PAM; the decision stays inside a native PAM module stack.
4. Fail closed: no error, timeout, stale frame, unknown user or missing PAD
   result may produce `PAM_SUCCESS`.
5. Preserve fingerprint and password fallback in every stack.
6. No auto-enable, no PAM file edits, no module installation and no security
   claims without explicit consent and independent testing.
7. Enrollment and ONNX models currently on disk are never overwritten or
   deleted by this design work.

---

## 3. Target architecture

```
  hyprlock / greetd (PAM conversation, root)
        |
        | pam_sm_authenticate()
        v
  /usr/lib/security/pam_facelock.so   (root:root 0555, native C, no scripts)
        |
        | AF_UNIX SOCK_STREAM, /run/facelock/auth.sock (0600 root:root)
        | SO_PEERCRED must be uid=0/gid=0; fixed binary protocol; nonce
        v
  facelock-auth.service              (root-owned hardened daemon, socket-activated)
        |
        +-- exclusive camera arbitration (/run/facelock/camera.lock, root-owned)
        +-- root-owned models  /usr/share/facelock/models/*.onnx  (0444, hash-pinned)
        +-- root-owned templates /var/lib/facelock/templates/<uid>.npz (0400)
        +-- fresh-frame capture + PAD + SFace decision (all inside root helper)

  Separate, untrusted: user FaceLock status engine -> status-ir.json -> hyprlock label
  (visual only; never read by the PAM module or helper)
```

Key separation: the user session never supplies frames, scores, status files or
templates to the authenticator. The root helper captures the camera itself and
returns only a one-shot, nonce-bound decision to the PAM module.

---

## 4. Component design

### 4.1 Native PAM module (`pam_facelock.so`)

- Written in C, root-owned, installed mode `0555`, no Python interpreter, no
  shell scripts, no `pam_exec`, no configuration from `$HOME`.
- Configuration only at `/etc/facelock/auth.conf`, root-owned `0644`, directory
  `0755`. Fields: `enabled` (default `false`), `socket_path`, `timeout_ms`
  (default 2500), `max_attempts`, `require_pad` (default `true`), `log_reason`
  (default `true`).
- Implements `pam_sm_authenticate()`; `pam_sm_setcred()`, `pam_sm_acct_mgmt()`,
  `pam_sm_open_session()`, `pam_sm_close_session()` and `pam_sm_chauthtok()`
  return `PAM_IGNORE` (no privilege changes, no password changes).
- Reads `PAM_USER`, resolves it with `getpwnam()` and rejects unknown, system
  (`uid < 1000`), locked, or root users. The helper is asked to verify **only**
  that uid's template.
- Generates a 128-bit nonce with `getrandom(2)` and records
  `CLOCK_MONOTONIC` before the request.
- Uses `poll()` with an absolute deadline; never blocks forever. Cleans up on
  `SIGINT`/`SIGTERM`/`SIGPIPE` and always closes the socket.
- Current release: never accepts `PAM_SUCCESS`. The protocol contains only
  `FL_RESULT_DENY`; the branch below is a future design requirement, not active
  behaviour: config enabled, response magic/version valid, nonce equals request
  nonce, deadline valid, fresh attestation, independently validated PAD,
  target uid matches `PAM_USER`, and peer is the expected root helper.
- Every other outcome returns `PAM_IGNORE` (face unavailable/not attempted) or
  `PAM_AUTH_ERR` (face attempted but denied). With the proposed `sufficient`
  ordering, **neither result can unlock by itself**; fingerprint/password
  continue to decide. In this release there is no active path to `PAM_SUCCESS`.
  A future release would require a fresh, independently verified helper
  attestation plus validated PAD before any allow decision could be considered.
- Fail-closed availability: when `enabled = true` and the helper socket is
  missing or unreachable, `pam_sm_authenticate()` returns `PAM_AUTH_ERR`, not
  `PAM_IGNORE`. Returning `PAM_IGNORE` there would let an all-ignored PAM stack
  authenticate. When `enabled = false`, the module abstains with
  `PAM_IGNORE`, which is the intended "not configured" behavior.
- Logs reason codes to the PAM audit trail (journal), never embeddings, frames,
  scores used as templates, or secrets.

### 4.2 Authenticated IPC

- Endpoint: `AF_UNIX`, `SOCK_STREAM`, `SOCK_CLOEXEC`, path
  `/run/facelock/auth.sock`, created by systemd socket activation with
  `SocketMode=0600`, `SocketUser=root`, `SocketGroup=root`. Parent directory
  `/run/facelock` is root-owned `0755`; no user can replace the socket.
- Peer verification: on `accept()`, helper calls `getsockopt(SO_PEERCRED)` and
  requires `uc_uid == 0 && uc_gid == 0`. Non-root peers (including the FaceLock
  GUI engine) are closed immediately and audited. The peer pid is logged for
  diagnostics; uid/gid are the authorization basis because PAM modules execute
  in privileged processes.
- Wire format: fixed binary header (`magic`, `version`, `message_type`,
  `payload_len`, `request_id`, `monotonic_ns`, `sequence`) plus bounded payload
  (<= 4096 bytes). No JSON, no shell interpolation, no variable-length
  ambiguity. Unknown types/versions/lengths are rejected.
- Request types: `AUTH_BEGIN{uid, nonce, deadline_ms, session_id}` and
  `CANCEL{request_id}`. Response types: `RESULT{request_id, nonce, decision,
  pad_result, pad_score, code, monotonic_ns}` and `ERROR{request_id, code}`.
- Anti-replay: helper keeps a bounded cache (e.g. 256 entries / 60 s) of seen
  `(peer pid, request_id, nonce)` tuples backed by `CLOCK_MONOTONIC`; duplicates
  are denied and audited. The module echoes the nonce and rejects a response if
  it differs, is stale, or arrives after its deadline. No "already matched"
  state survives a PAM transaction.
- Timeouts: module deadline ~2.5 s; helper enforces shorter internal deadlines
  for camera open (500 ms), frame capture window (1.5 s), inference (per frame
  100 ms) and PAD (500 ms). Expiry yields `ERROR/TIMEOUT` and fail-closed deny.
- Connection hygiene: one request per connection, `shutdown(SHUT_RDWR)` after
  response, kernel socket buffers bounded, no follow-up commands on the same fd.

### 4.3 Root-owned privileged verification helper (`facelock-auth`)

- Installed as a system unit `facelock-auth.service` (root, socket-activated by
  `facelock-auth.socket`), activated only after explicit opt-in.
- Hardening baseline: `NoNewPrivileges=yes`, `PrivateTmp=yes`,
  `ProtectSystem=strict`, `ProtectHome=read-only`, `ReadOnlyPaths` for
  `/usr/share/facelock` and `/var/lib/facelock`, `ReadWritePaths=/run/facelock`,
  `RestrictAddressFamilies=AF_UNIX`, `RestrictNamespaces=yes`,
  `RestrictSUIDSGID=yes`, `CapabilityBoundingSet=` (empty), `LockPersonality=yes`,
  `MemoryDenyWriteExecute=yes`, `ProtectKernelTunables=yes`,
  `ProtectControlGroups=yes`, `ProtectClock=yes`, `UMask=0077`, seccomp syscall
  allow-list. Camera access is via device nodes available to root; if the
  sandbox is too tight for the V4L2 ioctls, add the minimum required ioctls
  explicitly rather than disabling the filter.
- Startup checks: verify model SHA-256 values against a root-owned manifest,
  verify template directory ownership/modes, verify camera serial/path against
  an allow-list, and refuse to start if any check fails.
- Per-request flow: resolve uid → load that uid's root-owned template →
  arbitrate camera → capture fresh frames → run YuNet/SFace **inside root** →
  run PAD → decide → audit → respond. No result is ever written to a
  user-visible status file.
- Audit events: request id, peer uid/pid, PAM service if available, target uid,
  reason code, PAD pass/fail, decision and duration. Rate-limited, no biometric
  payloads in logs.

### 4.4 Camera arbitration

- Root-owned `/run/facelock/camera.lock` (mode `0644`, directory root-owned) is
  the authoritative lease. The user visual engine must also respect it; its
  current `$HOME`-based lease is not a security boundary.
- During a lock session, the visual engine yields the camera before hyprlock
  starts privileged authentication; a future `facelock lock` revision should
  stop the user engine entirely while the lock screen is active and leave only
  the helper able to capture.
- Helper acquires the root lease with a bounded wait (e.g. 500 ms). If the
  camera is busy or the wrong device is presented, it returns `ERROR/CAMERA_BUSY`
  and fail-closed; fingerprint/password still work.
- Device identity is validated by V4L2 card/serial/bus information, not by
  `/dev/videoN` index, to prevent swapping in a user-controlled or RGB device.

### 4.5 Templates and enrollment (future, root-controlled)

- Current `~/.local/share/facelock/face-ir.npz` and the legacy
  `~/.local/share/aegis-face/face-ir.npz` remain **display/enrollment data only**
  and are not imported as authentication templates.
- New templates live at `/var/lib/facelock/templates/<uid>.npz`, mode `0400`,
  owner `root:root`, directory `0700`. A root-only enrollment tool requires a
  local authenticated session and explicit per-user consent; it writes atomically
  and records a SHA-256 audit hash. No user-supplied path is accepted.
- Re-enrollment replaces a template only with explicit root action and audit;
  it never modifies the existing user enrollment files.
- Models move to `/usr/share/facelock/models/` root-owned `0444`, hash-pinned;
  the user-writable project models remain for the visual engine only.

### 4.6 Verification and PAD

- Reuse the YuNet+SFace pipeline conceptually, but recompute everything inside
  the helper with fresh frames; never read `score`, `ema_score`, `note` or grace
  fields from the status JSON.
- Require N fresh, consecutive above-threshold frames inside a bounded window
  (initial proposal: 5 frames within 3 s, threshold 0.70) using monotonic frame
  timestamps and sequence numbers. A rejected/dark/stale frame breaks the run;
  visual grace logic is explicitly not reused for authentication.
- PAD/liveness must produce a `PASS` before any `AUTHENTICATED` result. Candidate
  signals to evaluate: the IR emitter pulse pattern and frame timing, texture
  and illumination consistency, landmark stability, and challenge/response if
  the hardware supports it. These are **research candidates**, not proof; a
  2D IR camera alone is likely vulnerable to printed photos, masks and replayed
  video. `require_pad=true` denies whenever the PAD model or signal is missing
  or uncertain.
- Threshold, window and PAD parameters must be calibrated with measured FAR/FRR
  and spoof tests; the current `0.70` recognition threshold is for visual status
  and is **not** a validated security threshold.

### 4.7 Rate limiting and fail-closed behavior

- Helper enforces per-uid and per-peer limits: e.g. max 5 attempts per 60 s and
  exponential backoff after 3 consecutive denials; counters are in root memory
  and reset on helper restart. Exceeded limits return `ERROR/RATE_LIMITED`.
- PAM module enforces its own per-service attempt counter for the lifetime of
  the conversation and refuses to send more than one auth request.
- Any of the following yields deny/error, never success: config disabled,
  non-root peer, bad nonce, replayed request, stale response, timeout, camera
  busy, wrong device, missing/corrupt template, model hash mismatch, inference
  error, unknown user, PAD missing/fail, rate limit, helper restart mid-request.
- Because the module is used as `sufficient`, deny/error does **not** lock the
  user out: `pam_fprintd.so` and the password stack remain available. This is
  deliberate fallback preservation, not a weakening of the face decision.

### 4.8 Proposed PAM stack (NOT applied)

Only after explicit user consent and independent testing would `/etc/pam.d/hyprlock`
and `/etc/pam.d/greetd` be changed to insert one line **after fingerprint and
before the password include**:

```
auth sufficient pam_fprintd.so
auth sufficient pam_facelock.so conf=/etc/facelock/auth.conf
auth include login            # hyprlock: password fallback
```

For greetd, insert the same `pam_facelock.so` line after its existing
`pam_fprintd.so` line and before `auth include system-local-login`. All such
edits will be backed up first (`*.facelock-bak-<stamp>`), verified with `pamtester`
or an equivalent PAM transaction test, and revertible in one command. No other
PAM service (sudo, system-auth, login) is touched by the initial opt-in.

---

## 5. Implementation plan (future work, gated)

| Phase | Work | Gate |
|---|---|---|
| A. Build | C PAM module, root helper, enrollment tool, systemd units, root-owned config/manifest, protocol library. | Code review; no PAM edits. |
| B. Sandbox test | Unit tests for protocol, nonce/replay, peer-cred rejection, timeout, rate limit, model-hash check, wrong-camera rejection, fail-closed decisions. Run in a test VM/container with a fake camera. | All tests pass; no production files changed. |
| C. PAD validation | Collect photo/video/mask/lookalike and genuine attempts; measure FAR/FRR; calibrate threshold/window/PAD. | Documented results; independent reviewer agrees PAD is adequate. |
| D. Opt-in integration | Backup PAM files; add `sufficient` lines to hyprlock/greetd only with explicit user consent; install root helper and templates. | User consent recorded; rollback tested. |
| E. Independent security test | Penetration test IPC boundary, replay, privilege escalation, spoofing, fallback, multi-user isolation, service failure. | Written sign-off. |
| F. Enable | Set `enabled=true` in root-owned config only after E. | Still keep fingerprint/password; monitor audit logs. |

Rollback: restore backed-up PAM files, disable/stop the helper, remove only
FaceLock-owned root artifacts, and re-run PAM transaction tests. User enrollment,
models, backups and hyprlock visual status are never deleted by rollback.

## 6. Security risks / open issues

1. **PAD is absent.** A pulsed IR 2D camera may not resist photos, masks, video
   replay or lookalikes. Face auth must remain disabled until tested.
2. **Unvalidated threshold.** `0.70` was tuned for visual continuity, not for a
   security FAR/FRR target.
3. **Current enrollment is user-writable.** It cannot become an auth template;
   root-controlled re-enrollment is required.
4. **Camera arbitration race.** The user visual engine and root helper can
   contend for `/dev/video2`; fail-closed busy handling and a yield protocol are
   required. Current `$HOME` lease is not a security boundary.
5. **Native-code attack surface.** OpenCV/ONNX parsing inside a root daemon is
   risk; seccomp, read-only mounts, no network and minimal capabilities are
   mandatory.
6. **Replay and stale state.** Nonce cache, fresh frame timestamps and one-shot
   decisions are required; visual grace must never carry over into auth.
7. **PAM ordering mistakes.** `sufficient` placement must be verified so face
   cannot preempt fingerprint unexpectedly and password fallback always remains.
8. **Greeter UX.** Noctalia Greeter has no supported status hook; face auth via
   PAM would work without visual feedback there. GDM/SDDM were not tested on
   this host.
9. **Multi-user isolation.** Per-uid templates, rate limits and `PAM_USER`
   validation must be tested; no cross-user match is acceptable.
10. **Denial of service.** Helper failure must degrade to fingerprint/password,
    not lock the user out, while still refusing face unlock.
11. **Incidental path breakage.** Broken `~/.local/bin` links, desktop launcher
    and user service path after the directory rename must be repaired separately
    before any further integration work.

## 7. Independent test checklist (required before any claim)

- PAM transaction tests: valid face → success; other person/photo/video/mask →
  no face success; fingerprint → success; password → success; both fallbacks with
  helper stopped; helper crash mid-conversation.
- IPC tests: non-root peer rejected; forged nonce rejected; replayed request
  rejected; stale response rejected; malformed length/type rejected; timeout
  enforced; rate limit enforced; peer pid/uid audited.
- Isolation tests: wrong uid template rejected; locked/system user rejected;
  model hash mismatch denied; wrong camera denied; camera busy denied.
- PAD/spoof tests: printed photo, replayed video, mask, lookalike, IR pulse
  abnormality; measured FAR/FRR and documented sign-off.
- Rollback tests: PAM files restored byte-for-byte; enrollment and backups
  unchanged; fingerprint/password still work after rollback.

**Until all of the above are completed by an independent reviewer, FaceLock
authentication remains NOT SECURE, NOT ENABLED, and must not be described as
working face unlock.**

## 8. Tests run for this design task

From `/home/shan/FaceLock-for-Dynabook`:

- `./tests/run_all.sh` — **PASS**: 12 legacy state tests, 34 FaceLock tests,
  `py_compile` and `sh -n` on all shell scripts.
- `tests/test_security.py` confirmed a forged `IDENTITY_MATCH` status file is
  not authentication evidence, `face_auth_decision()` always denies, fallback
  availability is preserved, and no `facelock`/`pam_python` entry exists in
  `/etc/pam.d/hyprlock` or `/etc/pam.d/greetd`.
- `md5sum` confirmed the legacy and FaceLock IR enrollment files remain
  byte-identical (`35345e3668d3a56c781a351b2dfed0c3`).
- PAM files, backups, services and login configuration were not modified.
