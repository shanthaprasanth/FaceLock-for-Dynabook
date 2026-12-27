#!/usr/bin/env bash
# FaceLock-for-Dynabook Installer
# Reliable IR face-login integration using Gaze for Dynabook Portégé X40-J

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=facelock/common.sh
source "${PROJECT_DIR}/facelock/common.sh"

DRY_RUN="false"
CHECK_ONLY="false"
INSTALL_DEPS="false"
FORCE="false"
DM_OVERRIDE=""

usage() {
    cat <<EOF
FaceLock-for-Dynabook Installer v${FACELOCK_VERSION}

Usage: $0 [OPTIONS]

Options:
  --dry-run             Simulate installation without modifying system files
  --check               Run hardware, OS, Gaze, and DM compatibility report only
  --install-deps        Install missing helper packages (e.g. pamtester, v4l-utils)
  --dm <greetd|gdm|sddm> Override detected display manager
  --force               GDM only: back up and replace an invalid unmanaged gdm-face
                        (never overrides package ownership or symlink refusal)
  -h, --help            Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN="true"; shift ;;
        --check) CHECK_ONLY="true"; shift ;;
        --install-deps) INSTALL_DEPS="true"; shift ;;
        --force) FORCE="true"; shift ;;
        --dm)
            DM_OVERRIDE="${2:-}"
            case "$DM_OVERRIDE" in
                greetd|gdm|sddm) ;;
                *)
                    log_err "Invalid display manager override: '${DM_OVERRIDE}'. Allowed: greetd, gdm, sddm."
                    exit 2
                    ;;
            esac
            shift 2
            ;;
        -h|--help) usage; exit 0 ;;
        *)
            log_err "Unknown option: $1"
            usage
            exit 2
            ;;
    esac
done

ROLLBACK_ARMED="false"
on_error() {
    local exit_code=$?
    if [[ "$ROLLBACK_ARMED" == "true" && "$DRY_RUN" == "false" ]]; then
        log_warn "Installation failed (exit $exit_code). Rolling back FaceLock changes..."
        "${PROJECT_DIR}/scripts/restore.sh" --rollback || true
    fi
    exit "$exit_code"
}
trap on_error ERR

# Initialize safe defaults before running detection scripts
OS_ID="unknown"
OS_PRETTY_NAME="unknown"
OS_VERSION_ID=""
OS_FAMILY="unknown"
PKG_MANAGER="unknown"
PAM_DIR="$(root_path "/etc/pam.d")"
PAM_SECURITY_DIR="/usr/lib/security"
OS_SUPPORTED="false"
SUPPORT_TIER="unsupported"

SYS_VENDOR=""
PRODUCT_NAME=""
PRODUCT_SKU=""
DMI_MATCH="false"
CAMERA_USB_ID="04f2:b6f0"
CAMERA_USB_FOUND="false"
IR_DEVICE=""
IR_DEVICE_NAME=""
IR_DEVICE_READABLE="false"
HW_SUPPORTED="false"

DM_NAME="unknown"
DM_PAM_SERVICE=""
DM_PAM_FILE=""
DM_GREETER=""
DM_DETECTED_BY=""
DM_SUPPORTED="false"

# 1. Detect OS (exit code 1 means unsupported OS, >1 or empty output means detection failure)
OS_RC=0
OS_ENV="$("${PROJECT_DIR}/scripts/detect-os.sh" --env)" || OS_RC=$?
if [[ -z "$OS_ENV" || "$OS_RC" -gt 1 ]]; then
    log_err "OS detection failed (exit $OS_RC)."
    exit 1
fi
eval "$OS_ENV"

# 2. Detect Hardware (exit code 1 means unsupported hardware, >1 or empty output means detection failure)
HW_RC=0
HW_ENV="$("${PROJECT_DIR}/scripts/detect-hardware.sh" --env)" || HW_RC=$?
if [[ -z "$HW_ENV" || "$HW_RC" -gt 1 ]]; then
    log_err "Hardware detection failed (exit $HW_RC)."
    exit 1
fi
eval "$HW_ENV"

# 3. Detect Display Manager
DM_RC=0
if [[ -n "$DM_OVERRIDE" ]]; then
    DM_ENV="$(FACELOCK_MOCK_DM="$DM_OVERRIDE" "${PROJECT_DIR}/scripts/detect-display-manager.sh" --env)" || DM_RC=$?
else
    DM_ENV="$("${PROJECT_DIR}/scripts/detect-display-manager.sh" --env)" || DM_RC=$?
fi
if [[ -z "$DM_ENV" || "$DM_RC" -gt 1 ]]; then
    log_err "Display manager detection failed (exit $DM_RC)."
    exit 1
fi
eval "$DM_ENV"

