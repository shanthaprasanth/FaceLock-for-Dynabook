#!/usr/bin/env bash
# Arch Linux / CachyOS distribution adapter for FaceLock + Gaze.
# Validates Arch-family requirements, then delegates to the verified greetd adapter.

set -euo pipefail

ADAPTER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${ADAPTER_DIR}/../../.." && pwd)"
ROOT="${FACELOCK_ROOT:-/}"

DRY_RUN="false"
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN="true"

os_release="${ROOT}/etc/os-release"
if [[ ! -r "$os_release" ]]; then
    echo "Missing /etc/os-release; cannot verify Arch/CachyOS." >&2
    exit 1
fi

# shellcheck disable=SC1090
source "$os_release"
if [[ "${ID:-}" != "arch" && "${ID:-}" != "cachyos" ]]; then
    echo "Unsupported distribution: ${ID:-unknown}" >&2
    exit 1
fi

pam_file="${ROOT}/etc/pam.d/greetd"
if [[ ! -f "$pam_file" ]]; then
    echo "Missing greetd PAM service: $pam_file" >&2
    exit 1
fi

# Detect package-managed marker (pambase ownership heuristic).
if grep -q "pambase" "$pam_file" 2>/dev/null; then
    echo "Package-managed PAM file detected; refusing unsafe direct modification." >&2
    exit 1
fi

# Delegate to verified greetd adapter.
if [[ "$DRY_RUN" == "true" ]]; then
    exec "${PROJECT_DIR}/integrations/greetd/adapter.sh" --dry-run
fi
exec "${PROJECT_DIR}/integrations/greetd/adapter.sh"
