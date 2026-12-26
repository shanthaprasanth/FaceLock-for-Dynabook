# FaceLock-for-Dynabook

Windows Hello-style IR face authentication integration for the **Dynabook Portégé X40-J** on Linux, powered by [Gaze](https://gaze.gundulabs.com) (`>= 0.7.0`).

> **Hardware Scope:** This project is built and validated specifically for the **Dynabook Portégé X40-J** (`PPH13G-07000LE1`) with its integrated **Chicony USB `04f2:b6f0`** IR camera. It does not claim compatibility with arbitrary laptops or webcams.

---

## Supported Hardware

| Component | Expected Value |
| :--- | :--- |
| **Laptop** | Dynabook Portégé X40-J (`PPH13G`) |
| **Camera USB ID** | `04f2:b6f0` (Chicony Electronics Co., Ltd Web Camera - HD) |
| **IR Sensor** | Dynamic V4L2 greyscale (`GREY`) capture node (typically `/dev/video2`) |
| **Backend** | Gaze `>= 0.7.0` (`pam_gaze.so`, IR authentication + liveness enabled) |

---

## Supported Linux Distributions

| Distribution | Package Manager | PAM Directory | Status |
| :--- | :--- | :--- | :--- |
| **CachyOS** | `pacman` | `/etc/pam.d` | **Tested** (with `greetd` + Noctalia Greeter) |
| **Arch Linux** | `pacman` | `/etc/pam.d` | Supported (mock-tested; shares CachyOS PAM layout) |
| **Fedora** | `dnf` | `/etc/pam.d` | Supported (mock-tested; live test pending) |
| **openSUSE** (Tumbleweed / Leap) | `zypper` | `/etc/pam.d` | Supported (mock-tested; live test pending) |
| **Debian** | `apt` | `/etc/pam.d` | Supported (mock-tested; live test pending) |
| **Ubuntu** | `apt` | `/etc/pam.d` | Supported (mock-tested; live test pending) |

---

## Supported Display Managers

| Display Manager | PAM Service File | Status & Notes |
| :--- | :--- | :--- |
| **greetd** (incl. Noctalia Greeter) | `/etc/pam.d/greetd` | **Tested on CachyOS**. Preserves `pam_securetty.so`, `pam_nologin.so`, `pam_fprintd.so`, and `system-local-login`. |
| **GDM** | `/etc/pam.d/gdm-face` | **Dedicated architecture** (mock-tested; live GDM test pending). Uses `integrations/gdm/`, requires `gaze-gnome-extension` (`gaze@gundulabs.com`, GNOME Shell 45–51) and Gaze `>= 0.7.0`. Never modifies `gdm-password` or `gdm-fingerprint`. See [docs/GDM_INTEGRATION.md](docs/GDM_INTEGRATION.md). |
| **SDDM** | `/etc/pam.d/sddm` | **Experimental/unverified**. No service-specific Gaze PAM configuration is documented by Gaze 0.7.0; do not treat as supported until independently verified. |
---

## Dependencies

- **Gaze `>= 0.7.0`** (`gaze`, `gazed`, `pam_gaze.so`) — must be installed from your distribution's official/trusted package source. `install.sh` will **never** silently download or install Gaze from untrusted sources.
- `python3` (standard on all supported distributions)
- `bash` (`>= 4.0`)
- Optional helper tools (can be installed with `--install-deps`):
  - `pamtester` (for testing PAM authentication safely)
  - `v4l-utils` (`v4l2-ctl`, for verifying IR `GREY` capture capabilities)

---

## Installation (Fish Shell)

1. Run the compatibility check and dry-run first:
```fish
cd ~/FaceLock-for-Dynabook
./install.sh --dry-run
```

2. Run the installer with `sudo`:
```fish
cd ~/FaceLock-for-Dynabook
sudo ./install.sh
```

To also install missing helper packages (`pamtester`, `v4l-utils`):
```fish
sudo ./install.sh --install-deps
```

`install.sh` will:
- Detect your OS, Dynabook hardware, Chicony IR camera node, Gaze version, liveness setting, and display manager.
- Back up the target PAM file to `/var/lib/facelock/backups/` with SHA-256 tracking.
- Idempotently insert `auth [success=done default=ignore] pam_gaze.so` after pre-checks and before fingerprint/password stacks.
- Roll back automatically if any step fails.

---

## Face Enrollment (via Gaze)

FaceLock does not maintain its own face database or visual recognition engine. Enroll and manage your IR face profile directly with Gaze:

```fish
sudo gaze setup
```
Or to add/list faces:
```fish
gaze add-face
gaze list-faces
```

---

## Testing Face Login

Test the display manager PAM stack without logging out:

```fish
pamtester greetd "$USER" authenticate
```

Expected output on face match:
```text
Face Verified.
pamtester: successfully authenticated
```

---

## Uninstallation (Fish Shell)

Preview what will be restored:
```fish
cd ~/FaceLock-for-Dynabook
./uninstall.sh --dry-run
```

Uninstall FaceLock-managed PAM changes and restore backups:
```fish
cd ~/FaceLock-for-Dynabook
sudo ./uninstall.sh
```

`uninstall.sh` preserves Gaze, your enrolled face templates, password login, fingerprint login, and any unrelated or newer user PAM edits.

---

## Running Automated Tests

All automated tests use isolated temporary `FACELOCK_ROOT` directories and never touch `/etc/pam.d`:

```fish
cd ~/FaceLock-for-Dynabook
python3 tests/run_tests.py
```

---

## Troubleshooting

- **Daemon not running**: Ensure `gazed` is enabled and active:
  ```fish
  sudo systemctl enable --now gazed
  gaze doctor
  ```
- **Wrong `/dev/video*` node**: `scripts/detect-hardware.sh` dynamically finds the V4L2 node supporting `GREY` capture. Verify `/etc/gaze/config.toml` has `ir = "/dev/video2"` (or whichever node `detect-hardware.sh` reports).
- **Keyring / KWallet stays locked after face login**: Face authentication bypasses typing your password, so PAM keyring modules cannot decrypt your keyring with a password. Use Gaze's TPM-backed keyring enrollment (`sudo gaze keyring` or `sudo gaze keyring --kwallet`).

---

## Security Limitations

- **IR + Liveness Required**: FaceLock requires Gaze `[liveness] enabled = true` and refuses to install if liveness is disabled.
- **Physical / Root Threat Model**: As noted by `gaze doctor`, TPM-sealed templates and keyring credentials on an unlocked system (or without full-disk encryption) can be accessed by root or offline attacks if the disk is unencrypted. Always use full-disk encryption (LUKS).
- **No `sudo` PAM Modification**: FaceLock intentionally does **not** modify `/etc/pam.d/sudo` or `system-auth` / `common-auth`.
