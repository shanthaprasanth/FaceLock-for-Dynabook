# Dedicated GDM Integration Architecture (`gdm-face`)

FaceLock-for-Dynabook implements a **dedicated GDM integration** under `integrations/gdm/` based on the documented **Gaze `>= 0.7.0`** requirements (`https://gaze.gundulabs.com/guide/gnome`, `https://gaze.gundulabs.com/guide/pam`, and `/usr/bin/gaze` 0.7.0 embedded guidance).

> **Important:** GDM integration does **not** reuse the generic `gdm-password` PAM insertion adapter. Both `/etc/pam.d/gdm-password` and `/etc/pam.d/gdm-fingerprint` are treated as distribution-owned fallbacks and are never modified.

---

## Documented Gaze 0.7.0 GDM Requirements

1. **Dedicated PAM Service (`gdm-face`)**
   - Gaze 0.7.0 expects `/etc/pam.d/gdm-face` (normally shipped by the `gaze-gnome-extension` package).
   - `gdm-password` belongs to the distribution and must not be edited for Gaze face login.
   - Deprecated `pam_gaze_grosshack.so` is rejected; use `pam_gaze.so`.

2. **GNOME Shell Extension (`gaze@gundulabs.com`)**
   - Installed at `/usr/share/gnome-shell/extensions/gaze@gundulabs.com/` (`metadata.json`, `extension.js`, `prefs.js`).
   - Supported GNOME Shell major versions: **45–51**.
   - Enables the `gdm-face` authentication loop, lock screen prompts, and `require_confirmation` dialogs.
   - Activation commands (live sessions):
     ```sh
     gnome-extensions enable gaze@gundulabs.com
     gsettings set org.gnome.shell.extensions.gaze enable-face-authentication true
     ```
   - Note: A reboot or GNOME Shell restart is required if the extension package was just installed.

3. **GDM dconf Keyfile (`/etc/dconf/db/gdm.d/99-gaze`)**
   ```ini
   [org/gnome/shell/extensions/gaze]
   enable-face-authentication=true
   ```
   Followed by `sudo dconf update` on live systems.

4. **GNOME Keyring Unlock**
   - Face authentication does not supply a plaintext password to `pam_gnome_keyring.so`.
   - For automatic keyring unlock on face login, enroll a TPM-protected credential via `sudo gaze keyring`.

---

## Architecture Layout

```text
integrations/gdm/
├── adapter.sh            # Dedicated GDM orchestrator (install, --dry-run, --status, --uninstall)
├── gdm_pam.py            # gdm-face generator, validator, fallback verifier
├── gnome_extension.py    # gaze@gundulabs.com metadata/version check & dconf lifecycle
└── distros/
    ├── arch.sh           # Arch / CachyOS package-aware handler (pacman -Qo / pambase guard)
    ├── fedora.sh         # Fedora authselect-aware handler
    └── debian.sh         # Debian / Ubuntu pam-auth-update-aware handler
```

---

## Compatibility Matrix (GDM `gdm-face`)

| Distribution | PAM Strategy | Gaze Version | GNOME Shell | Status |
| :--- | :--- | :--- | :--- | :--- |
| **CachyOS** | Package-aware (`pacman -Qo` + `pambase` guard) + `gdm-face` | `>= 0.7.0` | 45–51 | Mock-tested (live GDM test pending) |
| **Arch Linux** | Package-aware (`pacman -Qo` + `pambase` guard) + `gdm-face` | `>= 0.7.0` | 45–51 | Mock-tested (live GDM test pending) |
| **Fedora** | `authselect`-aware (never hand-edits `gdm-password`) + `gdm-face` | `>= 0.7.0` | 45–51 | Mock-tested (live test pending) |
| **Debian** | `pam-auth-update`-aware (`common-*` includes) + `gdm-face` | `>= 0.7.0` | 45–51 | Mock-tested (live test pending) |
| **Ubuntu** | `pam-auth-update`-aware (`common-*` includes) + `gdm-face` | `>= 0.7.0` | 45–51 | Mock-tested (live test pending) |
| **openSUSE** | No documented `gdm-face` path verified in repo | Any | Any | **Unsupported** (fails closed) |
| **Any distro** | Gaze `< 0.7.0` or missing `gaze-gnome-extension` | `< 0.7.0` | Any | **Unsupported** (fails closed) |
| **Any distro** | GNOME Shell `< 45` or `> 51` | `>= 0.7.0` | `<45` / `>51` | **Unsupported** (fails closed) |

---

## Safety Guarantees

- **Fallback preservation**: Verifies `gdm-password` (and `gdm-fingerprint` if present) before and after execution using SHA-256 checks. Aborts on any change.
- **Backup & rollback**: Newly created `gdm-face` and `/etc/dconf/db/gdm.d/99-gaze` files are recorded in `manifest.json` with `action: "created"`. On failure or uninstall, FaceLock removes only files it created (preserving externally modified files unless `--force` or `--rollback` is set).
- **Idempotence & dry-run**: Repeated runs are safe no-ops; `--dry-run` performs full validation without modifying files or running system hooks.
- **No `pam_gaze_grosshack.so`**: Validation rejects the deprecated module.

---

## Remaining Blockers for Live Verification

1. `gaze-gnome-extension` is not currently installed on the CachyOS host (only `gaze-bin`, `gaze-gui-bin`, and `gaze-hyprlock-bin` are installed).
2. Live GDM login, lock-screen, `dconf update`, and `gnome-extensions enable` verification has intentionally not been run against the working CachyOS/greetd setup.
3. Fedora (`authselect select gaze ...`) and Debian/Ubuntu (`pam-auth-update --package`) profile activation remain operator-run steps and require live testing on target distributions.
4. openSUSE GDM integration remains unverified and is intentionally marked unsupported.
