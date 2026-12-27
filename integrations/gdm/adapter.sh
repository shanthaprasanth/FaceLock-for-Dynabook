#!/usr/bin/env bash
# Dedicated GDM display manager adapter for FaceLock-for-Dynabook.
#
# IMPORTANT:
# - Uses the dedicated `/etc/pam.d/gdm-face` PAM service documented by Gaze >= 0.7.0.
# - Does NOT reuse the generic `gdm-password` PAM insertion adapter.
# - Preserves `/etc/pam.d/gdm-password`, `/etc/pam.d/gdm-fingerprint`,
#   `common-*`, and authselect-managed stacks untouched.
# - Manages Gaze GNOME extension (`gaze@gundulabs.com`) and GDM dconf keyfile lifecycle.

set -euo pipefail

ADAPTER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${ADAPTER_DIR}/../.." && pwd)"
# shellcheck source=../../facelock/common.sh
source "${PROJECT_DIR}/facelock/common.sh"

ACTION="install"
DRY_RUN="false"
FORCE="false"

for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN="true" ;;
        --force) FORCE="true" ;;
        --uninstall) ACTION="uninstall" ;;
        --status) ACTION="status" ;;
        -h|--help)
            echo "Usage: $0 [--dry-run] [--force] [--uninstall|--status]"
            exit 0
            ;;
        *)
            log_err "[gdm] Unknown argument: $arg"
            exit 2
            ;;
    esac
done

pam_dir="$(root_path "/etc/pam.d")"
dconf_file="$(root_path "/etc/dconf/db/gdm.d/99-gaze")"

if [[ "$ACTION" == "status" ]]; then
    log_info "[gdm] Dedicated gdm-face status:"
    python3 "${ADAPTER_DIR}/gdm_pam.py" check-fallbacks "$pam_dir" || true
    if [[ -f "${pam_dir}/gdm-face" ]]; then
        python3 "${ADAPTER_DIR}/gdm_pam.py" validate "${pam_dir}/gdm-face" || true
    else
        log_info "[gdm] ${pam_dir}/gdm-face not present."
    fi
    python3 "${ADAPTER_DIR}/gnome_extension.py" status || true
    exit 0
fi

if [[ "$ACTION" == "uninstall" ]]; then
    restore_args=()
    [[ "$DRY_RUN" == "true" ]] && restore_args+=(--dry-run)
    [[ "$FORCE" == "true" ]] && restore_args+=(--force)
    "${PROJECT_DIR}/scripts/restore.sh" "${restore_args[@]}"
    ext_args=(disable)
    [[ "$DRY_RUN" == "true" ]] && ext_args+=(--dry-run)
    python3 "${ADAPTER_DIR}/gnome_extension.py" "${ext_args[@]}"
    exit 0
fi

# 1. Detect distribution and ensure a documented GDM integration path exists.
os_rc=0
OS_ENV="$("${PROJECT_DIR}/scripts/detect-os.sh" --env)" || os_rc=$?
if [[ -z "$OS_ENV" || "$os_rc" -gt 1 ]]; then
    log_err "[gdm] OS detection failed (exit ${os_rc})."
    exit 1
fi
eval "$OS_ENV"
if [[ "$OS_SUPPORTED" != "true" ]]; then
    log_err "[gdm] GDM gdm-face integration is UNSUPPORTED on OS '${OS_ID}' (unsupported distribution)."
    exit 1
fi

case "$OS_FAMILY" in
    arch)
        DISTRO_HANDLER="${ADAPTER_DIR}/distros/arch.sh"
        ;;
    fedora)
        DISTRO_HANDLER="${ADAPTER_DIR}/distros/fedora.sh"
        ;;
    debian)
        DISTRO_HANDLER="${ADAPTER_DIR}/distros/debian.sh"
        ;;
    suse)
        DISTRO_HANDLER="${ADAPTER_DIR}/distros/opensuse.sh"
        ;;
    *)
        log_err "[gdm] GDM gdm-face integration is UNSUPPORTED on OS '${OS_ID}' (family=${OS_FAMILY}): no documented Gaze 0.7.0 GDM integration path verified."
        exit 1
        ;;
