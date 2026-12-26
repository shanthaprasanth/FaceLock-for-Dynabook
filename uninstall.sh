#!/usr/bin/env bash
# FaceLock-for-Dynabook Uninstaller
# Safely removes only FaceLock-managed PAM changes and restores backups.

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=facelock/common.sh
source "${PROJECT_DIR}/facelock/common.sh"

DRY_RUN="false"
FORCE="false"

usage() {
    cat <<EOF
FaceLock-for-Dynabook Uninstaller v${FACELOCK_VERSION}

Usage: $0 [OPTIONS]

Options:
  --dry-run   Simulate uninstallation without modifying system files
  --force     Restore backup even if PAM file was modified after installation
  -h, --help  Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN="true"; shift ;;
        --force) FORCE="true"; shift ;;
        -h|--help) usage; exit 0 ;;
        *)
            log_err "Unknown option: $1"
            usage
            exit 2
            ;;
    esac
done

if [[ "$DRY_RUN" == "false" && ! -w "$(root_path "/etc/pam.d")" ]]; then
    log_err "Root privileges are required to restore $(root_path "/etc/pam.d"). Run with sudo or use --dry-run."
    exit 1
fi

RESTORE_ARGS=()
[[ "$DRY_RUN" == "true" ]] && RESTORE_ARGS+=("--dry-run")
[[ "$FORCE" == "true" ]] && RESTORE_ARGS+=("--force")

"${PROJECT_DIR}/scripts/restore.sh" "${RESTORE_ARGS[@]}"

if [[ "$DRY_RUN" == "false" ]]; then
    if [[ -d "${FACELOCK_STATE_DIR}" ]]; then
        has_remaining="false"
        if [[ -f "${FACELOCK_STATE_DIR}/manifest.json" ]]; then
            has_remaining="$(python3 - "${FACELOCK_STATE_DIR}/manifest.json" <<'PY'
import json, sys
from pathlib import Path
try:
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    print("true" if data.get("files") else "false")
except Exception:
    print("true")
PY
)"
        fi
        if [[ "$has_remaining" == "false" ]]; then
            rm -rf "${FACELOCK_STATE_DIR}/backups" "${FACELOCK_STATE_DIR}/manifest.json"
            rmdir "${FACELOCK_STATE_DIR}" 2>/dev/null || true
        else
            log_warn "Some FaceLock-managed files were preserved in ${FACELOCK_STATE_DIR}/manifest.json (use --force to remove them)."
        fi
    fi
    log_ok "FaceLock-for-Dynabook uninstallation complete."
    log_info "Gaze, enrolled face templates, password login, and fingerprint login were preserved."
else
    log_dry "Dry-run complete. No files were modified."
fi
