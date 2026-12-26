#!/usr/bin/env bash
# greetd display manager adapter (including Noctalia Greeter)

set -euo pipefail

ADAPTER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../../facelock/integrate.sh
source "${ADAPTER_DIR}/../../facelock/integrate.sh"

DRY_RUN="false"
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN="true"

greetd_cfg="$(root_path "/etc/greetd/config.toml")"
if [[ -r "$greetd_cfg" ]]; then
    if grep -qi "noctalia" "$greetd_cfg"; then
        log_info "[greetd] Noctalia Greeter detected in $greetd_cfg"
    fi
fi

integrate_pam_service "greetd" "greetd" "$DRY_RUN"
