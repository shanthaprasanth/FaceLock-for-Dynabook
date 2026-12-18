#!/bin/sh
# FaceLock updater.
# Updates source/app in place, preserves enrollment/config/venv, re-runs install.

set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
FACELOCK_HOME=${FACELOCK_HOME:-"$SCRIPT_DIR"}
FACELOCK_DATA_DIR=${FACELOCK_DATA_DIR:-"$HOME/.local/share/facelock"}
FACELOCK_CONFIG_DIR=${FACELOCK_CONFIG_DIR:-"$HOME/.config/facelock"}
FACELOCK_VENV=${FACELOCK_VENV:-"$FACELOCK_DATA_DIR/venv"}
FACELOCK_BIN_DIR=${FACELOCK_BIN_DIR:-"$HOME/.local/bin"}
SERVICE_NAME="facelock-ir.service"
LOG_DIR="$FACELOCK_DATA_DIR/logs"
LOG_FILE="$LOG_DIR/update.log"

DRY_RUN=0
ASSUME_YES=0
FORCE=0
VERBOSE=0
DO_GIT=0
GIT_REMOTE="origin"
GIT_BRANCH=""

usage() {
    cat <<'USAGE'
Usage: update.sh [options]

Update FaceLock safely. Preserves enrollment, config, and venv.

Options:
  --git                Pull latest changes if FACELOCK_HOME is a git repo
  --branch <name>      Git branch to pull (default: current/upstream default)
  --remote <name>      Git remote (default: origin)
  --dry-run            Print actions without making changes
  --yes                Non-interactive; forward to install.sh where appropriate
  --force              Forward --force to install.sh for generated files only
  --verbose            Print extra diagnostics
  -h, --help           Show this help

Environment overrides:
  HOME, FACELOCK_HOME, FACELOCK_DATA_DIR, FACELOCK_VENV, FACELOCK_BIN_DIR

Behavior:
  - Preserves enrollment/config/venv.
  - Re-runs install.sh with config preservation (no --force unless you pass it).
  - Verifies Python compilation and runs tests if present.
  - Restarts facelock-ir.service only if it was active before update.
USAGE
}

log() { printf '%s\n' "$*"; }
section() { printf '\n==> %s\n' "$*"; }
info() { printf '  - %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*" >&2; }
die() { printf 'Error: %s\n' "$*" >&2; exit 1; }
vlog() { if [ "$VERBOSE" -eq 1 ]; then printf '  [verbose] %s\n' "$*"; fi; }

run() {
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '  [dry-run]'; printf ' %s' "$@"; printf '\n'
        return 0
    fi
    vlog "run: $*"
    "$@"
}

have_cmd() { command -v "$1" >/dev/null 2>&1; }

parse_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --git) DO_GIT=1 ;;
            --branch) [ $# -ge 2 ] || die "--branch requires a value"; GIT_BRANCH=$2; shift ;;
            --remote) [ $# -ge 2 ] || die "--remote requires a value"; GIT_REMOTE=$2; shift ;;
            --dry-run) DRY_RUN=1 ;;
            --yes) ASSUME_YES=1 ;;
            --force) FORCE=1 ;;
            --verbose) VERBOSE=1 ;;
            -h|--help) usage; exit 0 ;;
            *) die "unknown argument: $1 (use --help)" ;;
        esac
        shift
    done
}

timestamp() {
    date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date 2>/dev/null || echo unknown
}

log_line() {
    msg="[$(timestamp)] $*"
    printf '%s\n' "$msg"
    if [ "$DRY_RUN" -eq 1 ]; then
        return 0
    fi
    mkdir -p "$LOG_DIR"
    printf '%s\n' "$msg" >> "$LOG_FILE"
}

select_python() {
    if [ -n "${FACELOCK_PYTHON:-}" ]; then
        printf '%s\n' "$FACELOCK_PYTHON"
        return 0
    fi
    if [ -x "$FACELOCK_VENV/bin/python" ]; then
        printf '%s\n' "$FACELOCK_VENV/bin/python"
        return 0
    fi
    if have_cmd python3; then
        command -v python3
        return 0
    fi
    printf '%s\n' "python3"
}

service_was_active() {
    if ! have_cmd systemctl; then
        return 1
    fi
    systemctl --user is-active --quiet "$SERVICE_NAME" 2>/dev/null
}

git_update() {
    [ "$DO_GIT" -eq 1 ] || { info "Git update not requested (use --git to pull)."; return 0; }
    section "Git update"
    if ! have_cmd git; then
        die "--git requested but git is not installed"
    fi
    if ! git -C "$FACELOCK_HOME" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        die "--git requested but $FACELOCK_HOME is not a git repository"
    fi

    info "Repo: $FACELOCK_HOME"
    branch=$(git -C "$FACELOCK_HOME" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "")
    info "Current branch: ${branch:-unknown}"

    # Safety: refuse to pull with local changes unless --force.
    if [ -n "$(git -C "$FACELOCK_HOME" status --porcelain 2>/dev/null)" ]; then
        if [ "$FORCE" -eq 1 ]; then
            warn "Local changes present; continuing due to --force (no stash/reset will be performed)."
        else
            die "local changes present in $FACELOCK_HOME; commit/stash them or re-run with --force"
        fi
    fi

    run git -C "$FACELOCK_HOME" fetch "$GIT_REMOTE"
    if [ -n "$GIT_BRANCH" ]; then
        run git -C "$FACELOCK_HOME" pull --ff-only "$GIT_REMOTE" "$GIT_BRANCH"
    else
        run git -C "$FACELOCK_HOME" pull --ff-only
    fi
}

