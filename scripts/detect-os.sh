#!/usr/bin/env bash
# Detect Linux distribution from /etc/os-release

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../facelock/common.sh
source "${SCRIPT_DIR}/../facelock/common.sh"

OUTPUT_FORMAT="text"
for arg in "$@"; do
    case "$arg" in
        --env) OUTPUT_FORMAT="env" ;;
        --json) OUTPUT_FORMAT="json" ;;
        --text) OUTPUT_FORMAT="text" ;;
        -h|--help)
            echo "Usage: $0 [--text|--env|--json]"
            exit 0
            ;;
        *)
            log_err "Unknown argument: $arg"
            exit 2
            ;;
    esac
done

OS_RELEASE_FILE="$(root_path "/etc/os-release")"
if [[ ! -r "$OS_RELEASE_FILE" ]]; then
    log_err "Cannot read $OS_RELEASE_FILE"
    exit 1
fi

ID=""
ID_LIKE=""
PRETTY_NAME=""
VERSION_ID=""

while IFS='=' read -r key val; do
    [[ -z "$key" || "$key" =~ ^# ]] && continue
    val="${val%\"}"
    val="${val#\"}"
    case "$key" in
        ID) ID="$val" ;;
        ID_LIKE) ID_LIKE="$val" ;;
        PRETTY_NAME) PRETTY_NAME="$val" ;;
        VERSION_ID) VERSION_ID="$val" ;;
    esac
done < "$OS_RELEASE_FILE"

OS_ID="${ID,,}"
OS_FAMILY="unknown"
PKG_MANAGER="unknown"
PAM_DIR="$(root_path "/etc/pam.d")"
PAM_SECURITY_DIR="/usr/lib/security"
OS_SUPPORTED="false"
SUPPORT_TIER="unsupported"

case "$OS_ID" in
    cachyos)
        OS_FAMILY="arch"
        PKG_MANAGER="pacman"
        PAM_SECURITY_DIR="/usr/lib/security"
        OS_SUPPORTED="true"
        SUPPORT_TIER="tested"
        ;;
    arch|archarm|endeavouros)
        OS_FAMILY="arch"
        PKG_MANAGER="pacman"
        PAM_SECURITY_DIR="/usr/lib/security"
        OS_SUPPORTED="true"
        SUPPORT_TIER="supported"
        ;;
    fedora)
        OS_FAMILY="fedora"
        PKG_MANAGER="dnf"
        PAM_SECURITY_DIR="/usr/lib64/security"
        OS_SUPPORTED="true"
        SUPPORT_TIER="supported"
        ;;
    opensuse-tumbleweed|opensuse-leap|opensuse*)
        OS_FAMILY="suse"
        PKG_MANAGER="zypper"
        PAM_SECURITY_DIR="/usr/lib64/security"
        OS_SUPPORTED="true"
        SUPPORT_TIER="supported"
        ;;
    debian)
        OS_FAMILY="debian"
        PKG_MANAGER="apt"
        PAM_SECURITY_DIR="/lib/x86_64-linux-gnu/security"
        OS_SUPPORTED="true"
        SUPPORT_TIER="supported"
        ;;
    ubuntu)
        OS_FAMILY="debian"
        PKG_MANAGER="apt"
        PAM_SECURITY_DIR="/lib/x86_64-linux-gnu/security"
        OS_SUPPORTED="true"
        SUPPORT_TIER="supported"
        ;;
    *)
        if [[ " ${ID_LIKE,,} " == *" suse "* ]]; then
            OS_FAMILY="suse"
            PKG_MANAGER="zypper"
            PAM_SECURITY_DIR="/usr/lib64/security"
            OS_SUPPORTED="true"
            SUPPORT_TIER="supported"
        fi
        ;;
esac

case "$OUTPUT_FORMAT" in
    env)
        printf 'OS_ID=%q\n' "$OS_ID"
        printf 'OS_PRETTY_NAME=%q\n' "${PRETTY_NAME:-$OS_ID}"
        printf 'OS_VERSION_ID=%q\n' "$VERSION_ID"
        printf 'OS_FAMILY=%q\n' "$OS_FAMILY"
        printf 'PKG_MANAGER=%q\n' "$PKG_MANAGER"
        printf 'PAM_DIR=%q\n' "$PAM_DIR"
        printf 'PAM_SECURITY_DIR=%q\n' "$PAM_SECURITY_DIR"
        printf 'OS_SUPPORTED=%q\n' "$OS_SUPPORTED"
        printf 'SUPPORT_TIER=%q\n' "$SUPPORT_TIER"
        ;;
    json)
        python3 - "$OS_ID" "${PRETTY_NAME:-$OS_ID}" "$VERSION_ID" "$OS_FAMILY" "$PKG_MANAGER" "$PAM_DIR" "$PAM_SECURITY_DIR" "$OS_SUPPORTED" "$SUPPORT_TIER" <<'PY'
import json, sys
print(json.dumps({
    "os_id": sys.argv[1],
    "pretty_name": sys.argv[2],
    "version_id": sys.argv[3],
    "os_family": sys.argv[4],
    "pkg_manager": sys.argv[5],
    "pam_dir": sys.argv[6],
    "pam_security_dir": sys.argv[7],
    "supported": sys.argv[8] == "true",
    "support_tier": sys.argv[9],
}, indent=2))
PY
        ;;
    text)
        echo "OS: ${PRETTY_NAME:-$OS_ID} (id=$OS_ID, family=$OS_FAMILY)"
        echo "Package Manager: $PKG_MANAGER"
        echo "PAM Directory: $PAM_DIR"
        echo "PAM Security Modules: $PAM_SECURITY_DIR"
        echo "Supported: $OS_SUPPORTED ($SUPPORT_TIER)"
        ;;
esac

[[ "$OS_SUPPORTED" == "true" ]]
