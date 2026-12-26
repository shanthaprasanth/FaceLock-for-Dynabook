#!/usr/bin/env bash
# Debian / Ubuntu pam-auth-update-aware GDM PAM handler.
# Manages ONLY `/etc/pam.d/gdm-face`; never hand-edits `common-auth` or `gdm-password`.

set -euo pipefail

HANDLER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GDM_DIR="$(cd "${HANDLER_DIR}/.." && pwd)"
PROJECT_DIR="$(cd "${GDM_DIR}/../.." && pwd)"
# shellcheck source=../../../facelock/common.sh
source "${PROJECT_DIR}/facelock/common.sh"

DRY_RUN="false"
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN="true"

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

pam_dir="$(root_path "/etc/pam.d")"
gdm_face="${pam_dir}/gdm-face"

inst_args=(install --distro-family debian --pam-dir "$pam_dir")
[[ "$DRY_RUN" == "true" ]] && inst_args+=(--dry-run)

result="$(python3 "${GDM_DIR}/gdm_pam.py" "${inst_args[@]}")"
status="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("status",""))' "$result")"

case "$status" in
    created)
        if [[ "$DRY_RUN" == "true" ]]; then
            log_dry "[gdm/debian] Would create dedicated $gdm_face (preserving pam-auth-update common-* and gdm-password)"
        else
            "${PROJECT_DIR}/scripts/backup.sh" --record-created --service gdm "$gdm_face"
            log_ok "[gdm/debian] Created dedicated $gdm_face"
        fi
        ;;
    updated)
        if [[ "$DRY_RUN" == "false" ]]; then
            "${PROJECT_DIR}/scripts/backup.sh" --record-post-hash "$gdm_face"
        fi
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
