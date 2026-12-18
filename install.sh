#!/bin/sh
# FaceLock installer (local, non-root, no PAM changes).
# Safe to run twice. Supports dry-run and explicit consent.

set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# Tests can point this at a fixture; production uses the real os-release.
OS_RELEASE_FILE=${FACELOCK_OS_RELEASE:-/etc/os-release}
FACELOCK_HOME=${FACELOCK_HOME:-"$SCRIPT_DIR"}
FACELOCK_DATA_DIR=${FACELOCK_DATA_DIR:-"$HOME/.local/share/facelock"}
FACELOCK_CONFIG_DIR=${FACELOCK_CONFIG_DIR:-"$HOME/.config/facelock"}
FACELOCK_VENV=${FACELOCK_VENV:-"$FACELOCK_DATA_DIR/venv"}
FACELOCK_BIN_DIR=${FACELOCK_BIN_DIR:-"$HOME/.local/bin"}
FACELOCK_APP_DIR="$FACELOCK_DATA_DIR/app"
SYSTEMD_USER_DIR="$HOME/.config/systemd/user"
APPLICATIONS_DIR="$HOME/.local/share/applications"
LEGACY_ENROLLMENT="$HOME/.local/share/aegis-face/face-ir.npz"
NEW_ENROLLMENT="$FACELOCK_DATA_DIR/face-ir.npz"
CONFIG_FILE="$FACELOCK_CONFIG_DIR/config.toml"
SERVICE_NAME="facelock-ir.service"

DRY_RUN=0
ASSUME_YES=0
FORCE=0
VERBOSE=0

usage() {
    cat <<'USAGE'
Usage: install.sh [options]

Install FaceLock locally (visual face status, not authentication).

Options:
  --dry-run            Print actions without making changes
  --yes                Non-interactive; consent to prompted actions
  --force              Overwrite generated FaceLock config/unit/launcher files only
  --verbose            Print extra diagnostics
  -h, --help           Show this help

Environment overrides:
  HOME                 User home directory
  FACELOCK_HOME        Source directory (default: directory containing this script)
  FACELOCK_DATA_DIR    Data directory (default: ~/.local/share/facelock)
  FACELOCK_VENV        Python venv path (default: $FACELOCK_DATA_DIR/venv)
  FACELOCK_BIN_DIR     User bin directory (default: ~/.local/bin)
  FACELOCK_PYTHON      Use an existing Python interpreter instead of creating a venv

Safety:
  - No PAM/greeter/authentication changes.
  - Never moves or deletes legacy enrollment/models.
  - Copies legacy enrollment to the new path only when missing.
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

run_sh() {
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '  [dry-run] sh -c %s\n' "$1"
        return 0
    fi
    vlog "sh: $1"
    sh -c "$1"
}

confirm() {
    prompt=$1
    if [ "$ASSUME_YES" -eq 1 ]; then
        info "auto-yes: $prompt"
        return 0
    fi
    if [ ! -t 0 ]; then
        warn "non-interactive shell; refusing without --yes: $prompt"
        return 1
    fi
    printf '  ? %s [y/N] ' "$prompt"
    read -r ans || return 1
    case "$ans" in
        y|Y|yes|YES) return 0 ;;
        *) return 1 ;;
    esac
}

have_cmd() { command -v "$1" >/dev/null 2>&1; }

parse_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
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

detect_distro() {
    DISTRO_ID="unknown"
    DISTRO_LIKE=""
    DISTRO_NAME="Unknown Linux"
    if [ -r "$OS_RELEASE_FILE" ]; then
        # shellcheck disable=SC1090
        . "$OS_RELEASE_FILE"
        DISTRO_ID=${ID:-unknown}
        DISTRO_LIKE=${ID_LIKE:-}
        DISTRO_NAME=${PRETTY_NAME:-$DISTRO_ID}
    fi

    PKG_MANAGER=""
    case " $DISTRO_ID $DISTRO_LIKE " in
        *" arch "*|*" cachyos "*|*" manjaro "*|*" endeavouros "*|*" artix "*)
            PKG_MANAGER="pacman" ;;
        *" debian "*|*" ubuntu "*|*" linuxmint "*|*" pop "*)
            PKG_MANAGER="apt" ;;
        *" fedora "*|*" rhel "*|*" centos "*)
            PKG_MANAGER="dnf" ;;
        *)
            PKG_MANAGER="" ;;
    esac
}

