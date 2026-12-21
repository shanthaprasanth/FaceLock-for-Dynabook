# Installing FaceLock

FaceLock is a **local visual status companion**. Installation never modifies PAM,
never installs a privileged authenticator, and never enables face authentication.

## Supported environment

- CachyOS / Arch Linux (primary development target), Debian/Ubuntu, or Fedora
- Python 3 with `venv` and `pip`
- OpenCV with YuNet + SFace ONNX models
- `v4l2-ctl` from `v4l-utils` for camera discovery
- An IR camera; the development host uses `/dev/video2` (`04f2:b6f0`, interface `02`)

Hyprlock integration is applied only when a hyprlock config is detected.

## Review before installing

```sh
cd ~/FaceLock-for-Dynabook
./install.sh --dry-run
```

The dry run is non-destructive. It prints every planned action and creates no
directories, symlinks, config files, or service units.

## Install

```sh
./install.sh            # interactive consent for each system-level change
./install.sh --yes      # non-interactive / CI
```

Useful overrides:

```sh
FACELOCK_DATA_DIR=~/.local/share/facelock ./install.sh
FACELOCK_BIN_DIR=~/.local/bin ./install.sh
FACELOCK_PYTHON=/path/to/python ./install.sh
FACELOCK_OS_RELEASE=/path/to/os-release ./install.sh
```

`FACELOCK_PYTHON` must already provide `cv2` and `numpy`. Otherwise the installer
creates an isolated venv at `$FACELOCK_DATA_DIR/venv`.

Generated files:

- `~/.local/bin/facelock*` launchers
- `~/.config/facelock/config.toml` (written only when absent, or with `--force`)
- `~/.config/systemd/user/facelock-ir.service` (installed but **not enabled**)
- `~/.local/share/applications/facelock.desktop`
- a marked visual-status block in hyprlock config, when detected

Existing enrollment data is copied from `~/.local/share/aegis-face/` only when
the FaceLock copy is missing. Nothing is moved or deleted. Existing config is
backed up before `--force` overwrites a generated file.

## Verify the install

```sh
facelock --version
facelock camera-info --device /dev/video2 --json
facelock config-check --json
./tests/run_all.sh
```

The camera should remain closed after `camera-info`; use the bounded
`camera-test` command if a short capture is needed.

## Update

```sh
./update.sh --dry-run
./update.sh                    # preserves enrollment, config and venv
./update.sh --git --yes        # only with a clean working tree
```

The updater restarts `facelock-ir.service` only if it was already active.

## Uninstall

```sh
./uninstall.sh --dry-run
./uninstall.sh --keep-data --yes             # default: keep enrollment/config
./uninstall.sh --purge-data --yes            # explicit data removal
```

A rollback manifest is written to
`~/.local/share/facelock/uninstall-rollback.json`. Only FaceLock-managed files
are removed; fingerprint and password authentication are untouched.

## Manual steps that are intentionally never automated

- Installing `pam_facelock.so` into `/etc/security` or editing `/etc/pam.d/*`
- Installing or enabling `facelock-auth.service`
- Setting `enabled = true` in an authentication config
- Any change to fingerprint or password authentication

See `SECURITY.md` and `SECURITY_AUTH_DESIGN.md` before considering any of these.
