#!/usr/bin/env bash
# Debian / Ubuntu pam-auth-update-aware GDM PAM handler.
# Manages ONLY `/etc/pam.d/gdm-face`; never hand-edits `common-auth`, `common-*`, or `gdm-password`.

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

# Verify pam-auth-update availability (documented by Gaze 0.7.0 for Debian/Ubuntu).
if ! command -v pam-auth-update >/dev/null 2>&1; then
    log_err "[gdm/debian] pam-auth-update is required on Debian/Ubuntu for safe PAM management."
    exit 1
fi

pam_configs_dir="$(root_path "/usr/share/pam-configs")"
if [[ -d "$pam_configs_dir" ]]; then
    if ls "${pam_configs_dir}"/*gaze* >/dev/null 2>&1; then
        log_ok "[gdm/debian] Gaze pam-auth-update profile detected in ${pam_configs_dir}."
    else
        log_info "[gdm/debian] No Gaze profile found in ${pam_configs_dir}; run 'sudo pam-auth-update --package' after installing Gaze PAM package."
    fi
fi

# If a Debian package owns gdm-face (gaze-gnome-extension ships it), validate & preserve.
if [[ -f "$gdm_face" && ! -L "$gdm_face" ]]; then
    dpkg_owner=""
    if [[ -n "${FACELOCK_MOCK_DPKG_OWNER+x}" ]]; then
        dpkg_owner="$FACELOCK_MOCK_DPKG_OWNER"
    elif command -v dpkg >/dev/null 2>&1; then
        dpkg_owner="$(dpkg -S "$gdm_face" 2>/dev/null || true)"
    fi
    if [[ -n "$dpkg_owner" ]]; then
        log_info "[gdm/debian] $gdm_face is package-owned (${dpkg_owner}); validating without overwriting."
        if python3 "${GDM_DIR}/gdm_pam.py" validate "$gdm_face" >/dev/null; then
            log_ok "[gdm/debian] Package-owned gdm-face is valid and preserved."
            exit 0
        fi
        log_err "[gdm/debian] Package-owned gdm-face failed validation; refusing unsafe overwrite."
        exit 1
    fi
fi

inst_args=(install --distro-family debian --pam-dir "$pam_dir")
[[ "$DRY_RUN" == "true" ]] && inst_args+=(--dry-run)

[[ "${FACELOCK_FORCE_GDM_OVERWRITE:-false}" == "true" ]] && inst_args+=(--force)

result="$(python3 "${GDM_DIR}/gdm_pam.py" "${inst_args[@]}")" || {
    log_err "[gdm/debian] Failed to configure gdm-face: $result"
    exit 1
}
status="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("status",""))' "$result")"

case "$status" in
    created)
        if [[ "$DRY_RUN" == "true" ]]; then
            log_dry "[gdm/debian] Would create dedicated $gdm_face (preserving pam-auth-update common-* and gdm-password)"
        else
            log_ok "[gdm/debian] Created dedicated $gdm_face"
        fi
        ;;
    updated|updated_from_invalid)
        log_ok "[gdm/debian] Updated FaceLock-managed $gdm_face"
        ;;
    already_managed|already_configured_external)
        log_ok "[gdm/debian] $gdm_face already configured ($status)."
        ;;
    *)
        log_err "[gdm/debian] Failed to configure gdm-face: $result"
        exit 1
        ;;
esac