# 4. Detect Gaze & Version
GAZE_BIN="${FACELOCK_MOCK_GAZE_BIN:-$(command -v gaze 2>/dev/null || true)}"
GAZE_INSTALLED="false"
GAZE_VERSION=""
GAZE_VERSION_OK="false"

if [[ -n "$GAZE_BIN" && -x "$GAZE_BIN" ]]; then
    GAZE_INSTALLED="true"
    GAZE_VERSION="$("$GAZE_BIN" --version 2>/dev/null | awk '{print $2}' | head -n1 || true)"
    if [[ -n "$GAZE_VERSION" ]]; then
        if python3 - "$GAZE_VERSION" "0.7.0" <<'PY'
import sys
def ver(s):
    return tuple(int(x) for x in s.split("-")[0].split(".")[:3])
sys.exit(0 if ver(sys.argv[1]) >= ver(sys.argv[2]) else 1)
PY
        then
            GAZE_VERSION_OK="true"
        fi
    fi
fi

# 5. Check pam_gaze.so availability
PAM_GAZE_PATH=""
for candidate in \
    "$(root_path "${PAM_SECURITY_DIR}/pam_gaze.so")" \
    "$(root_path "/usr/lib/security/pam_gaze.so")" \
    "$(root_path "/lib/security/pam_gaze.so")" \
    "$(root_path "/usr/lib64/security/pam_gaze.so")" \
    "$(root_path "/lib/x86_64-linux-gnu/security/pam_gaze.so")"; do
    if [[ -f "$candidate" ]]; then
        PAM_GAZE_PATH="$candidate"
        break
    fi
done

# 6. Check Gaze daemon status
GAZED_STATUS="unknown"
if [[ -n "${FACELOCK_MOCK_SYSTEMCTL:-}" ]]; then
    GAZED_STATUS="$FACELOCK_MOCK_SYSTEMCTL"
elif command -v systemctl >/dev/null 2>&1; then
    if systemctl is-active --quiet gazed 2>/dev/null; then
        GAZED_STATUS="active"
    elif systemctl is-enabled --quiet gazed 2>/dev/null; then
        GAZED_STATUS="enabled-inactive"
    else
        GAZED_STATUS="inactive-or-no-systemd"
    fi
fi

# 7. Check Gaze liveness config (fail-closed strict TOML parsing)
GAZE_CFG="$(root_path "/etc/gaze/config.toml")"
LIVENESS_ENABLED="missing_or_unreadable"
GAZE_CFG_IR=""
if [[ -r "$GAZE_CFG" ]]; then
    LIVENESS_ENABLED="$(python3 - "$GAZE_CFG" <<'PY'
import sys
import tomllib
from pathlib import Path

try:
    data = tomllib.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
except Exception:
    print("malformed")
    sys.exit(0)

liveness = data.get("liveness")
if not isinstance(liveness, dict) or "enabled" not in liveness:
    print("missing")
    sys.exit(0)

val = liveness["enabled"]
if type(val) is bool:
    print("true" if val else "false")
else:
    print("invalid_type")
PY
)"
    GAZE_CFG_IR="$(python3 - "$GAZE_CFG" <<'PY'
import sys
import tomllib
from pathlib import Path

try:
    data = tomllib.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    ir = data.get("cameras", {}).get("ir", "")
    if isinstance(ir, str):
        print(ir)
except Exception:
    pass
PY
)"
fi

# 8. Check face enrollment (non-destructive)
FACE_ENROLLED="unknown"
if [[ "$GAZE_INSTALLED" == "true" ]]; then
    if "$GAZE_BIN" list-faces >/dev/null 2>&1; then
        if "$GAZE_BIN" list-faces 2>/dev/null | grep -qiE "[a-z0-9]"; then
            FACE_ENROLLED="true"
        else
            FACE_ENROLLED="false"
        fi
    fi
fi

# Print Compatibility Report
echo "============================================================"
echo " FaceLock-for-Dynabook Compatibility Report (v${FACELOCK_VERSION})"
echo "============================================================"
echo " OS Distribution    : ${OS_PRETTY_NAME:-$OS_ID} (${OS_ID}, tier=${SUPPORT_TIER})"
echo " Package Manager    : ${PKG_MANAGER}"
echo " Hardware Match     : ${HW_SUPPORTED} (${SYS_VENDOR:-?} / ${PRODUCT_NAME:-?})"
echo " Chicony Camera     : ${CAMERA_USB_ID} found=${CAMERA_USB_FOUND}"
echo " IR Video Node      : ${IR_DEVICE:-not found} (access=${IR_DEVICE_READABLE})"
echo " Display Manager    : ${DM_NAME} (service=${DM_PAM_SERVICE:-n/a}, supported=${DM_SUPPORTED})"
[[ -n "$DM_GREETER" ]] && echo " Greeter            : ${DM_GREETER}"
echo " Gaze Installed     : ${GAZE_INSTALLED} (version=${GAZE_VERSION:-n/a}, ok=${GAZE_VERSION_OK})"
echo " PAM Module         : ${PAM_GAZE_PATH:-not found}"
echo " Gaze Daemon        : ${GAZED_STATUS}"
echo " Gaze Liveness      : ${LIVENESS_ENABLED}"
echo " Gaze Config IR     : ${GAZE_CFG_IR:-unset}"
echo " Face Enrolled      : ${FACE_ENROLLED}"
echo "============================================================"

