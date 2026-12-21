# FaceLock

> [!WARNING]
> **Project status: WORK IN PROGRESS (WIP)**
>
> FaceLock-for-Dynabook is actively under development. Features, interfaces, and experimental components may change. The current release provides visual face recognition status only; it cannot authenticate users or unlock the system. Experimental PAD is research-only and is not validated for real-world authentication. Fingerprint and password login remain the supported authentication methods.

**Application:** FaceLock
**Project / repository:** FaceLock-for-Dynabook
**Command and service prefix:** `facelock`

FaceLock is a local face-recognition **status display** for Linux lock screens.
It uses an IR camera with OpenCV YuNet detection and SFace recognition, and
reports one of four visual states. It does **not** unlock your screen, does not
touch PAM, and is not an authentication mechanism.

The project directory is `/home/shan/FaceLock-for-Dynabook`. Existing enrollment
data and ONNX models are preserved and copied, never moved or deleted.

---

## What FaceLock does

- Runs a background recognition engine (`facelock-ir.service`).
- Filters dark IR pulse frames and keeps a short monotonic identity grace.
- Shows recognition state in hyprlock. `SIM` is the raw SFace cosine similarity
  (not a calibrated probability); the decision threshold is 0.70.

| Engine state | Lock-screen text |
|---|---|
| `IDENTITY_MATCH` | `IDENTITY MATCHED` |
| `UNKNOWN` | `UNKNOWN PERSON` |
| `VERIFYING` | `VERIFYING IDENTITY` |
| `NO_FACE` | `LOOKING FOR FACE` |

- Writes status to `~/.local/share/facelock/status-ir.json` and, for backwards
  compatibility, to `~/.local/share/aegis-face/status-ir.json`.
- Keeps fingerprint and password authentication exactly as before.

## Experimental 2D-IR PAD (non-authenticating)

FaceLock includes an **EXPERIMENTAL** software PAD research module for the built-in 2D GREY IR camera (`04f2:b6f0`, `/dev/video2`). It computes weak liveness/spoof-suspicion signals (temporal consistency, landmark motion/blink/pose proxies, optical-flow when available, IR/texture stats, randomized challenge planning) and exposes:

```sh
facelock pad-check --json --experimental
facelock pad-evaluate --json --benchmark
facelock pad-evaluate --json --camera --device /dev/video2 --frames 10 --seconds 3
```

`--camera` captures a short bounded real-IR sequence, converts genuine frames to
validated `FrameObservation` objects using YuNet, and reports the experimental
decision with `authenticates: false`. It does not save frames, does not store
landmarks, and reports missing face/landmark/optical-flow signals explicitly.

This is **not** hardware-backed PAD and **not** an authentication decision. Real-world FAR/FRR are NOT MEASURED.

## What FaceLock does NOT do

- It does not implement face unlock.
- It does not modify PAM services.
- It does not patch GDM, SDDM or Noctalia Greeter.
- It does not treat any status file as proof of identity.
- It does not treat experimental PAD output as authentication evidence.

See `SECURITY.md` and `GREETER_INTEGRATION.md`.

---

## Requirements

- Arch Linux / CachyOS, Debian / Ubuntu, or Fedora.
- Python 3 with `venv` and `pip`.
- OpenCV with YuNet/SFace ONNX models (installed by the installer).
- `v4l2-ctl` (v4l-utils) for camera detection.
- An IR camera; development host uses `/dev/video2`.

## Install

From the project directory:

```sh
cd ~/FaceLock-for-Dynabook
./install.sh --dry-run          # review actions first
./install.sh                    # asks before installing anything
```

Non-interactive / CI:

```sh
./install.sh --yes
```

Useful overrides:

```sh
FACELOCK_DATA_DIR=~/.local/share/facelock ./install.sh
FACELOCK_BIN_DIR=~/.local/bin ./install.sh
FACELOCK_PYTHON=/path/to/python ./install.sh
```

The installer detects the distribution and package manager, asks consent before
installing dependencies, creates an isolated venv, copies enrollment data if
needed, detects cameras, writes config only when absent (or with `--force`),
configures hyprlock only when detected, and installs the user service and
desktop launcher.

## Update

```sh
cd ~/FaceLock-for-Dynabook
./update.sh
```

Updates preserve enrollment, config and the venv. The service is restarted only
if it was active before.

## Uninstall

```sh
./uninstall.sh --dry-run
./uninstall.sh --keep-data      # default: keep enrollment/config
./uninstall.sh --purge-data --yes   # explicitly delete FaceLock data
```

A rollback manifest is written to
`~/.local/share/facelock/uninstall-rollback.json`. hyprlock config is restored
from its `.facelock-bak-*` backup when a FaceLock marker is present.

---

## Daily use

```sh
facelock status                 # one line
facelock status --watch         # live output
facelock status --json          # raw status
facelock camera-check           # list cameras and IR candidates
facelock camera-info --json     # read-only V4L2/USB metadata for one device
facelock camera-test --json     # bounded camera read test, no face detection
facelock verify --json          # bounded visual-only recognition check
facelock config-check --json    # read-only config/data validation
facelock service-status --json  # read-only user service state
facelock diag                   # diagnostics (alias: diagnostics)
facelock migrate                # re-run data migration (non-destructive)
facelock enroll --force         # intentionally overwrite enrollment
```

All commands are visual-only. `verify` never unlocks the session; `camera-test`,
`verify`, and `pad-evaluate --camera` are frame- and time-bounded and release the
camera lease on exit.

See `INSTALL.md`, `TROUBLESHOOTING.md`, `DEVELOPMENT.md`,
`HARDWARE_LIMITATIONS.md`, `PAD_ANALYSIS.md`, `SECURITY.md`, and `CHANGELOG.md`.

Lock with the FaceLock camera lifecycle:

```sh
facelock lock                   # runs hyprlock; camera stops on exit
```

On Hyprland the `Super+L` binding now runs `facelock lock`. The old
`~/FaceLock-for-Dynabook/lock-launcher.sh` remains as a compatibility shim.

## Tests

```sh
cd ~/FaceLock-for-Dynabook
./tests/run_all.sh
```

This runs Python compilation, the legacy state tests (12 tests), all FaceLock unit & security tests (139 tests, including enrollment persistence, status-file, camera-lease/identity, PAM fail-closed and PAD regressions), a clean-capable C auth build/protocol test, and shell syntax checks. Individual suites can also be run with
`python -m unittest discover -s tests -v`.

---

## Integration status

| Target | Visual status | Real face authentication |
|---|---|---|
| hyprlock (Hyprland) | Supported | Not supported (status only) |
| Generic lock screen reading a text file | Partial | Not supported |
| Noctalia Greeter 1.7.2 (greetd) | Unsupported | Not implemented |
| GDM | Unsupported | Not implemented |
| SDDM themes | Cosmetic only | Not implemented |

## Security limitations

FaceLock is not secure authentication. A user-writable status file can be
forged; no privileged authenticator is installed; experimental PAD is isolated
and non-authenticating; the 2D IR camera has no verified depth or hardware
liveness channel. Face authentication is **disabled**, the auth protocol has no
ALLOW result, and every policy decision fails closed. Fingerprint and password
remain available. See `SECURITY.md` and `HARDWARE_LIMITATIONS.md` for the design
requirements and hardware limits that would need to change before considering
real face unlock.
