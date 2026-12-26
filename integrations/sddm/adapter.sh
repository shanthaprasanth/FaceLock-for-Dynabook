#!/usr/bin/env bash
# SDDM display manager adapter

set -euo pipefail

ADAPTER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../../facelock/integrate.sh
source "${ADAPTER_DIR}/../../facelock/integrate.sh"

DRY_RUN="false"
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN="true"

integrate_pam_service "sddm" "sddm" "$DRY_RUN"

log_info "[sddm] Note: Password login and KWallet session startup are preserved."
log_info "[sddm] For automatic KWallet unlock on face login, enroll TPM wallet via: sudo gaze keyring --kwallet"
