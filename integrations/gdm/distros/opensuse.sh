#!/usr/bin/env bash
# openSUSE Tumbleweed pam-config-aware GDM PAM handler (fail-closed).
#
# Investigation result (Gaze 0.7.0 upstream packaging/pam/gdm-face.suse and
# packaging/nfpm/gnome-extension-suse.yaml):
# - Upstream ships a dedicated /etc/pam.d/gdm-face for Tumbleweed via
#   gaze-gnome-extension, using postlogin-auth, common-account and common-session.
# - Gaze's pam-config definition (/usr/lib/pam-config.d/gaze.conf) applies to the
#   shared common-auth stack used by sudo/GDM/lock screen; it is NOT a gdm-face
#   generator. pam-config --update regenerates common-auth-pc.
# - Therefore this handler manages ONLY /etc/pam.d/gdm-face, NEVER runs
#   pam-config --update, and NEVER edits common-auth/common-auth-pc or gdm-password.
# - It fails closed unless pam-config and the Gaze pam-config definition exist.

set -euo pipefail

HANDLER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GDM_DIR="$(cd "${HANDLER_DIR}/.." && pwd)"
PROJECT_DIR="$(cd "${GDM_DIR}/../.." && pwd)"
# shellcheck source=../../../facelock/common.sh
source "${PROJECT_DIR}/facelock/common.sh"

DRY_RUN="false"
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN="true"

pam_dir="$(root_path "/etc/pam.d")"
gdm_face="${pam_dir}/gdm-face"

if ! command -v pam-config >/dev/null 2>&1; then
    log_err "[gdm/opensuse] pam-config is required; failing closed."
    exit 1
fi

pam_config_def="$(root_path "/usr/lib/pam-config.d/gaze.conf")"
if [[ ! -f "$pam_config_def" ]]; then
    log_err "[gdm/opensuse] Gaze pam-config definition missing at ${pam_config_def}; install the base 'gaze' RPM package first. Failing closed."
    exit 1
fi
log_ok "[gdm/opensuse] Gaze pam-config definition found at ${pam_config_def}."

common_auth_link="$(root_path "/etc/pam.d/common-auth")"
if [[ -L "$common_auth_link" ]]; then
    log_info "[gdm/opensuse] ${common_auth_link} -> $(readlink "$common_auth_link") (preserved untouched)."
fi
log_info "[gdm/opensuse] Applying Gaze to shared stacks requires admin approval: sudo pam-config --add --gaze && sudo pam-config --update (NOT run by FaceLock)."

# If an RPM package owns gdm-face, validate and preserve it rather than overwriting.
if [[ -f "$gdm_face" && ! -L "$gdm_face" ]] && command -v rpm >/dev/null 2>&1; then
    rpm_owner="$(rpm -qf "$gdm_face" 2>/dev/null || true)"
    if [[ -n "$rpm_owner" && "$rpm_owner" != *"is not owned by any package"* ]]; then
        log_info "[gdm/opensuse] $gdm_face is package-owned (${rpm_owner}); validating without overwriting."
        if python3 "${GDM_DIR}/gdm_pam.py" validate "$gdm_face" >/dev/null; then
            log_ok "[gdm/opensuse] Package-owned gdm-face is valid and preserved."
            exit 0
        fi
        log_err "[gdm/opensuse] Package-owned gdm-face failed validation; refusing unsafe overwrite."
        exit 1
    fi
fi

inst_args=(install --distro-family suse --pam-dir "$pam_dir")
[[ "$DRY_RUN" == "true" ]] && inst_args+=(--dry-run)

[[ "${FACELOCK_FORCE_GDM_OVERWRITE:-false}" == "true" ]] && inst_args+=(--force)

result="$(python3 "${GDM_DIR}/gdm_pam.py" "${inst_args[@]}")" || {
    log_err "[gdm/opensuse] Failed to configure gdm-face: $result"
    exit 1
}
status="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("status",""))' "$result")"

case "$status" in
    created)
        if [[ "$DRY_RUN" == "true" ]]; then
            log_dry "[gdm/opensuse] Would create dedicated $gdm_face using Tumbleweed stack names"
        else
            log_ok "[gdm/opensuse] Created dedicated $gdm_face"
        fi
        ;;
    updated|updated_from_invalid)
        log_ok "[gdm/opensuse] Updated FaceLock-managed $gdm_face"
        ;;
    already_managed|already_configured_external)
        log_ok "[gdm/opensuse] $gdm_face already configured ($status)."
        ;;
    *)
        log_err "[gdm/opensuse] Failed to configure gdm-face: $result"
        exit 1
        ;;
esac
