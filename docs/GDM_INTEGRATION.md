# Dedicated GDM Integration (`gdm-face`)

## Status labels used in this document

| Label | Meaning |
|---|---|
| **Implemented** | Code exists in this repository. |
| **Automated-test verified** | Verified by `python3 tests/run_tests.py` in isolated temporary roots (`FACELOCK_ROOT`) and mocked tools. |
| **Mock-tested** | Exercised with mocks for distribution package managers, `authselect`, `pam-auth-update`, `pam-config`, `gnome-extensions`, `gsettings`, and `dconf`; not a live system test. |
| **Real-machine verified** | Actually observed on a live GDM installation with real hardware; **no GDM configuration in this repository currently carries this label**. |
| **Unverified** | Not tested on a real target; requires a disposable GDM test environment. |
| **Unsupported** | Intentionally refused (fails closed). |

**GDM integration: Implemented — automated/mock-tested; live GDM login verification pending.**

Overall status: **Implemented**, **Automated-test verified**, **Mock-tested** for all four supported distro families. **Real-machine verified: none** — the development host (Dynabook Portégé X40-J, CachyOS) runs `greetd.service` and intentionally remains untouched. See [Real testing (required before release)](#real-testing-required-before-release).

---

## 1. Architecture

**Implemented / Automated-test verified**

FaceLock's GDM integration lives exclusively in `integrations/gdm/` and manages **only the dedicated `/etc/pam.d/gdm-face` PAM service** plus the Gaze GNOME Shell extension's GDM dconf keyfile (`/etc/dconf/db/gdm.d/99-gaze`).

```text
integrations/gdm/
├── adapter.sh            # Orchestrator: install, --dry-run, --status, --uninstall
├── gdm_pam.py            # gdm-face generator, fail-closed validator, fallback verifier, strip
├── gnome_extension.py    # gaze@gundulabs.com metadata/compatibility, dconf lifecycle, strip
└── distros/
    ├── arch.sh           # Arch / CachyOS: pacman -Qo + pambase guard, gdm-face.arch stack
    ├── fedora.sh         # Fedora: authselect inspection, gdm-face stack + postlogin
    ├── debian.sh         # Debian / Ubuntu: pam-auth-update inspection, gdm-face.deb stack
    └── opensuse.sh       # openSUSE Tumbleweed: pam-config inspection, fail-closed gdm-face.suse
```

Hard architectural rules:

- **Never** reuse the generic `gdm-password` PAM insertion adapter for Gaze face auth.
- **Never** modify `/etc/pam.d/gdm-password`, `/etc/pam.d/gdm-fingerprint`, `common-auth`, `common-account`, `common-session`, `system-auth`, `password-auth`, or authselect-managed files.
- **Never** add FaceLock to `/etc/pam.d/sudo`.
- Password fallback (`gdm-password`) and fingerprint fallback (`gdm-fingerprint`) remain distribution-owned.

Installer/uninstaller integration:

- `install.sh` / `uninstall.sh` dispatch to `integrations/gdm/adapter.sh` when GDM is selected (`--dm gdm` or auto-detection).
- `facelock/state_manager.py` provides atomic writes (`os.replace` with temporary file in the same directory), symlink and group/world-writable-parent refusal, mode/ownership preservation, and SHA-256 manifest/backup tracking compatible with `scripts/backup.sh` and `scripts/restore.sh`.
- Manifest entries are recorded **before** the target is written so an interrupted install is always recoverable.

---

## 2. PAM flow (`gdm-face`)

**Implemented / Automated-test verified**

Generated stacks match Gaze 0.7.0 upstream `packaging/pam/gdm-face{,.arch,.deb,.suse}` in rule order and control semantics (verified against local installed `pam_gaze.so` and upstream `https://gaze.gundulabs.com/main/guide/pam.html`):

```pam
#%PAM-1.0
auth        required     pam_env.so
auth        requisite    pam_faillock.so preauth
auth        [success=1 default=ignore] pam_gaze.so
auth        requisite    pam_deny.so
auth        required     pam_faillock.so authsucc
auth        required     pam_permit.so
-auth       optional     pam_gnome_keyring.so use_authtok
-auth       optional     pam_oo7.so
```

Flow semantics:

1. `pam_faillock.so preauth` blocks locked accounts **before** Gaze is invoked.
2. `[success=1 default=ignore] pam_gaze.so` skips exactly one module on face+liveness success; any other result falls through to `pam_deny.so` (**fail closed**). `pam_gaze.so` sets `PAM_AUTHTOK` only on success.
3. `pam_deny.so` rejects a failed/ignored face attempt; no `pam_permit.so` bypass exists.
4. `pam_faillock.so authsucc` clears failure count only after a successful face match. A rejected face is **not** counted toward lockout (upstream behavior; `pam_faillock.so authfail` is rejected by the validator).
5. `pam_permit.so` is `required` only after the face gate succeeded; trailing distro `postlogin` / `postlogin-auth` include is allowed.
6. Account stack: `account required pam_nologin.so` plus the distribution account stack (`system-auth` / `common-account` / `common-account` + `postlogin-account`). `pam_permit.so` in account is rejected.
7. Password stack: `password required pam_deny.so` only (face service cannot change passwords).
8. Session stack: distribution session include/substack for logind registration (`system-local-login`, `system-auth`, `common-session`, `postlogin-session`), plus optional keyring hooks (`pam_gnome_keyring.so auto_start` on Fedora 45+ replaced by `pam_oo7.so`; both present with leading `-`).

Validation (`gdm_pam.py validate`) rejects:

- `pam_gaze_grosshack.so` as an active rule (comments mentioning it are allowed).
- Deprecated `pam_gaze.so simultaneous` (does not supply `PAM_AUTHTOK`).
- Any non-`[success=1 default=ignore]` control on `pam_gaze.so`, including `sufficient` and `[success=done default=ignore]`.
- Fail-open `pam_permit.so` (`optional`/`sufficient`) anywhere, or `pam_permit.so` in account/password stacks.
- Missing `pam_faillock.so preauth`, `pam_faillock.so authsucc`, `pam_deny.so`, account stack, or session stack.
- `pam_faillock.so authfail` (counts rejected faces toward lockout).

Package-owned `gdm-face` files are validated and preserved, never overwritten. An invalid *unmanaged* `gdm-face` is refused unless the operator explicitly passes `install.sh --force` (which creates a SHA-256 backup first). Symlinks are always refused, including under `--force`.

---

## 3. Gaze GNOME Shell extension requirements

**Implemented / Automated-test verified** (static inspection); **Unverified** (live activation)

| Requirement | Value / authority |
|---|---|
| Package | `gaze-gnome-extension` |
| Extension UUID | `gaze@gundulabs.com` |
| Directory | `/usr/share/gnome-shell/extensions/gaze@gundulabs.com/` (`metadata.json`, `extension.js`) |
| Schema | `org.gnome.shell.extensions.gaze` |
| GDM dconf keyfile | `/etc/dconf/db/gdm.d/99-gaze` with `[org/gnome/shell/extensions/gaze]` and `enable-face-authentication=true` |
| GDM profile | `system-db:gdm` in `/etc/dconf/profile/gdm` (shipped/seeded by Gaze package) |
| GDM default | Gaze ships `00-gaze-defaults` with `enable-face-authentication=false` and `disable-user-extensions=false`; `99-gaze` overrides the former |

### Supported GNOME Shell versions

**Implemented / Automated-test verified (metadata-driven)**; **Unverified on live GDM**

Gaze 0.7.0 upstream `metadata.json` and `https://gaze.gundulabs.com/main/guide/gnome.html` declare **GNOME Shell 45–51** and `session-modes: ["user", "unlock-dialog", "gdm"]`. FaceLock reads the **installed** `metadata.json` as the authority: it checks `uuid`, `shell-version`, `session-modes` (must include `gdm`), and `settings-schema`, and compares them against `gnome-shell --version`. A Shell version not declared in the installed metadata is rejected (fails closed), rather than relying on a hardcoded range. This replaces the earlier unsupported claim that Shell 45–51 was verified to work in this repository.

### Activation is NOT `dconf update`

`gnome_extension.py` explicitly distinguishes keyfile state from activation:

- `dconf update` compiles `/etc/dconf/db/gdm.d/*` into the GDM dconf database; it **does not activate** the extension in a running GNOME Shell.
- GNOME Shell scans extension directories only at session start. Running `gnome-extensions enable gaze@gundulabs.com` immediately after installing the package fails with `Extension "gaze@gundulabs.com" does not exist`. Upstream therefore requires a **reboot** (or GDM restart, which logs out active sessions) before activation.
- `gnome_extension.py enable` reports `activation_status: "pending_shell_restart"`, `extension_activation_verified: false`, and `reboot_or_restart_required: true`; status inspection never claims activation from keyfile presence alone.
- GDM's `org.gnome.shell disable-user-extensions=true` outranks every keyfile in `/etc/dconf/db/gdm.d/`. FaceLock checks it via:

  ```sh
  sudo env DCONF_PROFILE=gdm XDG_CONFIG_HOME=/var/lib/gdm/seat0/config \
    gsettings get org.gnome.shell disable-user-extensions
  ```

  (Debian/Ubuntu use `/var/lib/gdm3`.) If `true`, installation fails closed; remove `/var/lib/gdm/seat0/config/dconf/user` (or the `/var/lib/gdm3` equivalent) and reboot. If the key cannot be queried, the result is `unknown` and the operator must check manually.

After reboot, activation must be verified live:

```sh
gnome-extensions info gaze@gundulabs.com    # must report ENABLED
```

If `require_confirmation_lock_screen = true` or `require_confirmation_elevation = true` is set in `/etc/gaze/config.toml`, the extension must be enabled for graphical confirmation dialogs on the lock screen / GDM.

### GNOME Keyring

Face authentication does not supply a plaintext password to `pam_gnome_keyring.so`; `pam_gaze.so simultaneous` does not supply `PAM_AUTHTOK`. For automatic keyring unlock on face login, enroll a TPM-protected credential with `sudo gaze keyring` (on SELinux systems such as Fedora and openSUSE Tumbleweed this loads the `gaze-greeter-keyring` policy module). Re-enroll after changing the account or keyring password. Keyring unlock is **Unverified** in this repository.

---

## 4. Distribution matrix

| Distribution | PAM strategy | FaceLock behavior | Status |
|---|---|---|---|
| CachyOS / Arch Linux | `pacman -Qo` ownership + `pambase` guard; `gdm-face.arch` stack (`system-auth` / `system-local-login`) | Validates/preserves package-owned `gdm-face`, otherwise manages it atomically with SHA-256 manifest | **Implemented / Automated-test verified / Mock-tested**; **Unverified** on live GDM |
| Fedora | `authselect` inspection; upstream `gdm-face` stack with `postlogin` + `pam_oo7.so` | Never edits authselect-managed files; reports the recommended `sudo authselect select gaze with-silent-lastlog --force` (operator-run only, never auto-executed) | **Implemented / Automated-test verified / Mock-tested**; **Unverified** on live GDM |
| Debian / Ubuntu | `pam-auth-update` inspection; `gdm-face.deb` stack (`common-account`, `common-session`) | Never overwrites `common-*` or `gdm-password`; reports `sudo pam-auth-update --package` when no Gaze profile exists | **Implemented / Automated-test verified / Mock-tested**; **Unverified** on live GDM |
| openSUSE Tumbleweed | `pam-config` inspection; upstream `gdm-face.suse` stack (`postlogin-auth`, `common-account`, `common-session`) | Requires `pam-config` and `/usr/lib/pam-config.d/gaze.conf`; fails closed otherwise. **Never** runs `pam-config --update` or touches `common-auth`/`common-auth-pc`; shared-stack enablement (`sudo pam-config --add --gaze && sudo pam-config --update`) is operator-only | **Implemented / Automated-test verified / Mock-tested (fail-closed)**; **Unverified** on live GDM |
| Gaze `< 0.7.0`, missing `gaze-gnome-extension`, incompatible Shell, unknown distro | None | Refuses installation (fails closed) | **Unsupported** |

Shared PAM stacks and `gdm-password`/`gdm-fingerprint` are asserted byte-for-byte unchanged in the automated suite for all four families.

---

## 5. Install, dry-run, status, rollback, uninstall

**Implemented / Automated-test verified / Mock-tested**; **Unverified** on real `/etc/pam.d`

```sh
./install.sh --dry-run                 # full validation, no file writes, no dconf/gsettings/gnome-extensions hooks
./install.sh --check                   # compatibility report only
sudo ./install.sh                      # install dedicated gdm-face + 99-gaze (explicit)
sudo ./install.sh --dm gdm --force     # only for an invalid unmanaged gdm-face (backs up first)
integrations/gdm/adapter.sh --status   # inspect gdm-face, fallbacks, extension/dconf state
sudo ./uninstall.sh --dry-run
sudo ./uninstall.sh                    # restore/remove only FaceLock-managed state
sudo ./uninstall.sh --force            # also remove files with external edits
```

Lifecycle guarantees:

- **Idempotence**: repeated installs are no-ops; repeated install/uninstall cycles leave no manifest residue and preserve fallbacks.
- **Dry-run**: zero writes to PAM/dconf, zero external hooks, no manifest created.
- **Atomic writes & backups**: temporary file + `fsync` + `os.replace`; SHA-256 manifest at `/var/lib/facelock/manifest.json` and backups under `/var/lib/facelock/backups/`.
- **Automatic rollback**: `install.sh` arms rollback before modifying GDM state; a failure invokes `scripts/restore.sh --rollback`.
- **Externally modified files**: default uninstall/restore strips **only the FaceLock managed block** (`gdm_pam.py strip`, `gnome_extension.py strip`) from `gdm-face` / `99-gaze`, preserving external edits; `--force` removes the whole file.
- **Symlinks**: refused at install and at restore/uninstall (without `--force`).

---

## 6. Real testing (required before release)

**Unverified — not performed on this host**

The current host is CachyOS with active `greetd.service`, no GDM, and no `gaze-gnome-extension` installed; real GDM validation was intentionally **not** performed here so the working greetd setup is not broken.

Required environment: a **separate disposable GDM-enabled Linux installation or VM** with an administrator account, working password login, Gaze `>= 0.7.0`, `gaze-gnome-extension`, a compatible IR camera with enrolled face and liveness enabled, and a recovery console / Live ISO. **Do not** install GDM on the Dynabook or replace greetd.

Record real evidence separately from mocked test output (commands, exit codes, hashes, GDM journal excerpts, screenshots). Perform these 12 checks:

1. **Isolation & baseline**: confirm disposable host runs GDM (`systemctl status gdm`), record `/etc/pam.d/gdm-password`, `gdm-fingerprint`, `common-*`, `system-auth`, `password-auth` SHA-256 hashes, and confirm a recovery path (console / Live ISO).
2. **Gaze & hardware**: `gaze --version` `>= 0.7.0`, `pam_gaze.so` present, `gaze doctor` clean for camera/liveness, face enrolled (`gaze add-face default`), `[liveness] enabled = true`.
3. **Extension package & metadata**: install `gaze-gnome-extension`; verify UUID `gaze@gundulabs.com`, `shell-version` covering the running GNOME Shell, `session-modes` containing `gdm`, `/etc/dconf/profile/gdm` has `system-db:gdm`, and `disable-user-extensions` is `false`.
4. **Dry-run**: `./install.sh --dry-run` produces no file writes, no hook invocations, and no manifest changes.
5. **Install & stack verification**: `sudo ./install.sh`, then `python3 integrations/gdm/gdm_pam.py validate /etc/pam.d/gdm-face` and compare with upstream `gdm-face*` semantics; confirm `gdm-password`/`gdm-fingerprint` hashes unchanged.
6. **`pamtester` success**: `pamtester gdm-face <user> authenticate` with the enrolled face succeeds.
7. **`pamtester` rejection / fail-closed**: `pamtester gdm-face <user> authenticate` with no face / obscured camera / wrong face fails; confirm no password prompt from `gdm-face` and no fail-open.
8. **GDM greeter face login**: reboot, select user at GDM, log in via face only; verify session starts (logind registration works).
9. **Lock screen & confirmation**: lock the session and unlock via face; if `require_confirmation_lock_screen` / `require_confirmation_elevation` are enabled, verify the confirmation dialog works, and verify `gnome-extensions info gaze@gundulabs.com` reports `ENABLED`.
10. **Password & fingerprint fallback**: log in via password through `gdm-password` and, if configured, fingerprint through `gdm-fingerprint`; verify account-lockout behavior with `pam_faillock.so` is sane.
11. **Persistence after reboot / GDM restart**: repeat face login and extension status after a reboot (and optionally a GDM restart); verify dconf `99-gaze` persisted and no auth loop or premature password prompt appeared.
12. **Rollback, uninstall & keyring**: test `sudo ./uninstall.sh --dry-run`, `sudo ./uninstall.sh` (and external-edit preservation + `--force`), repeated install/uninstall cycles, password login after uninstall, and `sudo gaze keyring` unlock behavior if used.

---

## 7. Troubleshooting, limitations, and security

| Symptom | Check |
|---|---|
| GDM never offers face authentication | Confirm `gaze-gnome-extension` installed, `gnome-extensions info gaze@gundulabs.com` is `ENABLED`, `/etc/dconf/db/gdm.d/99-gaze` has `enable-face-authentication=true` followed by `dconf update`, and `disable-user-extensions` is `false`. Reboot after first install. |
| `gnome-extensions enable` says "does not exist" | Expected before a session start; reboot so GNOME Shell discovers the extension. |
| `gdm-face` fails closed on every attempt | Check `gaze doctor`, liveness, camera permissions, enrolled face, `pam_faillock.so preauth` lock state, and GDM journal (`journalctl -u gdm`). |
| Keyring not unlocked after face login | Face auth does not provide a plaintext token; enroll via `sudo gaze keyring` and (on SELinux systems) verify the `gaze-greeter-keyring` policy. |
| Installer refuses existing `gdm-face` | Package-owned or invalid unmanaged file; validate with `gdm_pam.py validate`. Only with explicit operator approval use `install.sh --force` (creates a backup first). Symlinks are never followed. |

**Limitations**: no real GDM/hardware verification has been performed; GNOME Shell 45–51 compatibility comes from Gaze upstream metadata, not from tests in this repository; Fedora `authselect` profile selection, Debian/Ubuntu `pam-auth-update --package`, and openSUSE `pam-config --add --gaze` are operator-run steps; keyring unlock and `require_confirmation` dialogs need live testing.

**Security**: liveness and Gaze thresholds are never weakened; `pam_faillock.so preauth`/`authsucc` guard locked accounts; rejected faces fail closed and are not lockout-counted (upstream semantics); no `sudo` PAM modifications; keep full-disk encryption enabled. Face authentication is a login convenience, not a replacement for disk encryption or account security.
