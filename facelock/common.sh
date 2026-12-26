#!/usr/bin/env bash
# Common helpers for FaceLock-for-Dynabook

set -euo pipefail

FACELOCK_VERSION="0.1.0"
FACELOCK_ROOT="${FACELOCK_ROOT:-/}"
# Normalize FACELOCK_ROOT so "${FACELOCK_ROOT%/}/etc/..." works for "/" and "/tmp/mock"
FACELOCK_ROOT="${FACELOCK_ROOT%/}"

FACELOCK_STATE_DIR="${FACELOCK_STATE_DIR:-${FACELOCK_ROOT}/var/lib/facelock}"

if [[ -t 1 ]]; then
    _C_RESET=$'\033[0m'
    _C_RED=$'\033[0;31m'
    _C_GREEN=$'\033[0;32m'
    _C_YELLOW=$'\033[0;33m'
    _C_BLUE=$'\033[0;34m'
    _C_BOLD=$'\033[1m'
else
    _C_RESET=""
    _C_RED=""
    _C_GREEN=""
    _C_YELLOW=""
    _C_BLUE=""
    _C_BOLD=""
fi

log_info() {
    printf '%s[INFO]%s %s\n' "$_C_BLUE" "$_C_RESET" "$*"
}

log_ok() {
    printf '%s[OK]%s %s\n' "$_C_GREEN" "$_C_RESET" "$*"
}

log_warn() {
    printf '%s[WARN]%s %s\n' "$_C_YELLOW" "$_C_RESET" "$*" >&2
}

log_err() {
    printf '%s[ERROR]%s %s\n' "$_C_RED" "$_C_RESET" "$*" >&2
}

log_dry() {
    printf '%s[DRY-RUN]%s %s\n' "$_C_YELLOW" "$_C_RESET" "$*"
}

require_cmd() {
    local cmd="$1"
    if ! command -v "$cmd" >/dev/null 2>&1; then
        log_err "Required command not found: $cmd"
        return 1
    fi
}

root_path() {
    local rel="$1"
    rel="${rel#/}"
    if [[ -z "$FACELOCK_ROOT" ]]; then
        printf '/%s' "$rel"
    else
        printf '%s/%s' "$FACELOCK_ROOT" "$rel"
    fi
}