pkg_install_cmd() {
    # Prints a command for the detected package manager and requested logical packages.
    need_python=$1
    need_venv=$2
    need_opencv=$3
    need_v4l=$4
    case "$PKG_MANAGER" in
        pacman)
            pkgs=""
            [ "$need_python" -eq 1 ] && pkgs="$pkgs python"
            [ "$need_opencv" -eq 1 ] && pkgs="$pkgs python-opencv"
            [ "$need_v4l" -eq 1 ] && pkgs="$pkgs v4l-utils"
            # venv/pip are provided by python on Arch
            [ -n "$pkgs" ] && printf 'sudo pacman -S --needed%s\n' "$pkgs"
            ;;
        apt)
            pkgs=""
            [ "$need_python" -eq 1 ] && pkgs="$pkgs python3"
            [ "$need_venv" -eq 1 ] && pkgs="$pkgs python3-venv python3-pip"
            [ "$need_opencv" -eq 1 ] && pkgs="$pkgs python3-opencv"
            [ "$need_v4l" -eq 1 ] && pkgs="$pkgs v4l-utils"
            if [ -n "$pkgs" ]; then
                printf 'sudo apt-get update && sudo apt-get install -y%s\n' "$pkgs"
            fi
            ;;
        dnf)
            pkgs=""
            [ "$need_python" -eq 1 ] && pkgs="$pkgs python3 python3-pip"
            [ "$need_opencv" -eq 1 ] && pkgs="$pkgs python3-opencv"
            [ "$need_v4l" -eq 1 ] && pkgs="$pkgs v4l-utils"
            [ -n "$pkgs" ] && printf 'sudo dnf install -y%s\n' "$pkgs"
            ;;
        *)
            printf '# Unsupported distro: install python3, venv/pip, opencv+numpy for python, v4l2-utils manually\n'
            ;;
    esac
}

check_deps() {
    section "Dependency check"
    info "Distro: $DISTRO_NAME (id=$DISTRO_ID, like=$DISTRO_LIKE)"
    if [ -n "$PKG_MANAGER" ]; then
        info "Package manager: $PKG_MANAGER"
    else
        warn "Unsupported/unknown distro package manager. You may install dependencies manually."
    fi

    NEED_PYTHON=0
    NEED_VENV=0
    NEED_OPENCV=0
    NEED_V4L=0
    MISSING=""

    if have_cmd python3; then
        info "python3: $(command -v python3)"
    else
        warn "python3: missing"
        NEED_PYTHON=1
        MISSING="$MISSING python3"
    fi

    if have_cmd python3; then
        if python3 -c 'import venv' >/dev/null 2>&1; then
            info "python3 venv: ok"
        else
            warn "python3 venv module: missing"
            NEED_VENV=1
            MISSING="$MISSING python3-venv"
        fi
        if python3 -c 'import cv2, numpy' >/dev/null 2>&1; then
            info "python3 opencv+numpy: ok"
        elif [ -n "${FACELOCK_PYTHON:-}" ] && "$FACELOCK_PYTHON" -c 'import cv2, numpy' >/dev/null 2>&1; then
            info "FACELOCK_PYTHON opencv+numpy: ok ($FACELOCK_PYTHON)"
        elif [ -x "$FACELOCK_VENV/bin/python" ] && "$FACELOCK_VENV/bin/python" -c 'import cv2, numpy' >/dev/null 2>&1; then
            info "venv opencv+numpy: ok ($FACELOCK_VENV)"
        elif [ -x "$HOME/aegis-face-env/bin/python" ] && "$HOME/aegis-face-env/bin/python" -c 'import cv2, numpy' >/dev/null 2>&1; then
            info "aegis-face-env opencv+numpy: ok"
        else
            warn "python3 opencv+numpy: missing (can also be installed in venv via pip)"
            NEED_OPENCV=1
            MISSING="$MISSING python3-opencv"
        fi
    fi

    if have_cmd v4l2-ctl; then
        info "v4l2-ctl: $(command -v v4l2-ctl)"
    else
        warn "v4l2-ctl: missing"
        NEED_V4L=1
        MISSING="$MISSING v4l2-utils"
    fi

    if [ -z "$MISSING" ]; then
        info "All required dependencies are present."
        return 0
    fi

    INSTALL_CMD=$(pkg_install_cmd "$NEED_PYTHON" "$NEED_VENV" "$NEED_OPENCV" "$NEED_V4L")
    log ""
    warn "Missing dependencies:$MISSING"
    if [ -n "$INSTALL_CMD" ]; then
        info "Suggested install command:"
        printf '    %s\n' "$INSTALL_CMD"
    fi

    if [ -z "$PKG_MANAGER" ]; then
        if confirm "Continue anyway because dependencies may already be installed in a nonstandard way?"; then
            return 0
        fi
        die "unsupported distro and missing dependencies; install manually then re-run"
    fi

    if confirm "Install missing system packages now using the detected package manager?"; then
        case "$PKG_MANAGER" in
            pacman)
                # shellcheck disable=SC2086
                run sudo pacman -S --needed $(pkg_names_pacman)
                ;;
            apt)
                run_sh "sudo apt-get update && sudo apt-get install -y $(pkg_names_apt)"
                ;;
            dnf)
                # shellcheck disable=SC2086
                run sudo dnf install -y $(pkg_names_dnf)
                ;;
        esac
    else
        warn "Continuing without installing system packages (may fail later)."
    fi
}

