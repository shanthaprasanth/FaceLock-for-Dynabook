# Troubleshooting FaceLock

FaceLock only displays visual status. A failed check should stay `DENY`,
`UNAVAILABLE`, or `OFFLINE`; it must never be "fixed" by treating a status file,
camera frame, or experimental PAD result as authentication evidence.

## Camera is busy or cannot open

Symptoms: `CAMERA_BUSY`, `CAMERA_ERROR`, or no frames from `camera-test`.

```sh
facelock camera-info --device /dev/video2 --json
facelock camera-test --device /dev/video2 --frames 6 --seconds 2 --json
facelock service-status --json
```

- Only one process may hold `~/.local/share/facelock/camera.lock`.
- `facelock lock` stops an active `facelock-ir.service` before starting the
  engine, and stops the engine when the lock screen exits.
- `facelock-ir.service` is intentionally not enabled by the installer.
- Do not delete `camera.lock`: `flock` depends on the inode staying stable.

## `cv2` / `numpy` import fails

The system `python3` may not have OpenCV. Use the project launcher, which
resolves the venv or the existing development environment:

```sh
~/FaceLock-for-Dynabook/bin/facelock camera-check
```

Override with `FACELOCK_PYTHON=/path/to/python` when needed.

## Models or enrollment missing

```sh
facelock config-check --json
facelock migrate
facelock enroll --headless          # only if no enrollment exists
```

`config-check` is read-only. Migration copies legacy data and never deletes it.
`enroll --force` intentionally overwrites the local visual enrollment template.

## Status looks stale or says OFFLINE

The engine writes `STOPPED` on shutdown. `facelock status` marks a status file
stale after the configured staleness window. Start the engine deliberately with
`facelock lock` or `facelock engine`; do not write the status file by hand.

## Experimental PAD reports UNAVAILABLE or DENY

This is expected on the Dynabook 2D IR sensor. The camera provides GREY frames
and pulsed IR illumination but no depth stream or hardware-attested liveness.
`EXPERIMENTAL_PAD_PASS` is still `authenticates=false`.

Use:

```sh
facelock pad-check --json --experimental --device /dev/video2
facelock pad-evaluate --json --camera --device /dev/video2 --frames 8 --seconds 2
```

Real-world FAR/FRR are NOT MEASURED.

## Installer problems

- Run `./install.sh --dry-run --yes` first.
- Set `FACELOCK_OS_RELEASE` when testing another distribution.
- Use `--force` only for generated FaceLock config/unit/launcher files.
- If a hyprlock edit looks wrong, restore the `.facelock-bak-*` backup or run
  `./uninstall.sh --keep-data --yes`, which removes only the marked block.
- If a partial install occurred, `uninstall.sh --keep-data --yes` is recoverable
  and preserves enrollment/config.

## Authentication questions

FaceLock does not unlock the screen. If the lock screen accepts fingerprint or
password, that is the existing PAM stack working as before. No FaceLock PAM
module or daemon is installed or enabled. Do not add one without the review in
`SECURITY.md` and `SECURITY_AUTH_DESIGN.md`.
