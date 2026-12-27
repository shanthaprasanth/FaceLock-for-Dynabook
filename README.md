# FaceLock-for-Dynabook

Linux face-authentication integration for the **Dynabook Portégé X40-J**, built around [Gaze](https://gaze.gundulabs.com) (`>= 0.7.0`).

FaceLock configures supported PAM/display-manager integration points so Gaze can be used for face authentication while preserving normal password and (where already configured) fingerprint fallback. It is intentionally scoped to the target Dynabook hardware and does **not** claim universal webcam or laptop compatibility.

## Key features

- **Gaze-based integration** — uses `pam_gaze.so` / Gaze tooling; FaceLock does not ship its own face-recognition engine or face database.
- **Target-hardware focus** — developed and validated on the Dynabook Portégé X40-J with its integrated Chicony IR camera (`04f2:b6f0`).
- **Fallback-preserving** — keeps password fallback intact and does not remove existing fingerprint authentication.
- **Automatic Gaze installation** — installs a compatible Gaze release (`>= 0.7.0`) via Gundu Labs' official installer (`--yes --no-pam`) before any FaceLock integration step; never downgrades Gaze or overwrites existing Gaze configuration.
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

**GDM integration: Implemented — automated/mock-tested; live GDM login verification pending.**

| Integration | Current status |
|---|---|
| CachyOS + greetd/Noctalia | Working reference configuration; tested on the target machine |
| Arch Linux + greetd | Implemented; automated tests, real-machine validation pending |
| GDM (Arch/CachyOS) | Dedicated `gdm-face` architecture; automated-test verified / mock-tested, real GDM validation pending |
| Fedora GDM | Authselect-aware `gdm-face` implementation; automated-test verified / mock-tested, live validation pending |
| Debian/Ubuntu GDM | `pam-auth-update`-aware `gdm-face` implementation; automated-test verified / mock-tested, live validation pending |
| openSUSE GDM | Fail-closed `pam-config`-aware `gdm-face` implementation; automated-test verified / mock-tested, live validation pending |
| SDDM | Experimental and unverified |

Notes:

- A passing mocked test does **not** mean a distribution or display manager is fully supported on real hardware.
- The installer currently detects supported OS families (`arch`/CachyOS, Fedora, openSUSE, Debian, Ubuntu) and display managers (`greetd`, `gdm`, `sddm`), but only the combinations above should be treated as documented/validated as stated.
- See [docs/GDM_INTEGRATION.md](docs/GDM_INTEGRATION.md) for the dedicated GDM architecture and safety model.

## Requirements

- `python3` and `bash`.
- Root access for installation/uninstallation (Gaze and system PAM changes). On Arch/CachyOS, run `sudo ./install.sh` from a normal user account: the official Gaze installer uses an AUR helper, which refuses to build as root.
- Optional helper tools: `pamtester` and `v4l-utils` (`v4l2-ctl`).

**The installer installs Gaze automatically.** If Gaze is missing or older than `0.7.0`, `./install.sh` installs/upgrades it first using Gundu Labs' official supported method (`curl -fsSL https://gaze.gundulabs.com/install.sh | sh -s -- --yes --no-pam`). `--no-pam` leaves existing PAM stacks untouched, preserving greetd, password, fingerprint, and `sudo` authentication. An existing compatible Gaze `>= 0.7.0` is left in place (never downgraded), and FaceLock never edits `/etc/gaze/config.toml` or enrolls a face. If Gaze installation or version verification fails, the installer stops immediately before any FaceLock integration.

`--dry-run` and `--check` are non-mutating: they never install Gaze or modify the host.

## Clone and installation

Clone the repository:

```bash
git clone https://github.com/shanthaprasanth/FaceLock-for-Dynabook.git
cd FaceLock-for-Dynabook
```

Review the planned changes first (non-mutating):

```bash
./install.sh --dry-run
```

If the report looks correct, install:

```bash
sudo ./install.sh
```

The installer automatically handles Gaze >= 0.7.0 installation/verification before FaceLock integration, then reports any manual Gaze setup still needed in its final report.

### Manual Gaze setup (liveness and face enrollment)

FaceLock does **not** change Gaze settings or enroll faces. After the installer reports what is missing, complete these steps as your desktop user (with the `gazed` daemon running):

1. **Enable liveness** if the installer reports `[liveness] enabled` is missing or `false`:

   ```bash
   gaze config set liveness.enabled true
   ```

   Gaze prompts for elevation itself and acts on your desktop account. This updates `/etc/gaze/config.toml` (`[liveness] enabled = true`); you can also edit that file directly. FaceLock only reads this setting and refuses integration when it is not `true`.

2. **Enroll your face** (creates a login credential for your desktop user; Gaze prompts for elevation itself):

   ```bash
   gaze add-face default
   gaze test
   gaze list-faces
   ```

   You can also run `gaze setup` for Gaze's guided camera/enrollment/desktop check. Use `gaze doctor` to diagnose camera, liveness, daemon, or PAM issues. If the daemon is not running: `sudo systemctl enable --now gazed`.

3. **Optional GNOME Keyring unlock**: see `gaze keyring` in the [Gaze CLI guide](https://gaze.gundulabs.com/main/guide/cli.html) after liveness and enrollment are working.

Useful installer options:

```bash
./install.sh --check            # compatibility report only
sudo ./install.sh --install-deps # install helper packages (pamtester, v4l-utils)
sudo ./install.sh --dm greetd    # override detected display manager (greetd|gdm|sddm)
sudo ./install.sh --force        # GDM only: back up and replace an invalid unmanaged gdm-face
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

### GDM integration details

- **Architecture and distributions**: dedicated `/etc/pam.d/gdm-face` service only, managed under `integrations/gdm/` for Arch/CachyOS, Fedora, Debian/Ubuntu, and openSUSE Tumbleweed. Package managers (`pacman -Qo`, `dpkg -S`, `rpm -qf`), `authselect`, `pam-auth-update`, and `pam-config` are inspected, never bypassed. Unknown distributions fail closed.
- **GDM PAM authentication flow**: `pam_env.so` → `auth requisite pam_faillock.so preauth` → `auth [success=1 default=ignore] pam_gaze.so` → `auth requisite pam_deny.so` → `auth required pam_faillock.so authsucc` → `auth required pam_permit.so`, followed by distro account/password/session stacks and optional keyring hooks. Rejected faces fail closed; no fail-open `pam_permit.so` or `pam_gaze_grosshack.so`.
- **Password fallback behavior**: `/etc/pam.d/gdm-password` and `/etc/pam.d/gdm-fingerprint` stay distribution-owned and are hash-checked before and after installation. Password login remains available through the separate `gdm-password` service; fingerprint fallback is preserved when already configured.
- **GNOME extension requirements**: `gaze-gnome-extension` providing `gaze@gundulabs.com` at `/usr/share/gnome-shell/extensions/gaze@gundulabs.com/` with `metadata.json` (`session-modes` including `gdm`), `extension.js`, and `/etc/dconf/db/gdm.d/99-gaze` setting `enable-face-authentication=true`. Gaze 0.7.0 upstream declares GNOME Shell 45–51; FaceLock checks the *installed* metadata against the running Shell. `dconf update` compiles the database but does **not** activate the extension — a reboot (or GDM restart) is required, and `disable-user-extensions` must be `false` in GDM's dconf profile.
- **Install / uninstall**: `./install.sh --dry-run`, `sudo ./install.sh --dm gdm`, `sudo ./uninstall.sh --dry-run`, `sudo ./uninstall.sh` (plus `--force` only to remove externally edited managed files or replace an invalid unmanaged `gdm-face` with a backup). Automatic rollback, atomic writes, SHA-256 manifest, and symlink refusal apply.
- **Known limitations**: no live GDM login, lock-screen, `pamtester gdm-face`, extension activation, or keyring test has been performed; no universal webcam compatibility is claimed (target hardware is the Dynabook Portégé X40-J IR camera `04f2:b6f0` with Gaze liveness). Fedora `authselect select gaze`, Debian/Ubuntu `pam-auth-update --package`, and openSUSE `pam-config --add --gaze` are operator-run steps. See [docs/GDM_INTEGRATION.md](docs/GDM_INTEGRATION.md) for the 12-check disposable-GDM validation protocol.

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
- **No automatic keyring unlock guarantee** — face login may not unlock GNOME Keyring/KWallet automatically. If you need that behavior, follow Gaze's documented keyring enrollment flow (`gaze keyring` / `gaze keyring --kwallet`, no `sudo` needed for your own account; `sudo gaze keyring --user alice` for another account) and validate it on your system.
- **No sudo PAM changes** — FaceLock intentionally does not modify `sudo`.
- **Threat model** — protect the system with full-disk encryption and normal Linux account security. Face authentication is a convenience/login integration, not a substitute for disk encryption or physical security.

## Documentation

- [GDM integration guide](docs/GDM_INTEGRATION.md)
- [Gaze documentation](https://gaze.gundulabs.com)
- [Changelog](CHANGELOG.md)

## License

See [LICENSE](LICENSE).