pkg_names_pacman() {
    pkgs=""
    [ "$NEED_PYTHON" -eq 1 ] && pkgs="$pkgs python"
    [ "$NEED_OPENCV" -eq 1 ] && pkgs="$pkgs python-opencv"
    [ "$NEED_V4L" -eq 1 ] && pkgs="$pkgs v4l-utils"
    printf '%s' "${pkgs# }"
}

pkg_names_apt() {
    pkgs=""
    [ "$NEED_PYTHON" -eq 1 ] && pkgs="$pkgs python3"
    [ "$NEED_VENV" -eq 1 ] && pkgs="$pkgs python3-venv python3-pip"
    [ "$NEED_OPENCV" -eq 1 ] && pkgs="$pkgs python3-opencv"
    [ "$NEED_V4L" -eq 1 ] && pkgs="$pkgs v4l-utils"
    printf '%s' "${pkgs# }"
}

pkg_names_dnf() {
    pkgs=""
    [ "$NEED_PYTHON" -eq 1 ] && pkgs="$pkgs python3 python3-pip"
    [ "$NEED_OPENCV" -eq 1 ] && pkgs="$pkgs python3-opencv"
    [ "$NEED_V4L" -eq 1 ] && pkgs="$pkgs v4l-utils"
    printf '%s' "${pkgs# }"
}

ensure_dirs() {
    section "Directories"
    for d in "$FACELOCK_DATA_DIR" "$FACELOCK_CONFIG_DIR" "$FACELOCK_BIN_DIR" "$SYSTEMD_USER_DIR" "$APPLICATIONS_DIR"; do
        if [ -d "$d" ]; then
            vlog "exists: $d"
        else
            info "create: $d"
            run mkdir -p "$d"
        fi
    done
}

python_can_run_facelock() {
    py=$1
    # Check cv2+numpy and that the source package is importable.
    if [ ! -x "$py" ] && ! have_cmd "$py"; then
        return 1
    fi
    PYTHONPATH="$FACELOCK_HOME${PYTHONPATH:+:$PYTHONPATH}" "$py" -c 'import cv2, numpy; import facelock.cli' >/dev/null 2>&1
}

