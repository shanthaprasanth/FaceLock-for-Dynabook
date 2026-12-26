#!/usr/bin/env bash
# Fedora adapter: authselect inspection + safe custom profile creation only.

set -euo pipefail

ROOT="${FACELOCK_ROOT:-/}"
DRY_RUN="false"
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN="true"

os_release="${ROOT}/etc/os-release"
if [[ ! -r "$os_release" ]]; then
    echo "status=unsupported reason=missing_os_release"; exit 1
fi
# shellcheck disable=SC1090
source "$os_release"
if [[ "${ID:-}" != "fedora" ]]; then
    echo "status=unsupported reason=not_fedora"; exit 1
fi

if ! command -v authselect >/dev/null 2>&1; then
    echo "status=unsupported reason=missing_authselect"; exit 1
fi

current="$(authselect current 2>/dev/null || true)"
if [[ -z "$current" ]]; then
    echo "status=unsafe reason=authselect_failed"; exit 1
fi

profile="$(printf '%s\n' "$current" | awk 'NR==1{print $1}')"
features="$(printf '%s\n' "$current" | tail -n +2 | tr '\n' ' ')"

if authselect list 2>/dev/null | grep -q "facelock"; then
    echo "status=exists reason=custom_profile_present"; exit 0
fi

if [[ "$DRY_RUN" == "true" ]]; then
    echo "status=dry_run action=create_profile name=facelock base=${profile} features=${features:-none}"
    exit 0
fi

if ! authselect create-profile facelock --base-on "$profile" ${features:+--enable-feature $features} >/dev/null 2>&1; then
    echo "status=failed reason=profile_creation_failed"
    # best-effort rollback
    rm -rf "${ROOT}/etc/authselect/custom/facelock" 2>/dev/null || true
    exit 1
fi

echo "status=created profile=facelock base=${profile} features=${features:-none}"
exit 0