if [[ "$CHECK_ONLY" == "true" ]]; then
    exit 0
fi

# Validate prerequisites
if [[ "$OS_SUPPORTED" != "true" ]]; then
    log_err "Unsupported Linux distribution: ${OS_ID}. Supported: Arch, CachyOS, Fedora, openSUSE, Debian, Ubuntu."
    exit 1
fi

if [[ "$HW_SUPPORTED" != "true" ]]; then
    log_err "Unsupported hardware. FaceLock-for-Dynabook is strictly for Dynabook Portégé X40-J with Chicony USB camera 04f2:b6f0."
    exit 1
fi

if [[ "$DM_SUPPORTED" != "true" ]]; then
    log_err "No supported display manager detected (supported: greetd, GDM, SDDM)."
    exit 1
fi

if [[ "$GAZE_INSTALLED" != "true" || "$GAZE_VERSION_OK" != "true" ]]; then
    log_err "Gaze >= 0.7.0 is required but not found (found=${GAZE_VERSION:-none})."
    log_err "FaceLock does not silently install Gaze from untrusted sources. Please install Gaze 0.7.0+ from its official package/source first."
    exit 1
fi

if [[ -z "$PAM_GAZE_PATH" ]]; then
    log_err "PAM module pam_gaze.so not found in ${PAM_SECURITY_DIR} or standard security directories."
    exit 1
fi

if [[ "$LIVENESS_ENABLED" != "true" ]]; then
    log_err "Gaze liveness check failed (status=${LIVENESS_ENABLED}) in ${GAZE_CFG}. FaceLock requires [liveness] enabled = true and will not weaken or modify Gaze settings."
    exit 1
fi

if [[ "$INSTALL_DEPS" == "true" && "$DRY_RUN" == "false" ]]; then
    missing_pkgs=()
    command -v pamtester >/dev/null 2>&1 || missing_pkgs+=("pamtester")
    command -v v4l2-ctl >/dev/null 2>&1 || missing_pkgs+=("v4l-utils")
    if [[ ${#missing_pkgs[@]} -gt 0 ]]; then
        log_info "Installing missing helper packages via ${PKG_MANAGER}: ${missing_pkgs[*]}"
        case "$PKG_MANAGER" in
            pacman) sudo pacman -S --needed --noconfirm "${missing_pkgs[@]}" ;;
            dnf) sudo dnf install -y "${missing_pkgs[@]}" ;;
            zypper) sudo zypper install -y "${missing_pkgs[@]}" ;;
            apt) sudo apt-get update && sudo apt-get install -y "${missing_pkgs[@]}" ;;
        esac
    fi
fi

if [[ "$DRY_RUN" == "false" && ! -w "$(root_path "/etc/pam.d")" ]]; then
    log_err "Root privileges are required to modify $(root_path "/etc/pam.d"). Run with sudo or use --dry-run."
    exit 1
fi

ADAPTER="${PROJECT_DIR}/integrations/${DM_NAME}/adapter.sh"
if [[ ! -x "$ADAPTER" && ! -f "$ADAPTER" ]]; then
    log_err "Missing display manager adapter: $ADAPTER"
    exit 1
fi

ROLLBACK_ARMED="true"
[[ "$FORCE" == "true" ]] && export FACELOCK_FORCE_GDM_OVERWRITE="true"
if [[ "$DRY_RUN" == "true" ]]; then
    bash "$ADAPTER" --dry-run
    log_dry "Dry-run complete. No files were modified."
else
    bash "$ADAPTER"
    log_ok "FaceLock-for-Dynabook installation complete for ${DM_NAME} on ${OS_PRETTY_NAME:-$OS_ID}."
    log_info "Password and fingerprint authentication (if configured) have been preserved."
    if [[ "$FACE_ENROLLED" != "true" ]]; then
        log_warn "No enrolled face confirmed yet. Run 'gaze add-face' (or 'sudo gaze setup') before testing login."
    fi
    log_info "Test PAM authentication safely with: pamtester ${DM_PAM_SERVICE} \"\$USER\" authenticate"
fi
ROLLBACK_ARMED="false"