setup_python() {
    section "Python environment"
    if [ -n "${FACELOCK_PYTHON:-}" ]; then
        info "FACELOCK_PYTHON is set: $FACELOCK_PYTHON"
        if python_can_run_facelock "$FACELOCK_PYTHON"; then
            info "Existing Python is usable."
            SELECTED_PYTHON="$FACELOCK_PYTHON"
            return 0
        fi
        die "FACELOCK_PYTHON was provided but cannot import cv2/numpy/facelock: $FACELOCK_PYTHON"
    fi

    if [ -x "$FACELOCK_VENV/bin/python" ]; then
        if python_can_run_facelock "$FACELOCK_VENV/bin/python"; then
            info "Existing venv is usable: $FACELOCK_VENV"
            SELECTED_PYTHON="$FACELOCK_VENV/bin/python"
            return 0
        fi
        warn "Existing venv is present but not usable: $FACELOCK_VENV"
    fi

    if [ -x "$HOME/aegis-face-env/bin/python" ]; then
        if python_can_run_facelock "$HOME/aegis-face-env/bin/python"; then
            info "Reusing existing compatible Python environment: $HOME/aegis-face-env"
            SELECTED_PYTHON="$HOME/aegis-face-env/bin/python"
            return 0
        fi
    fi

    info "Creating isolated venv: $FACELOCK_VENV"
    run mkdir -p "$(dirname -- "$FACELOCK_VENV")"
    if have_cmd python3; then
        run python3 -m venv "$FACELOCK_VENV"
    else
        die "python3 not found; cannot create venv"
    fi

    VENV_PY="$FACELOCK_VENV/bin/python"
    if [ "$DRY_RUN" -eq 1 ]; then
        info "Would verify cv2+numpy inside venv; missing deps are fatal."
        SELECTED_PYTHON="$VENV_PY"
        return 0
    fi

    if "$VENV_PY" -c 'import cv2, numpy' >/dev/null 2>&1; then
        info "Venv python can import cv2+numpy."
        SELECTED_PYTHON="$VENV_PY"
        return 0
    fi

    warn "cv2/numpy not importable inside the new venv."
    PIP_CMD="$VENV_PY -m pip install --upgrade pip && $VENV_PY -m pip install opencv-python-headless"
    info "Suggested command:"
    printf '    %s\n' "$PIP_CMD"
    if confirm "Install opencv-python-headless into the venv now?"; then
        run "$VENV_PY" -m pip install --upgrade pip
        run "$VENV_PY" -m pip install opencv-python-headless
    else
        die "cv2/numpy are required. Install python-opencv system package or allow pip install, then re-run."
    fi

    if "$VENV_PY" -c 'import cv2, numpy' >/dev/null 2>&1; then
        info "Venv python is ready."
        SELECTED_PYTHON="$VENV_PY"
    else
        die "Venv still cannot import cv2+numpy after pip install. Install python-opencv system package and re-run."
    fi
}

is_source_live_checkout() {
    # Treat an existing source checkout as live (do not copy). This includes the
    # common case where the user runs install.sh from the project directory.
    # A live checkout has the core directories AND is a git repository OR has a
    # project marker file (DEV_PLAN.md).
    [ -d "$FACELOCK_HOME/facelock" ] && [ -d "$FACELOCK_HOME/bin" ] && [ -d "$FACELOCK_HOME/models" ] && \
        ( [ -d "$FACELOCK_HOME/.git" ] || [ -f "$FACELOCK_HOME/DEV_PLAN.md" ] )
}