esac

# 2. Verify Gaze >= 0.7.0 (fail closed rather than guessing undocumented paths).
GAZE_BIN="${FACELOCK_MOCK_GAZE_BIN:-$(command -v gaze 2>/dev/null || true)}"
if [[ -z "$GAZE_BIN" || ! -x "$GAZE_BIN" ]]; then
    log_err "[gdm] Gaze >= 0.7.0 is required for GDM gdm-face integration."
    exit 1
fi
GAZE_VERSION="$("$GAZE_BIN" --version 2>/dev/null | awk '{print $2}' | head -n1 || true)"
if ! python3 - "$GAZE_VERSION" "0.7.0" <<'PY'
import sys
try:
    def ver(s):
        return tuple(int(x) for x in s.split("-")[0].split(".")[:3])
    sys.exit(0 if ver(sys.argv[1]) >= ver(sys.argv[2]) else 1)
except Exception:
    sys.exit(1)
PY
then
    log_err "[gdm] Unsupported Gaze version '${GAZE_VERSION:-unknown}'. Dedicated gdm-face integration requires Gaze >= 0.7.0."
    exit 1
fi

# 3. Verify password (and optional fingerprint) fallback BEFORE making any change.
fallback_before="$(python3 "${ADAPTER_DIR}/gdm_pam.py" check-fallbacks "$pam_dir")" || {
    log_err "[gdm] Pre-flight fallback check failed: $fallback_before"
    exit 1
}
pw_before_sha="$(sha256sum "${pam_dir}/gdm-password" | awk '{print $1}')"
fp_before_sha=""
if [[ -f "${pam_dir}/gdm-fingerprint" ]]; then
    fp_before_sha="$(sha256sum "${pam_dir}/gdm-fingerprint" | awk '{print $1}')"
fi
log_info "[gdm] Pre-flight fallback check passed (gdm-password untouched)."

# 4. Run distribution-specific gdm-face PAM handler.
handler_args=()
[[ "$DRY_RUN" == "true" ]] && handler_args+=(--dry-run)
bash "$DISTRO_HANDLER" "${handler_args[@]}"

# 5. Manage Gaze GNOME extension & GDM dconf configuration.
# Manifest recording happens inside gnome_extension.py BEFORE the atomic write.
ext_args=(enable)
[[ "$DRY_RUN" == "true" ]] && ext_args+=(--dry-run)
ext_rc=0
ext_out="$(python3 "${ADAPTER_DIR}/gnome_extension.py" "${ext_args[@]}")" || ext_rc=$?
dconf_action="$(python3 -c 'import json,sys
try:
    print(json.loads(sys.argv[1]).get("dconf_action",""))
except Exception:
    print("")
' "$ext_out")"
if [[ "$ext_rc" -ne 0 ]]; then
    log_err "[gdm] GNOME extension lifecycle check failed: $ext_out"
    exit 1
fi
log_ok "[gdm] GNOME extension / dconf status: ${dconf_action}"
log_warn "[gdm] dconf update does not activate the extension. Reboot (or restart GDM) and verify with 'gnome-extensions info gaze@gundulabs.com'."

# 6. Post-flight verification: gdm-password & gdm-fingerprint must be byte-for-byte unchanged.
pw_after_sha="$(sha256sum "${pam_dir}/gdm-password" | awk '{print $1}')"
if [[ "$pw_before_sha" != "$pw_after_sha" ]]; then
    log_err "[gdm] SAFETY VIOLATION: gdm-password was modified!"
    exit 1
fi
if [[ -n "$fp_before_sha" ]]; then
    fp_after_sha="$(sha256sum "${pam_dir}/gdm-fingerprint" | awk '{print $1}')"
    if [[ "$fp_before_sha" != "$fp_after_sha" ]]; then
        log_err "[gdm] SAFETY VIOLATION: gdm-fingerprint was modified!"
        exit 1
    fi
fi

log_ok "[gdm] Dedicated GDM gdm-face integration configured (gdm-password and gdm-fingerprint preserved)."
log_info "[gdm] For automatic GNOME Keyring unlock on face login, enroll TPM keyring via: sudo gaze keyring"