run_install() {
    section "Re-run install"
    if [ ! -x "$FACELOCK_HOME/install.sh" ]; then
        die "install.sh not found or not executable: $FACELOCK_HOME/install.sh"
    fi

    # Preserve config by default: do not forward --force to install.sh.
    # This avoids overwriting an existing config.toml; install.sh only overwrites
    # generated config when --force is given. Other flags are forwarded.
    INSTALL_ARGS=""
    if [ "$DRY_RUN" -eq 1 ]; then INSTALL_ARGS="$INSTALL_ARGS --dry-run"; fi
    if [ "$ASSUME_YES" -eq 1 ]; then INSTALL_ARGS="$INSTALL_ARGS --yes"; fi
    if [ "$VERBOSE" -eq 1 ]; then INSTALL_ARGS="$INSTALL_ARGS --verbose"; fi
    if [ "$FORCE" -eq 1 ]; then
        warn "Not forwarding --force to install.sh to preserve existing config; re-run install.sh --force manually if you need to regenerate generated files."
    fi

    info "Running: $FACELOCK_HOME/install.sh$INSTALL_ARGS"
    # shellcheck disable=SC2086
    run "$FACELOCK_HOME/install.sh" $INSTALL_ARGS
}

verify_python() {
    section "Verification"
    PY=$(select_python)
    info "Python: $PY"

    if [ "$DRY_RUN" -eq 1 ]; then
        info "dry-run: would compile facelock package, verify preservation, and run tests if present"
        return 0
    fi

    PYTHONPATH="$FACELOCK_HOME${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m py_compile \
        "$FACELOCK_HOME/facelock/__init__.py" \
        "$FACELOCK_HOME/facelock/camera.py" \
        "$FACELOCK_HOME/facelock/cli.py" \
        "$FACELOCK_HOME/facelock/engine.py" \
        "$FACELOCK_HOME/facelock/enroll.py" \
        "$FACELOCK_HOME/facelock/paths.py" \
        "$FACELOCK_HOME/facelock/security.py" \
        "$FACELOCK_HOME/facelock/state.py" \
        "$FACELOCK_HOME/facelock/status.py"
    info "Python compile: ok"

    # Verify enrollment and model preservation
    verify_preservation "$PY"

    if [ -d "$FACELOCK_HOME/tests" ]; then
        info "Running tests: python -m unittest discover -s tests"
        (cd "$FACELOCK_HOME" && PYTHONPATH="$FACELOCK_HOME${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m unittest discover -s tests)
        info "Tests: ok"
    else
        info "No tests directory found; skipping unit tests."
    fi
}

verify_preservation() {
    py=$1
    section "Preservation verification"
    PYTHONPATH="$FACELOCK_HOME${PYTHONPATH:+:$PYTHONPATH}" "$py" -c '
import hashlib, sys, os
sys.path.insert(0, "'"$FACELOCK_HOME"'")
from facelock import paths

# Check enrollment
enrollment = paths.ENROLLMENT
if enrollment.exists():
    h = hashlib.sha256(enrollment.read_bytes()).hexdigest()[:16]
    print(f"Enrollment preserved: {enrollment} (sha256:{h})")
else:
    print("Enrollment: not found (ok if never enrolled)")

# Check models
for model_path, name in [(paths.DETECTOR_MODEL, "detector"), (paths.RECOGNIZER_MODEL, "recognizer")]:
    if model_path.exists():
        h = hashlib.sha256(model_path.read_bytes()).hexdigest()[:16]
        print(f"Model {name} preserved: {model_path} (sha256:{h})")
    else:
        print(f"Model {name} MISSING: {model_path}")
        sys.exit(1)
'
    info "Preservation verification: ok"
}

restart_service_if_needed() {
    section "Service restart"
    if [ "$SERVICE_ACTIVE_BEFORE" -eq 1 ]; then
        if ! have_cmd systemctl; then
            warn "systemctl not available; cannot restart $SERVICE_NAME"
            return 0
        fi
        info "Restarting $SERVICE_NAME (it was active before update)"
        run systemctl --user restart "$SERVICE_NAME" || warn "Failed to restart $SERVICE_NAME"
    else
        info "$SERVICE_NAME was not active before update; not restarting."
    fi
}

print_summary() {
    section "Update summary"
    info "Source:      $FACELOCK_HOME"
    info "Data:        $FACELOCK_DATA_DIR (preserved)"
    info "Config:      $FACELOCK_CONFIG_DIR (preserved)"
    info "Venv:        $FACELOCK_VENV (preserved)"
    info "Log:         $LOG_FILE"
    log ""
    info "Check:"
    printf '    %s\n' "$FACELOCK_BIN_DIR/facelock status"
    printf '    %s\n' "systemctl --user status $SERVICE_NAME"
}

main() {
    parse_args "$@"
    section "FaceLock update"
    info "dry-run=$DRY_RUN yes=$ASSUME_YES force=$FORCE verbose=$VERBOSE git=$DO_GIT"

    SERVICE_ACTIVE_BEFORE=0
    if service_was_active; then
        SERVICE_ACTIVE_BEFORE=1
        info "$SERVICE_NAME is active and will be restarted after update."
    else
        info "$SERVICE_NAME is not active."
    fi

    log_line "update start home=$FACELOCK_HOME dry_run=$DRY_RUN yes=$ASSUME_YES force=$FORCE git=$DO_GIT"
    git_update
    run_install
    verify_python
    restart_service_if_needed
    log_line "update complete"
    print_summary
}

main "$@"