copy_tree_no_clobber_models() {
    src=$1
    dst=$2
    if [ ! -d "$src" ]; then
        return 0
    fi
    run mkdir -p "$dst"
    # Copy files, but never overwrite existing model files.
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '  [dry-run] copy %s -> %s (models preserved)\n' "$src" "$dst"
        return 0
    fi
    for item in "$src"/* "$src"/.[!.]* "$src"/..?*; do
        [ -e "$item" ] || continue
        base=$(basename -- "$item")
        if [ -d "$item" ]; then
            mkdir -p "$dst/$base"
            # recurse with shell
            ( copy_tree_no_clobber_models "$item" "$dst/$base" )
        else
            if [ -f "$dst/$base" ]; then
                case "$dst/$base" in
                    */models/*.onnx)
                        vlog "keep existing model: $dst/$base"
                        ;;
                    *)
                        cp -p "$item" "$dst/$base"
                        ;;
                esac
            else
                cp -p "$item" "$dst/$base"
            fi
        fi
    done
}

install_app_files() {
    section "Application files"
    if [ ! -d "$FACELOCK_HOME/facelock" ] || [ ! -d "$FACELOCK_HOME/bin" ]; then
        die "FACELOCK_HOME does not look like a FaceLock source dir: $FACELOCK_HOME"
    fi

    info "Source: $FACELOCK_HOME"
    info "Data:   $FACELOCK_DATA_DIR"

    # Preserve enrollment: copy legacy only if new missing.
    if [ -f "$NEW_ENROLLMENT" ]; then
        info "Enrollment present: $NEW_ENROLLMENT (kept)"
    elif [ -f "$LEGACY_ENROLLMENT" ]; then
        info "Copy legacy enrollment to new path (no move/delete): $LEGACY_ENROLLMENT -> $NEW_ENROLLMENT"
        run mkdir -p "$FACELOCK_DATA_DIR"
        run cp -p "$LEGACY_ENROLLMENT" "$NEW_ENROLLMENT"
    else
        info "No enrollment found yet (run 'facelock enroll' after install)."
    fi

    # If source is already the live checkout (git repo with core dirs), skip copying.
    if is_source_live_checkout; then
        info "Using source checkout in place (no copy): $FACELOCK_HOME"
        APP_HOME="$FACELOCK_HOME"
    else
        # Detached/staged source: copy package+models+bin into app dir.
        info "Copying FaceLock app files to: $FACELOCK_APP_DIR"
        run mkdir -p "$FACELOCK_APP_DIR"
        copy_tree_no_clobber_models "$FACELOCK_HOME/facelock" "$FACELOCK_APP_DIR/facelock"
        copy_tree_no_clobber_models "$FACELOCK_HOME/bin" "$FACELOCK_APP_DIR/bin"
        copy_tree_no_clobber_models "$FACELOCK_HOME/models" "$FACELOCK_APP_DIR/models"
        if [ -d "$FACELOCK_HOME/services" ]; then
            copy_tree_no_clobber_models "$FACELOCK_HOME/services" "$FACELOCK_APP_DIR/services"
        fi
        APP_HOME="$FACELOCK_APP_DIR"
    fi

    # Never overwrite enrollment/models by copy logic above; models are only copied when missing.
    if [ "$VERBOSE" -eq 1 ]; then
        info "App home: $APP_HOME"
    fi
}

link_bin() {
    target=$1
    link=$2
    if [ -L "$link" ]; then
        current=$(readlink "$link" 2>/dev/null || true)
        if [ "$current" = "$target" ]; then
            info "ok: $link -> $target"
            return 0
        fi
        if [ "$FORCE" -eq 1 ]; then
            warn "replacing symlink (forced): $link -> $target"
            run ln -sfn "$target" "$link"
            return 0
        fi
        die "refusing to replace existing symlink $link (points to $current); use --force"
    elif [ -e "$link" ]; then
        if [ "$FORCE" -eq 1 ]; then
            warn "replacing existing file (forced): $link"
            run rm -f "$link"
            run ln -s "$target" "$link"
            return 0
        fi
        die "refusing to overwrite existing file $link; use --force"
    else
        info "link: $link -> $target"
        run ln -s "$target" "$link"
    fi
}

install_bins() {
    section "CLI commands"
    for name in facelock facelock-lock facelock-status facelock-enroll facelock-camera-check; do
        src="$APP_HOME/bin/$name"
        if [ ! -f "$src" ]; then
            die "missing source command: $src"
        fi
        run chmod 755 "$src"
        link_bin "$src" "$FACELOCK_BIN_DIR/$name"
    done

    # Make sure FACELOCK_BIN_DIR is on PATH for future shells; do not mutate shell rc files.
    case ":${PATH:-}:" in
        *:"$FACELOCK_BIN_DIR":*) info "PATH already includes $FACELOCK_BIN_DIR" ;;
        *) warn "$FACELOCK_BIN_DIR is not in PATH for this shell. Add it to your shell profile if needed." ;;
    esac
}

write_config_file() {
    index=$1
    tmp="$CONFIG_FILE.tmp.$$"
    if [ "$DRY_RUN" -eq 1 ]; then
        if [ -f "$CONFIG_FILE" ]; then
            printf '  [dry-run] backup existing %s\n' "$CONFIG_FILE"
        fi
        printf '  [dry-run] write %s with camera index %s\n' "$CONFIG_FILE" "$index"
        return 0
    fi
    if [ -f "$CONFIG_FILE" ]; then
        ts=$(date +%Y%m%d%H%M%S 2>/dev/null || echo now)
        cp -p "$CONFIG_FILE" "$CONFIG_FILE.bak-$ts"
        info "backed up config: $CONFIG_FILE.bak-$ts"
    fi
    umask 077
    cat > "$tmp" <<CFG
# FaceLock configuration
# This file controls local visual recognition only. It does NOT enable authentication.

[camera]
index = $index
prefer_ir = true
CFG
    mv "$tmp" "$CONFIG_FILE"
    info "wrote config: $CONFIG_FILE"
}

configure_camera() {
    section "Camera detection"
    # Use the source package directly for detection.
    CAM_JSON=""
    if [ -n "${SELECTED_PYTHON:-}" ] && python_can_run_facelock "$SELECTED_PYTHON"; then
        CAM_JSON=$(PYTHONPATH="$FACELOCK_HOME${PYTHONPATH:+:$PYTHONPATH}" "$SELECTED_PYTHON" -m facelock.cli camera-check-json 2>/dev/null || true)
    fi

    if [ -z "$CAM_JSON" ]; then
        warn "Could not run camera-check-json (python/opencv may be unavailable)."
        warn "You can configure camera later by editing $CONFIG_FILE"
        return 0
    fi

    # Print human-friendly list.
    PYTHONPATH="$FACELOCK_HOME${PYTHONPATH:+:$PYTHONPATH}" "$SELECTED_PYTHON" -m facelock.cli camera-check || true

    # Use the package's choose_camera logic to select the best IR camera consistently.
    BEST_INDEX=$(PYTHONPATH="$FACELOCK_HOME${PYTHONPATH:+:$PYTHONPATH}" "$SELECTED_PYTHON" -c '
import json, sys
sys.path.insert(0, "'"$FACELOCK_HOME"'")
from facelock.camera import detect_cameras, choose_camera, read_camera_config
cams = detect_cameras()
config = read_camera_config()
# No explicit index from config; let choose_camera apply prefer_ir logic
idx = choose_camera(config=config, cameras=cams)
print(idx)
' 2>/dev/null || true)

    if [ -z "$BEST_INDEX" ]; then
        warn "No camera candidates detected."
        return 0
    fi

    if [ -f "$CONFIG_FILE" ] && [ "$FORCE" -ne 1 ]; then
        info "Config exists; not overwriting: $CONFIG_FILE (use --force to regenerate)"
        return 0
    fi

    if [ "$FORCE" -eq 1 ] && [ -f "$CONFIG_FILE" ]; then
        if ! confirm "Overwrite existing FaceLock config at $CONFIG_FILE?"; then
            info "Keeping existing config."
            return 0
        fi
    fi

    CHOSEN="$BEST_INDEX"
    if [ "$ASSUME_YES" -eq 1 ]; then
        info "Auto-selected camera index: $CHOSEN"
    else
        if [ -t 0 ]; then
            printf '  ? Camera index to use [%s]: ' "$BEST_INDEX"
            read -r ans || ans=""
            if [ -n "$ans" ]; then
                case "$ans" in
                    *[!0-9]*) warn "Invalid camera index '$ans'; using $BEST_INDEX" ;;
                    *) CHOSEN="$ans" ;;
                esac
            fi
        else
            info "Non-interactive: selecting camera index $CHOSEN"
        fi
    fi

    write_config_file "$CHOSEN"
}

detect_desktop() {
    section "Desktop/session detection"
    DESKTOP="${XDG_CURRENT_DESKTOP:-}"
    SESSION="${DESKTOP_SESSION:-}"
    DM="${XDG_SESSION_DESKTOP:-}"
    info "XDG_CURRENT_DESKTOP=${DESKTOP:-<unset>}"
    info "DESKTOP_SESSION=${SESSION:-<unset>}"
    info "XDG_SESSION_DESKTOP=${DM:-<unset>}"

    IS_HYPRLAND=0
    case "$(printf '%s %s %s' "$DESKTOP" "$SESSION" "$DM" | tr '[:upper:]' '[:lower:]')" in
        *hyprland*) IS_HYPRLAND=1 ;;
    esac
    if [ "$IS_HYPRLAND" -eq 1 ]; then
        info "Hyprland detected."
    else
        info "Hyprland not detected; will not modify hyprlock configuration."
    fi
}

configure_hyprlock() {
    [ "$IS_HYPRLAND" -eq 1 ] || return 0
    section "Hyprlock integration (visual status only)"

    if ! have_cmd hyprlock && [ ! -d "$HOME/.config/hypr" ]; then
        info "hyprlock/config not found; skipping."
        return 0
    fi

    HYPR_CONF="$HOME/.config/hypr/hyprlock.conf"
    if [ ! -f "$HYPR_CONF" ]; then
        info "No $HYPR_CONF found; skipping hyprlock integration."
        info "If you use hyprlock, add a label that runs: $FACELOCK_BIN_DIR/facelock-status"
        return 0
    fi

    if grep -q "facelock-status\|# FaceLock visual status" "$HYPR_CONF" 2>/dev/null; then
        if [ "$FORCE" -ne 1 ]; then
            info "Hyprlock already contains a FaceLock marker; leaving unchanged (use --force to reapply)."
            return 0
        fi
        if ! confirm "Reapply FaceLock hyprlock label in $HYPR_CONF (backup will be created)?"; then
            info "Keeping existing hyprlock config."
            return 0
        fi
    else
        info "Hyprlock config found: $HYPR_CONF"
        info "Proposed change: add a FaceLock status label that runs '$FACELOCK_BIN_DIR/facelock-status'."
        info "No PAM/authentication settings will be changed."
        if ! confirm "Apply FaceLock visual status label to hyprlock config?"; then
            info "Skipped hyprlock integration."
            return 0
        fi
    fi

    TS=$(date +%Y%m%d%H%M%S 2>/dev/null || echo now)
    BAK="$HYPR_CONF.facelock-bak-$TS"
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '  [dry-run] backup %s -> %s\n' "$HYPR_CONF" "$BAK"
        printf '  [dry-run] add/replace FaceLock label block in %s\n' "$HYPR_CONF"
        return 0
    fi

    cp -p "$HYPR_CONF" "$BAK"
    info "Backup: $BAK"

    TMP="$HYPR_CONF.facelock-tmp.$$"
    # Remove previous FaceLock-managed block if present, then append a clean block.
    awk '
      BEGIN {skip=0}
      /^# BEGIN FACELOCK VISUAL STATUS$/ {skip=1; next}
      /^# END FACELOCK VISUAL STATUS$/ {skip=0; next}
      skip==0 {print}
    ' "$HYPR_CONF" > "$TMP"

    cat >> "$TMP" <<HYPR

# BEGIN FACELOCK VISUAL STATUS
# FaceLock adds a local visual status label only. This is NOT authentication.
label {
    monitor =
    text = cmd[update:500] $FACELOCK_BIN_DIR/facelock-status
    color = rgba(255, 255, 255, 0.85)
    font_size = 18
    font_family = Sans
    position = 0, -120
    halign = center
    valign = center
}
# END FACELOCK VISUAL STATUS
HYPR

    mv "$TMP" "$HYPR_CONF"
    info "Updated hyprlock config (visual label only)."
}

install_systemd_unit() {
    section "User systemd service"
    SRC_UNIT="$APP_HOME/services/$SERVICE_NAME"
    DST_UNIT="$SYSTEMD_USER_DIR/$SERVICE_NAME"

    if [ ! -f "$SRC_UNIT" ]; then
        warn "Service unit not found in source: $SRC_UNIT (skipping)"
        return 0
    fi

    if [ -f "$DST_UNIT" ] && [ "$FORCE" -ne 1 ]; then
        # If it differs, do not overwrite silently.
        if cmp -s "$SRC_UNIT" "$DST_UNIT"; then
            info "Service unit already installed: $DST_UNIT"
        else
            warn "Service unit exists and differs: $DST_UNIT (use --force to update)"
        fi
    else
        if [ -f "$DST_UNIT" ] && [ "$FORCE" -eq 1 ]; then
            if ! confirm "Overwrite existing user unit $DST_UNIT?"; then
                info "Keeping existing unit."
            else
                info "Installing user unit: $DST_UNIT"
                run cp -p "$SRC_UNIT" "$DST_UNIT"
            fi
        else
            info "Installing user unit: $DST_UNIT"
            run cp -p "$SRC_UNIT" "$DST_UNIT"
        fi
    fi

    if ! have_cmd systemctl; then
        warn "systemctl not found; skipping daemon-reload/enable."
        return 0
    fi

    run systemctl --user daemon-reload || true
    info "Service unit installed for manual/on-demand use only (not enabled by default)."
    info "Lock-screen sessions manage the camera automatically via 'facelock lock'."
}

install_desktop_launcher() {
    section "Desktop launcher"
    DESKTOP_FILE="$APPLICATIONS_DIR/facelock.desktop"
    if [ -f "$DESKTOP_FILE" ] && [ "$FORCE" -ne 1 ]; then
        info "Desktop launcher exists; leaving unchanged: $DESKTOP_FILE"
        return 0
    fi
    if [ -f "$DESKTOP_FILE" ] && [ "$FORCE" -eq 1 ]; then
        if ! confirm "Overwrite existing desktop launcher $DESKTOP_FILE?"; then
            info "Keeping existing desktop launcher."
            return 0
        fi
    fi

    if [ "$DRY_RUN" -eq 1 ]; then
        printf '  [dry-run] write %s\n' "$DESKTOP_FILE"
        return 0
    fi

    tmp="$DESKTOP_FILE.tmp.$$"
    cat > "$tmp" <<DESK
[Desktop Entry]
Type=Application
Name=FaceLock
Comment=Local face recognition status (visual only, not authentication)
Exec=$FACELOCK_BIN_DIR/facelock status --watch
Terminal=true
Categories=Utility;Security;
Keywords=face;camera;lock;status;
StartupNotify=false
DESK
    mv "$tmp" "$DESKTOP_FILE"
    info "Installed desktop launcher: $DESKTOP_FILE"
}

print_summary() {
    section "Install summary"
    info "Source:      $APP_HOME"
    info "Data:        $FACELOCK_DATA_DIR"
    info "Config:      $CONFIG_FILE"
    info "Venv:        ${SELECTED_PYTHON:-<not set>}"
    info "Commands:    $FACELOCK_BIN_DIR/facelock*"
    log ""
    info "Useful commands:"
    printf '    %s\n' "$FACELOCK_BIN_DIR/facelock status"
    printf '    %s\n' "$FACELOCK_BIN_DIR/facelock status --watch"
    printf '    %s\n' "$FACELOCK_BIN_DIR/facelock camera-check"
    printf '    %s\n' "$FACELOCK_BIN_DIR/facelock diag"
    printf '    %s\n' "$FACELOCK_BIN_DIR/facelock enroll"
    printf '    %s\n' "$FACELOCK_BIN_DIR/facelock lock"
    printf '    %s\n' "$FACELOCK_HOME/update.sh"
    printf '    %s\n' "$FACELOCK_HOME/uninstall.sh --keep-data"
    log ""
    info "PAM / privileged auth (NOT installed or enabled automatically):"
    info "  Build C components locally: make -C $FACELOCK_HOME/auth all test"
    info "  See $FACELOCK_HOME/auth/pam_facelock.example, $FACELOCK_HOME/SECURITY.md, and $FACELOCK_HOME/PAD_ANALYSIS.md"
    log ""
    warn "FaceLock status is VISUAL ONLY. Face authentication remains DISABLED until PAD and security review pass."
}

main() {
    parse_args "$@"
    section "FaceLock install"
    info "dry-run=$DRY_RUN yes=$ASSUME_YES force=$FORCE verbose=$VERBOSE"
    detect_distro
    check_deps
    ensure_dirs
    setup_python
    install_app_files
    install_bins
    configure_camera
    detect_desktop
    configure_hyprlock
    install_systemd_unit
    install_desktop_launcher
    print_summary
}

main "$@"
