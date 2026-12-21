# Development guide

## Layout

- `facelock/` — canonical Python package: camera, engine, enrollment, paths,
  state/status, CLI, production-style PAD boundary, experimental PAD research
- `auth/` — deny-only native PAM/daemon prototype and protocol; not installed
- `bin/` — user launchers
- `services/` — user systemd unit (manual/on-demand only)
- `applications/` — desktop entry template
- `tests/` — canonical test suite and runner
- `models/` — YuNet + SFace ONNX models (tracked project assets)
- legacy `aegis_*.py` files and `.bak*` files — preserved history, not used by
  the canonical launchers

## Run the full suite

```sh
./tests/run_all.sh
```

This runs Python compilation, the legacy state suite, all `tests/` unit and
security suites, the C auth build/protocol test, and shell syntax checks. For a
clean C rebuild use `make -C auth clean && make -C auth all test`.

Individual suites:

```sh
~/aegis-face-env/bin/python -m unittest discover -s tests -v
~/aegis-face-env/bin/python -m unittest tests.test_cli -v
```

The environment variable `FACELOCK_PYTHON` selects the interpreter used by
`tests/run_all.sh`, `bin/facelock`, and `bin/facelock-lock`.

## CLI conventions

- Every command is visual-only; none authenticates.
- `--json` emits a single JSON object with stable keys.
- Read-only commands (`camera-info`, `config-check`, `service-status`, `diag`)
  do not open the camera, start services, or write state.
- Bounded commands (`camera-test`, `verify`, `pad-evaluate --camera`) enforce
  frame and time caps and release the camera lease on exit.
- Exit codes: `0` success, `1` operational failure/fail-closed result, `2`
  invalid argument or unsupported device path.

## Safe hardware testing

```sh
facelock camera-info --device /dev/video2 --json
facelock camera-test --device /dev/video2 --frames 12 --seconds 2 --json
facelock pad-evaluate --json --camera --device /dev/video2 --frames 8 --seconds 2
```

Never bypass the camera lease. After testing, confirm no engine or verifier
process remains and that no capture device is held.

## Security boundaries to preserve

1. `FACE_AUTH_ENABLED = False`; `face_auth_decision()` always returns `DENY`.
2. Status JSON is display-only and user-writable; it is never auth evidence.
3. Experimental PAD results permanently expose `authenticates=false` and have
   no import path into `auth/`, the engine, or the policy layer.
4. The C protocol has no `ALLOW` result. `FL_PAD_PASS` is rejected in responses.
5. No installer or updater step edits PAM, installs `pam_facelock.so`, or
   enables a privileged daemon.
6. Regression tests must cover any change near these boundaries.

## Adding tests

- Use mocks for cameras, systemd, and filesystem paths; no test may require a
  real camera or privileged service.
- Authentication tests only assert denial, fallback, and fail-closed behavior.
- Add a regression test for every security defect fixed.

## Release checks before publishing

```sh
./tests/run_all.sh
./install.sh --dry-run --yes
./uninstall.sh --dry-run --yes
./update.sh --dry-run --yes
git diff --check
git status --short
```

Do not commit, push, or stage files automatically. Do not include biometric
templates, captures, personal images, local venvs, or secrets in a release.
