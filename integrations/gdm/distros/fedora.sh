#!/usr/bin/env bash
# Fedora authselect-aware GDM PAM handler.
# Verifies Gaze's documented authselect profile strategy and manages ONLY `/etc/pam.d/gdm-face`.
# Never hand-edits authselect-generated files, `common-*`, or `gdm-password`.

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
    log_info "[gdm/fedora] Stock vendor profile '${profile}' detected; Gaze 0.7.0 recommends 'sudo authselect select gaze with-silent-lastlog --force' (not auto-executed)."
fi

vendor_profile="$(root_path "/usr/share/authselect/vendor/gaze")"
if [[ -d "$vendor_profile" ]]; then
    log_ok "[gdm/fedora] Gaze authselect vendor profile found at ${vendor_profile}."
else
    log_warn "[gdm/fedora] Gaze authselect vendor profile not found at ${vendor_profile}; install the Gaze RPM package before switching profiles."
fi

# If an RPM package owns gdm-face, validate and preserve it rather than overwriting.
if [[ -f "$gdm_face" && ! -L "$gdm_face" ]] && command -v rpm >/dev/null 2>&1; then
    rpm_owner="$(rpm -qf "$gdm_face" 2>/dev/null || true)"
    if [[ -n "$rpm_owner" && "$rpm_owner" != *"is not owned by any package"* ]]; then
        log_info "[gdm/fedora] $gdm_face is package-owned (${rpm_owner}); validating without overwriting."
        if python3 "${GDM_DIR}/gdm_pam.py" validate "$gdm_face" >/dev/null; then
            log_ok "[gdm/fedora] Package-owned gdm-face is valid and preserved."
            exit 0
        fi
        log_err "[gdm/fedora] Package-owned gdm-face failed validation; refusing unsafe overwrite."
        exit 1
    fi
fi

inst_args=(install --distro-family fedora --pam-dir "$pam_dir")
[[ "$DRY_RUN" == "true" ]] && inst_args+=(--dry-run)

[[ "${FACELOCK_FORCE_GDM_OVERWRITE:-false}" == "true" ]] && inst_args+=(--force)

result="$(python3 "${GDM_DIR}/gdm_pam.py" "${inst_args[@]}")" || {
    log_err "[gdm/fedora] Failed to configure gdm-face: $result"
    exit 1
}
status="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("status",""))' "$result")"

case "$status" in
    created)
        if [[ "$DRY_RUN" == "true" ]]; then
            log_dry "[gdm/fedora] Would create dedicated $gdm_face (preserving authselect-managed gdm-password)"
        else
            log_ok "[gdm/fedora] Created dedicated $gdm_face"
        fi
        ;;
    updated|updated_from_invalid)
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
