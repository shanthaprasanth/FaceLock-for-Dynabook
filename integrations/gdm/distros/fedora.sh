#!/usr/bin/env bash
# Fedora authselect-aware GDM PAM handler.
# Verifies Gaze's documented authselect profile strategy and manages ONLY `/etc/pam.d/gdm-face`.
# Never hand-edits authselect-generated files or `gdm-password`.

set -euo pipefail

HANDLER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GDM_DIR="$(cd "${HANDLER_DIR}/.." && pwd)"
PROJECT_DIR="$(cd "${GDM_DIR}/../.." && pwd)"
# shellcheck source=../../../facelock/common.sh
source "${PROJECT_DIR}/facelock/common.sh"

DRY_RUN="false"
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN="true"

if ! command -v authselect >/dev/null 2>&1; then
    log_err "[gdm/fedora] authselect is required on Fedora for safe PAM management."
    exit 1
fi

current="$(authselect current 2>/dev/null || true)"
if [[ -z "$current" ]]; then
    log_err "[gdm/fedora] authselect current returned no active profile; failing closed."
    exit 1
fi

profile="$(printf '%s\n' "$current" | awk 'NR==1{print $1}')"
features="$(printf '%s\n' "$current" | tail -n +2 | tr '\n' ' ' | sed 's/[[:space:]]*$//')"
log_info "[gdm/fedora] Detected authselect profile=${profile} features=${features:-none}"

if [[ "$profile" == "gaze" || "$profile" == custom/* ]]; then
    log_ok "[gdm/fedora] Compatible authselect profile active (${profile})."
else
    log_info "[gdm/fedora] Stock vendor profile '${profile}' detected; Gaze 0.7.0 recommends 'authselect select gaze with-silent-lastlog --force' (not auto-executed)."
fi

pam_dir="$(root_path "/etc/pam.d")"
gdm_face="${pam_dir}/gdm-face"

inst_args=(install --distro-family fedora --pam-dir "$pam_dir")
[[ "$DRY_RUN" == "true" ]] && inst_args+=(--dry-run)

result="$(python3 "${GDM_DIR}/gdm_pam.py" "${inst_args[@]}")"
status="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("status",""))' "$result")"

case "$status" in
    created)
        if [[ "$DRY_RUN" == "true" ]]; then
            log_dry "[gdm/fedora] Would create dedicated $gdm_face (preserving authselect-managed gdm-password)"
        else
            "${PROJECT_DIR}/scripts/backup.sh" --record-created --service gdm "$gdm_face"
            log_ok "[gdm/fedora] Created dedicated $gdm_face"
        fi
        ;;
    updated)
        if [[ "$DRY_RUN" == "false" ]]; then
            "${PROJECT_DIR}/scripts/backup.sh" --record-post-hash "$gdm_face"
        fi
        log_ok "[gdm/fedora] Updated FaceLock-managed $gdm_face"
        ;;
    already_managed|already_configured_external)
        log_ok "[gdm/fedora] $gdm_face already configured ($status)."
        ;;
    *)
        log_err "[gdm/fedora] Failed to configure gdm-face: $result"
        exit 1
        ;;
esac
