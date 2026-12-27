#!/usr/bin/env bash
# FaceLock-for-Dynabook Installer
# Reliable IR face-login integration using Gaze for Dynabook Portégé X40-J
#
# Gaze installation/verification is ALWAYS the first installation operation:
# preflight -> OS/arch -> Gaze install/verify -> Gaze config report ->
# hardware/DM detection -> FaceLock integration/validation/rollback -> final report.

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
                        (never installs Gaze or modifies the host)
  --check               Non-mutating hardware, OS, Gaze, and DM compatibility report
  --install-deps        Install missing helper packages (e.g. pamtester, v4l-utils)
  --dm <greetd|gdm|sddm> Override detected display manager
  --force               GDM only: back up and replace an invalid unmanaged gdm-face
                        (never overrides package ownership or symlink refusal)
  -h, --help            Show this help message

Gaze >= 0.7.0 is installed automatically via Gundu Labs' official installer
(--yes --no-pam) before any FaceLock integration step.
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
FINAL_REPORT_PRINTED="false"
COMPLETED_OPS=()
MANUAL_SETUP_ITEMS=()

print_final_report() {
    [[ "$FINAL_REPORT_PRINTED" == "true" ]] && return 0
    FINAL_REPORT_PRINTED="true"
    echo "============================================================"
    echo " FaceLock-for-Dynabook Final Report (v${FACELOCK_VERSION})"
    echo "============================================================"
    echo " Completed operations:"
    if (( ${#COMPLETED_OPS[@]} == 0 )); then
        echo "   - (none)"
    else
        local item
        for item in "${COMPLETED_OPS[@]}"; do
            echo "   - ${item}"
        done
    fi
    echo " Manual Gaze setup required (not performed automatically):"
    if (( ${#MANUAL_SETUP_ITEMS[@]} == 0 )); then
        echo "   - (none detected)"
    else
        local item
        for item in "${MANUAL_SETUP_ITEMS[@]}"; do
            echo "   - ${item}"
        done
    fi
    echo "============================================================"
}

on_error() {
    local exit_code=$?
    if [[ "$ROLLBACK_ARMED" == "true" && "$DRY_RUN" == "false" ]]; then
        log_warn "Installation failed (exit $exit_code). Rolling back FaceLock changes..."
        "${PROJECT_DIR}/scripts/restore.sh" --rollback || true
    fi
    print_final_report
    exit "$exit_code"
}
trap on_error ERR

fail_install() {
    log_err "$1"
    print_final_report
    exit 1
}

version_at_least() {
    python3 - "$1" "$2" <<'PY'
import sys

def ver(s):
    parts = s.split("-")[0].split(".")
    nums = []
    for part in parts[:3]:
        try:
            nums.append(int(part))
        except ValueError:
            nums.append(0)
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)

try:
    sys.exit(0 if ver(sys.argv[1]) >= ver(sys.argv[2]) else 1)
except Exception:
    sys.exit(1)
PY
}

detect_gaze() {
    GAZE_BIN="${FACELOCK_MOCK_GAZE_BIN:-$(command -v gaze 2>/dev/null || true)}"
    GAZE_INSTALLED="false"
    GAZE_VERSION=""
    GAZE_VERSION_OK="false"
    if [[ -n "$GAZE_BIN" && -x "$GAZE_BIN" ]]; then
        GAZE_INSTALLED="true"
        GAZE_VERSION="$("$GAZE_BIN" --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+(\.[0-9]+)?' | head -n1 || true)"
        if [[ -n "$GAZE_VERSION" ]] && version_at_least "$GAZE_VERSION" "0.7.0"; then
            GAZE_VERSION_OK="true"
        fi
    fi
}

detect_pam_gaze() {
    PAM_GAZE_PATH=""
    local candidate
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
}

gaze_cfg_state() {
    if [[ -L "$GAZE_CFG" ]]; then
        printf 'symlink'
    elif [[ -f "$GAZE_CFG" ]]; then
        printf 'file'
    elif [[ -e "$GAZE_CFG" ]]; then
        printf 'other'
    else
        printf 'absent'
    fi
}

snapshot_gaze_config() {
    GAZE_CFG_PRE_STATE="$(gaze_cfg_state)"
    GAZE_CFG_PRE_SHA=""
    GAZE_CFG_PRE_LINK=""
    GAZE_CFG_SNAPSHOT=""
    GAZE_CFG_SNAPSHOT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/facelock-gaze-cfg.XXXXXX")"
    if [[ "$GAZE_CFG_PRE_STATE" == "other" ]]; then
        fail_install "Unexpected Gaze configuration type at ${GAZE_CFG}; refusing to continue."
    fi
    if [[ -f "$GAZE_CFG" ]]; then
        GAZE_CFG_PRE_SHA="$(sha256sum "$GAZE_CFG" | awk '{print $1}')"
        if [[ "$GAZE_CFG_PRE_STATE" == "symlink" ]]; then
            GAZE_CFG_PRE_LINK="$(readlink "$GAZE_CFG")"
        fi
        GAZE_CFG_SNAPSHOT="${GAZE_CFG_SNAPSHOT_DIR}/config.toml"
        cp -p -- "$GAZE_CFG" "$GAZE_CFG_SNAPSHOT"
    fi
}

# Detect creation, deletion, replacement (including symlink target swaps), and
# any byte-for-byte content change to /etc/gaze/config.toml during installation.
verify_gaze_config_preserved() {
    local post_state
    post_state="$(gaze_cfg_state)"
    if [[ "$post_state" == "other" ]]; then
        fail_install "Gaze configuration ${GAZE_CFG} was replaced with an unsupported file type during Gaze installation; stopping before FaceLock integration."
    fi
    if [[ "$GAZE_CFG_PRE_STATE" == "absent" ]]; then
        if [[ "$post_state" != "absent" ]]; then
            fail_install "Gaze configuration ${GAZE_CFG} was created during Gaze installation; stopping before FaceLock integration."
        fi
        return 0
    fi
    if [[ "$post_state" == "absent" ]]; then
        fail_install "Existing Gaze configuration ${GAZE_CFG} was deleted during Gaze installation; stopping before FaceLock integration."
    fi
    if [[ "$post_state" != "$GAZE_CFG_PRE_STATE" ]]; then
        fail_install "Existing Gaze configuration ${GAZE_CFG} was replaced during Gaze installation; stopping before FaceLock integration."
    fi
    if [[ "$GAZE_CFG_PRE_STATE" == "symlink" ]]; then
        if [[ "$(readlink "$GAZE_CFG")" != "$GAZE_CFG_PRE_LINK" ]]; then
            fail_install "Existing Gaze configuration symlink ${GAZE_CFG} was replaced during Gaze installation; stopping before FaceLock integration."
        fi
    fi
    if ! cmp -s -- "$GAZE_CFG_SNAPSHOT" "$GAZE_CFG"; then
        fail_install "Existing Gaze configuration ${GAZE_CFG} changed during Gaze installation; stopping before FaceLock integration."
    fi
}

cleanup_gaze_snapshot() {
    if [[ -n "${GAZE_CFG_SNAPSHOT_DIR:-}" && -d "$GAZE_CFG_SNAPSHOT_DIR" ]]; then
        rm -rf -- "$GAZE_CFG_SNAPSHOT_DIR"
    fi
}
trap cleanup_gaze_snapshot EXIT

# Initialize safe defaults before running detection scripts
OS_ID="unknown"
OS_PRETTY_NAME="unknown"
OS_VERSION_ID=""
OS_FAMILY="unknown"
HOST_ARCH="unknown"
PKG_MANAGER="unknown"
PAM_DIR="$(root_path "/etc/pam.d")"
PAM_SECURITY_DIR="/usr/lib/security"
OS_SUPPORTED="false"
SUPPORT_TIER="unsupported"
GAZE_CFG="$(root_path "/etc/gaze/config.toml")"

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

GAZE_BIN=""
GAZE_INSTALLED="false"
GAZE_VERSION=""
GAZE_VERSION_OK="false"
GAZE_VERSION_BEFORE=""
GAZE_INSTALL_ACTION="none"
GAZE_CFG_PRE_STATE="absent"
GAZE_CFG_PRE_SHA=""
GAZE_CFG_PRE_LINK=""
GAZE_CFG_SNAPSHOT=""
GAZE_CFG_SNAPSHOT_DIR=""
PAM_GAZE_PATH=""
GAZED_STATUS="unknown"
LIVENESS_ENABLED="missing_or_unreadable"
GAZE_CFG_IR=""
FACE_ENROLLED="unknown"

# ---------------------------------------------------------------------------
# 1. Basic preflight checks (before any distribution/Gaze/hardware work)
# ---------------------------------------------------------------------------
require_cmd python3 || fail_install "python3 is required by the FaceLock installer."
if [[ "$DRY_RUN" == "false" && "$CHECK_ONLY" == "false" ]]; then
    if [[ "${EUID:-$(id -u)}" -ne 0 ]] && ! command -v sudo >/dev/null 2>&1 \
       && [[ -z "${FACELOCK_MOCK_GAZE_INSTALLER:-}" ]]; then
        fail_install "Root privileges or sudo are required for Gaze and PAM installation. Run with sudo or use --dry-run."
    fi
fi
COMPLETED_OPS+=("Basic preflight checks passed")

# ---------------------------------------------------------------------------
# 2. Detect Linux distribution and architecture
# ---------------------------------------------------------------------------
# Exit code 1 from detect-os.sh means unsupported OS (env is still printed).
OS_RC=0
OS_ENV="$("${PROJECT_DIR}/scripts/detect-os.sh" --env)" || OS_RC=$?
if [[ -z "$OS_ENV" || "$OS_RC" -gt 1 ]]; then
    fail_install "OS detection failed (exit $OS_RC)."
fi
eval "$OS_ENV"
HOST_ARCH="${FACELOCK_MOCK_HOST_ARCH:-$(uname -m 2>/dev/null || echo unknown)}"
COMPLETED_OPS+=("Detected Linux distribution ${OS_PRETTY_NAME:-$OS_ID} (${OS_ID}) on ${HOST_ARCH}")

# ---------------------------------------------------------------------------
# 3. Detect whether Gaze is already installed
# ---------------------------------------------------------------------------
detect_gaze
GAZE_VERSION_BEFORE="$GAZE_VERSION"

# ---------------------------------------------------------------------------
# 4. Install compatible Gaze (>= 0.7.0) FIRST if missing or outdated
#    Official method: curl -fsSL https://gaze.gundulabs.com/install.sh | sh
#    using --yes --no-pam to preserve existing PAM stacks.
#    Never downgrade an already compatible Gaze; never edit Gaze config.
# ---------------------------------------------------------------------------
if [[ "$GAZE_INSTALLED" != "true" || "$GAZE_VERSION_OK" != "true" ]]; then
    GAZE_INSTALL_ACTION="install_official"
    if [[ "$DRY_RUN" == "true" || "$CHECK_ONLY" == "true" ]]; then
        log_dry "Would install Gaze >= 0.7.0 via the official installer (--yes --no-pam) before FaceLock integration."
        COMPLETED_OPS+=("Dry-run/check-only: simulated official Gaze installation; no system files modified")
        MANUAL_SETUP_ITEMS+=("Run 'sudo ./install.sh' so the installer installs Gaze >= 0.7.0 automatically before FaceLock integration")
        print_final_report
        exit 0
    fi

    snapshot_gaze_config

    log_info "Gaze is missing or below 0.7.0 (found=${GAZE_VERSION:-none}); installing Gaze first via official installer..."
    install_rc=0
    bash "${PROJECT_DIR}/scripts/install-gaze.sh" || install_rc=$?
    if [[ "$install_rc" -ne 0 ]]; then
        fail_install "Official Gaze installation failed (exit ${install_rc}). FaceLock integration was NOT started."
    fi
    COMPLETED_OPS+=("Installed/upgraded Gaze via official installer (--yes --no-pam)")

    # The official installer must not touch an existing Gaze configuration, and
    # must not create one when none existed before.
    verify_gaze_config_preserved
else
    COMPLETED_OPS+=("Detected existing compatible Gaze ${GAZE_VERSION} (installation skipped; no downgrade)")
fi

# ---------------------------------------------------------------------------
# 5. Verify Gaze installation and version; stop immediately on failure
# ---------------------------------------------------------------------------
detect_gaze
detect_pam_gaze
if [[ "$GAZE_INSTALLED" != "true" || "$GAZE_VERSION_OK" != "true" ]]; then
    fail_install "Gaze >= 0.7.0 verification failed (found=${GAZE_VERSION:-none}). Stopping before FaceLock integration."
fi
if [[ "$GAZE_INSTALL_ACTION" == "install_official" && -n "$GAZE_VERSION_BEFORE" ]]; then
    if ! version_at_least "$GAZE_VERSION" "$GAZE_VERSION_BEFORE"; then
        fail_install "Gaze version went backwards (${GAZE_VERSION_BEFORE} -> ${GAZE_VERSION}); refusing to downgrade."
    fi
fi
if [[ -z "$PAM_GAZE_PATH" ]]; then
    fail_install "PAM module pam_gaze.so not found in ${PAM_SECURITY_DIR} or standard security directories. Stopping before FaceLock integration."
fi
COMPLETED_OPS+=("Verified Gaze ${GAZE_VERSION} and PAM module ${PAM_GAZE_PATH}")

# ---------------------------------------------------------------------------
# 6. Check Gaze configuration and face enrollment (report only, never modify)
# ---------------------------------------------------------------------------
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

# Strict TOML parsing of /etc/gaze/config.toml (fail-closed, never writes).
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

if [[ "$LIVENESS_ENABLED" != "true" ]]; then
    MANUAL_SETUP_ITEMS+=("Enable liveness: run 'gaze config set liveness.enabled true' as your desktop user (FaceLock never modifies ${GAZE_CFG})")
fi
if [[ "$FACE_ENROLLED" != "true" ]]; then
    MANUAL_SETUP_ITEMS+=("Enroll your face as your desktop user: gaze setup (or gaze add-face default), then verify with gaze test")
fi
if [[ "$GAZED_STATUS" != "active" ]]; then
    MANUAL_SETUP_ITEMS+=("Start the Gaze daemon if needed: sudo systemctl enable --now gazed (status=${GAZED_STATUS})")
fi

# ---------------------------------------------------------------------------
# 7. Only AFTER Gaze passes installation/version checks, continue with
#    FaceLock hardware and display-manager detection.
# ---------------------------------------------------------------------------
HW_RC=0
HW_ENV="$("${PROJECT_DIR}/scripts/detect-hardware.sh" --env)" || HW_RC=$?
if [[ -z "$HW_ENV" || "$HW_RC" -gt 1 ]]; then
    fail_install "Hardware detection failed (exit $HW_RC)."
fi
eval "$HW_ENV"

DM_RC=0
if [[ -n "$DM_OVERRIDE" ]]; then
    DM_ENV="$(FACELOCK_MOCK_DM="$DM_OVERRIDE" "${PROJECT_DIR}/scripts/detect-display-manager.sh" --env)" || DM_RC=$?
else
    DM_ENV="$("${PROJECT_DIR}/scripts/detect-display-manager.sh" --env)" || DM_RC=$?
fi
if [[ -z "$DM_ENV" || "$DM_RC" -gt 1 ]]; then
    fail_install "Display manager detection failed (exit $DM_RC)."
fi
eval "$DM_ENV"
COMPLETED_OPS+=("Detected FaceLock hardware (${SYS_VENDOR:-?} / ${PRODUCT_NAME:-?}) and display manager ${DM_NAME}")

# Print Compatibility Report
echo "============================================================"
echo " FaceLock-for-Dynabook Compatibility Report (v${FACELOCK_VERSION})"
echo "============================================================"
echo " OS Distribution    : ${OS_PRETTY_NAME:-$OS_ID} (${OS_ID}, tier=${SUPPORT_TIER})"
echo " Architecture       : ${HOST_ARCH}"
echo " Package Manager    : ${PKG_MANAGER}"
echo " Hardware Match     : ${HW_SUPPORTED} (${SYS_VENDOR:-?} / ${PRODUCT_NAME:-?})"
echo " Chicony Camera     : ${CAMERA_USB_ID} found=${CAMERA_USB_FOUND}"
echo " IR Video Node      : ${IR_DEVICE:-not found} (access=${IR_DEVICE_READABLE})"
echo " Display Manager    : ${DM_NAME} (service=${DM_PAM_SERVICE:-n/a}, supported=${DM_SUPPORTED})"
[[ -n "$DM_GREETER" ]] && echo " Greeter            : ${DM_GREETER}"
echo " Gaze Install Action: ${GAZE_INSTALL_ACTION}"
echo " Gaze Installed     : ${GAZE_INSTALLED} (version=${GAZE_VERSION:-n/a}, ok=${GAZE_VERSION_OK})"
echo " PAM Module         : ${PAM_GAZE_PATH:-not found}"
echo " Gaze Daemon        : ${GAZED_STATUS}"
echo " Gaze Liveness      : ${LIVENESS_ENABLED}"
echo " Gaze Config IR     : ${GAZE_CFG_IR:-unset}"
echo " Face Enrolled      : ${FACE_ENROLLED}"
echo "============================================================"

if [[ "$CHECK_ONLY" == "true" ]]; then
    print_final_report
    exit 0
fi

# ---------------------------------------------------------------------------
# 8. Existing validation, backup, integration and rollback workflow
# ---------------------------------------------------------------------------
if [[ "$OS_SUPPORTED" != "true" ]]; then
    fail_install "Unsupported Linux distribution: ${OS_ID}. Supported: Arch, CachyOS, Fedora, openSUSE, Debian, Ubuntu."
fi

if [[ "$HW_SUPPORTED" != "true" ]]; then
    fail_install "Unsupported hardware. FaceLock-for-Dynabook is strictly for Dynabook Portégé X40-J with Chicony USB camera 04f2:b6f0."
fi

if [[ "$DM_SUPPORTED" != "true" ]]; then
    fail_install "No supported display manager detected (supported: greetd, GDM, SDDM)."
fi

if [[ "$GAZE_INSTALLED" != "true" || "$GAZE_VERSION_OK" != "true" ]]; then
    fail_install "Gaze >= 0.7.0 is required but not verified (found=${GAZE_VERSION:-none})."
fi

if [[ "$LIVENESS_ENABLED" != "true" ]]; then
    fail_install "Gaze liveness check failed (status=${LIVENESS_ENABLED}) in ${GAZE_CFG}. FaceLock requires [liveness] enabled = true and will not weaken or modify Gaze settings."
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
    fail_install "Root privileges are required to modify $(root_path "/etc/pam.d"). Run with sudo or use --dry-run."
fi

ADAPTER="${PROJECT_DIR}/integrations/${DM_NAME}/adapter.sh"
if [[ ! -x "$ADAPTER" && ! -f "$ADAPTER" ]]; then
    fail_install "Missing display manager adapter: $ADAPTER"
fi

ROLLBACK_ARMED="true"
[[ "$FORCE" == "true" ]] && export FACELOCK_FORCE_GDM_OVERWRITE="true"
if [[ "$DRY_RUN" == "true" ]]; then
    bash "$ADAPTER" --dry-run
    COMPLETED_OPS+=("Dry-run integration preview for ${DM_NAME}; no system files modified")
    print_final_report
    log_dry "Dry-run complete. No files were modified."
else
    bash "$ADAPTER"
    COMPLETED_OPS+=("Configured ${DM_NAME} FaceLock integration (password and fingerprint fallbacks preserved)")
    print_final_report
    log_ok "FaceLock-for-Dynabook installation complete for ${DM_NAME} on ${OS_PRETTY_NAME:-$OS_ID}."
    log_info "Password and fingerprint authentication (if configured) have been preserved."
    if [[ "$FACE_ENROLLED" != "true" ]]; then
        log_warn "No enrolled face confirmed yet. Run 'gaze setup' (or 'gaze add-face default') before testing login."
    fi
    log_info "Test PAM authentication safely with: pamtester ${DM_PAM_SERVICE} \"\$USER\" authenticate"
fi
ROLLBACK_ARMED="false"
