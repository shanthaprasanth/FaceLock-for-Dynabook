# FaceLock-for-Dynabook

Linux face-authentication integration for the **Dynabook Portégé X40-J**, built around [Gaze](https://gaze.gundulabs.com) (`>= 0.7.0`).

FaceLock configures supported PAM/display-manager integration points so Gaze can be used for face authentication while preserving normal password and (where already configured) fingerprint fallback. It is intentionally scoped to the target Dynabook hardware and does **not** claim universal webcam or laptop compatibility.

## Key features

- **Gaze-based integration** — uses `pam_gaze.so` / Gaze tooling; FaceLock does not ship its own face-recognition engine or face database.
- **Target-hardware focus** — developed and validated on the Dynabook Portégé X40-J with its integrated Chicony IR camera (`04f2:b6f0`).
- **Fallback-preserving** — keeps password fallback intact and does not remove existing fingerprint authentication.
- **Safety checks** — verifies supported OS/hardware, Gaze version, PAM module presence, and Gaze liveness configuration before making changes.
- **Backup and rollback** — backs up managed PAM files and rolls back FaceLock changes if installation fails.
- **Dry-run mode** — previews detection and planned changes without modifying system files.

## Hardware compatibility

| Component | Expected value |
|---|---|
| Laptop | Dynabook Portégé X40-J (`PPH13G` / `PORTEGE X40-J`) |
| IR camera | Chicony USB `04f2:b6f0` (Web Camera - HD) |
| IR capture | V4L2 greyscale (`GREY`) node detected by `scripts/detect-hardware.sh` |
| Authentication backend | Gaze `>= 0.7.0` with `pam_gaze.so` and liveness enabled |

FaceLock checks for this target hardware and the expected camera. It is not a generic "any laptop webcam" solution.

## Supported distributions and display managers

| Integration | Current status |
|---|---|
| CachyOS + greetd/Noctalia | Working reference configuration; tested on the target machine |
| Arch Linux + greetd | Implemented; automated tests, real-machine validation pending |
| GDM | Dedicated `gdm-face` architecture; mock-tested, real GDM validation pending |
| Fedora GDM | Authselect-aware implementation; live validation pending |
| Debian/Ubuntu GDM | PAM-aware implementation; live validation pending |
| SDDM | Experimental and unverified |
| openSUSE GDM | Unsupported / not implemented |

Notes:

- A passing mocked test does **not** mean a distribution or display manager is fully supported on real hardware.
- The installer currently detects supported OS families (`arch`/CachyOS, Fedora, openSUSE, Debian, Ubuntu) and display managers (`greetd`, `gdm`, `sddm`), but only the combinations above should be treated as documented/validated as stated.
- See [docs/GDM_INTEGRATION.md](docs/GDM_INTEGRATION.md) for the dedicated GDM architecture and safety model.

## Requirements

- **Gaze `>= 0.7.0`** installed from a trusted source (provides `gaze`, `gazed`, and `pam_gaze.so`).
- `python3` and `bash`.
- Root access for installation/uninstallation (system PAM changes).
- Optional helper tools: `pamtester` and `v4l-utils` (`v4l2-ctl`).

FaceLock does **not** install Gaze automatically.

## Clone and installation

Clone the repository:

```bash
git clone https://github.com/shanthaprasanth/FaceLock-for-Dynabook.git
cd FaceLock-for-Dynabook
```

Review the planned changes first:

```bash
./install.sh --dry-run
```

If the report looks correct, install:

```bash
sudo ./install.sh
```

Before installing:

- Install and configure a compatible Gaze release (`>= 0.7.0`) yourself.
- Make sure Gaze liveness is enabled (`[liveness] enabled = true` in `/etc/gaze/config.toml`).
- Enroll a face with Gaze (for example: `sudo gaze setup` or `gaze add-face`).
- Review the dry-run output carefully, especially the detected PAM target.

Useful installer options:

```bash
./install.sh --check            # compatibility report only
sudo ./install.sh --install-deps # install helper packages (pamtester, v4l-utils)
sudo ./install.sh --dm greetd    # override detected display manager (greetd|gdm|sddm)
```

## How authentication integration works

FaceLock applies display-manager-specific integration logic rather than inserting the same PAM line everywhere.

- **greetd**: inserts a managed FaceLock/Gaze PAM block into the detected greetd PAM service (for example `/etc/pam.d/greetd`) after pre-checks and before the existing password/fingerprint stack. The Arch/CachyOS adapter validates the Arch-family environment and refuses unsafe modification of package-managed/PAM-marker cases it cannot safely handle.
- **GDM**: uses a dedicated `gdm-face` service (`/etc/pam.d/gdm-face`) and related GDM/GNOME integration. It does **not** modify `/etc/pam.d/gdm-password` or `/etc/pam.d/gdm-fingerprint`.
- **Fedora GDM**: uses an authselect-aware handler and does not hand-edit authselect-managed password stacks.
- **Debian/Ubuntu GDM**: uses a pam-auth-update-aware handler and does not hand-edit `common-*` or `gdm-password`.
- **Arch/CachyOS GDM**: uses a package-aware handler (including `pacman -Qo` / `pambase` safety checks) before managing `gdm-face`.
- **SDDM**: uses the generic PAM integration path but remains **experimental and unverified**.

FaceLock does not modify `/etc/pam.d/sudo`. Do not add face authentication to `sudo` or other privileged PAM stacks unless you have independently reviewed the security implications.

## Uninstallation

Preview what will be restored/removed:

```bash
./uninstall.sh --dry-run
```

Uninstall FaceLock-managed changes:

```bash
sudo ./uninstall.sh
```

The uninstaller restores FaceLock-managed PAM backups (or removes only FaceLock-created managed files where appropriate). It preserves Gaze, enrolled face templates, password login, fingerprint login, and unrelated user PAM edits.

## Running tests

The automated tests use isolated temporary roots (`FACELOCK_ROOT`) and do not touch real system PAM files:

```bash
python3 tests/run_tests.py
```

## Security and limitations

- **Liveness is required** — FaceLock refuses installation when Gaze liveness is disabled or cannot be verified.
- **Fallbacks matter** — password fallback is required; fingerprint fallback is preserved when present. FaceLock is designed to avoid locking you out of password login.
- **GDM is separate from greetd** — GDM support is implemented as a dedicated `gdm-face` flow and is not yet live-validated on real GDM sessions.
- **No automatic keyring unlock guarantee** — face login may not unlock GNOME Keyring/KWallet automatically. If you need that behavior, follow Gaze's documented keyring enrollment flow (for example `sudo gaze keyring` / `sudo gaze keyring --kwallet`) and validate it on your system.
- **No sudo PAM changes** — FaceLock intentionally does not modify `sudo`.
- **Threat model** — protect the system with full-disk encryption and normal Linux account security. Face authentication is a convenience/login integration, not a substitute for disk encryption or physical security.

## Documentation

- [GDM integration guide](docs/GDM_INTEGRATION.md)
- [Gaze documentation](https://gaze.gundulabs.com)
- [Changelog](CHANGELOG.md)

## License

See [LICENSE](LICENSE).
