#!/usr/bin/env bash
# Common display manager PAM integration engine used by DM adapters

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./common.sh
source "${SCRIPT_DIR}/common.sh"

integrate_pam_service() {
    local dm_name="$1"
    local pam_service="$2"
    local dry_run="${3:-false}"

    local pam_file
    pam_file="$(root_path "/etc/pam.d/${pam_service}")"

    if [[ ! -f "$pam_file" ]]; then
        log_err "[$dm_name] Expected PAM service file not found: $pam_file"
        return 1
    fi

    local inspect_json
    inspect_json="$(python3 "${SCRIPT_DIR}/pam_manager.py" inspect "$pam_file")"

    local has_pw has_fp has_gaze has_managed
    has_pw="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print("true" if d["has_password_fallback"] else "false")' "$inspect_json")"
    has_fp="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print("true" if d["has_fingerprint"] else "false")' "$inspect_json")"
    has_gaze="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print("true" if d["has_gaze"] else "false")' "$inspect_json")"
    has_managed="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print("true" if d["has_managed_block"] else "false")' "$inspect_json")"

    if [[ "$has_pw" != "true" ]]; then
        log_err "[$dm_name] Refusing to modify $pam_file: no password fallback detected in PAM stack."
        return 1
    fi

    log_info "[$dm_name] PAM stack check passed (password_fallback=$has_pw, fingerprint=$has_fp)"

    if [[ "$has_managed" == "true" ]]; then
        log_ok "[$dm_name] FaceLock Gaze block is already present in $pam_file (idempotent no-op)."
        return 0
    fi

    if [[ "$has_gaze" == "true" ]]; then
        log_ok "[$dm_name] Pre-existing pam_gaze.so configuration detected in $pam_file; preserving it."
        return 0
    fi

    if [[ "$dry_run" == "true" ]]; then
        "${SCRIPT_DIR}/../scripts/backup.sh" --dry-run --service "$dm_name" "$pam_file"
        python3 "${SCRIPT_DIR}/pam_manager.py" insert --dry-run "$pam_file" >/dev/null
        log_dry "[$dm_name] Would insert Gaze auth rule into $pam_file"
        return 0
    fi

    "${SCRIPT_DIR}/../scripts/backup.sh" --service "$dm_name" "$pam_file"
    python3 "${SCRIPT_DIR}/pam_manager.py" insert "$pam_file" >/dev/null
    "${SCRIPT_DIR}/../scripts/backup.sh" --record-post-hash "$pam_file"

    log_ok "[$dm_name] Integrated Gaze face authentication into $pam_file"
    return 0
}
