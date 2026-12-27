#!/usr/bin/env bash
# Arch Linux / CachyOS package-aware GDM PAM handler.
# Manages ONLY `/etc/pam.d/gdm-face`; never edits `gdm-password` or `gdm-fingerprint`.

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

# Package-ownership awareness (mockable via FACELOCK_MOCK_PACMAN_OWNER).
if [[ -f "$gdm_face" && ! -L "$gdm_face" ]]; then
    owner=""
    if [[ -n "${FACELOCK_MOCK_PACMAN_OWNER+x}" ]]; then
        owner="$FACELOCK_MOCK_PACMAN_OWNER"
    elif command -v pacman >/dev/null 2>&1; then
        owner="$(pacman -Qo "$gdm_face" 2>/dev/null || true)"
    fi

    if [[ -n "$owner" ]]; then
        log_info "[gdm/arch] $gdm_face is package-owned (${owner}); validating without overwriting."
        if python3 "${GDM_DIR}/gdm_pam.py" validate "$gdm_face" >/dev/null; then
            log_ok "[gdm/arch] Package-owned gdm-face is valid and preserved."
            exit 0
        fi
        log_err "[gdm/arch] Package-owned gdm-face failed validation; refusing unsafe overwrite."
        exit 1
    fi

    if grep -q "pambase" "$gdm_face" 2>/dev/null; then
        log_err "[gdm/arch] pambase-managed marker detected in $gdm_face; refusing unsafe modification."
        exit 1
    fi
fi

# Install or validate dedicated gdm-face PAM service (atomic + manifest-tracked).
inst_args=(install --distro-family arch --pam-dir "$pam_dir")
[[ "$DRY_RUN" == "true" ]] && inst_args+=(--dry-run)

[[ "${FACELOCK_FORCE_GDM_OVERWRITE:-false}" == "true" ]] && inst_args+=(--force)

result="$(python3 "${GDM_DIR}/gdm_pam.py" "${inst_args[@]}")" || {
    log_err "[gdm/arch] Failed to configure gdm-face: $result"
    exit 1
}
status="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("status",""))' "$result")"

case "$status" in
    created)
        if [[ "$DRY_RUN" == "true" ]]; then
            log_dry "[gdm/arch] Would create dedicated $gdm_face"
        else
            log_ok "[gdm/arch] Created dedicated $gdm_face"
        fi
        ;;
    updated|updated_from_invalid)
        log_ok "[gdm/arch] Updated FaceLock-managed $gdm_face"
        ;;
    already_managed|already_configured_external)
        log_ok "[gdm/arch] $gdm_face already configured ($status)."
        ;;
    *)
        log_err "[gdm/arch] Failed to configure gdm-face: $result"
        exit 1
        ;;
esac
