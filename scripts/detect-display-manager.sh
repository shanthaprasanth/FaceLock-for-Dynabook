#!/usr/bin/env bash
# Detect installed/active display manager (greetd, GDM, SDDM)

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

DM_NAME="unknown"
DM_PAM_SERVICE=""
DM_PAM_FILE=""
DM_GREETER=""
DM_DETECTED_BY=""
DM_SUPPORTED="false"

pam_dir="$(root_path "/etc/pam.d")"
dm_symlink="$(root_path "/etc/systemd/system/display-manager.service")"

if [[ -n "${FACELOCK_MOCK_DM:-}" ]]; then
    DM_NAME="$FACELOCK_MOCK_DM"
    DM_DETECTED_BY="mock"
elif [[ -L "$dm_symlink" ]]; then
    target="$(readlink "$dm_symlink" || true)"
    base="$(basename "$target")"
    case "$base" in
        greetd.service) DM_NAME="greetd"; DM_DETECTED_BY="systemd-symlink" ;;
        gdm.service|gdm3.service) DM_NAME="gdm"; DM_DETECTED_BY="systemd-symlink" ;;
        sddm.service) DM_NAME="sddm"; DM_DETECTED_BY="systemd-symlink" ;;
    esac
fi

# Fallback: check PAM service files if systemd symlink was not conclusive
if [[ "$DM_NAME" == "unknown" ]]; then
    if [[ -f "$pam_dir/greetd" ]]; then
        DM_NAME="greetd"
        DM_DETECTED_BY="pam-file"
    elif [[ -f "$pam_dir/gdm-password" ]]; then
        DM_NAME="gdm"
        DM_DETECTED_BY="pam-file"
    elif [[ -f "$pam_dir/sddm" ]]; then
        DM_NAME="sddm"
        DM_DETECTED_BY="pam-file"
    fi
fi

case "$DM_NAME" in
    greetd)
        DM_PAM_SERVICE="greetd"
        DM_PAM_FILE="$pam_dir/greetd"
        DM_SUPPORTED="true"
        greetd_cfg="$(root_path "/etc/greetd/config.toml")"
        if [[ -r "$greetd_cfg" ]]; then
            if grep -qi "noctalia" "$greetd_cfg"; then
                DM_GREETER="noctalia"
            elif grep -qi "tuigreet" "$greetd_cfg"; then
                DM_GREETER="tuigreet"
            elif grep -qi "regreet" "$greetd_cfg"; then
                DM_GREETER="regreet"
            elif grep -qi "gtkgreet" "$greetd_cfg"; then
                DM_GREETER="gtkgreet"
            fi
        fi
        ;;
    gdm)
        DM_PAM_SERVICE="gdm-face"
        DM_PAM_FILE="$pam_dir/gdm-face"
        DM_SUPPORTED="true"
        ;;
    sddm)
        DM_PAM_SERVICE="sddm"
        DM_PAM_FILE="$pam_dir/sddm"
        DM_SUPPORTED="true"
        ;;
esac

case "$OUTPUT_FORMAT" in
    env)
        printf 'DM_NAME=%q\n' "$DM_NAME"
        printf 'DM_PAM_SERVICE=%q\n' "$DM_PAM_SERVICE"
        printf 'DM_PAM_FILE=%q\n' "$DM_PAM_FILE"
        printf 'DM_GREETER=%q\n' "$DM_GREETER"
        printf 'DM_DETECTED_BY=%q\n' "$DM_DETECTED_BY"
        printf 'DM_SUPPORTED=%q\n' "$DM_SUPPORTED"
        ;;
    json)
        python3 - "$DM_NAME" "$DM_PAM_SERVICE" "$DM_PAM_FILE" "$DM_GREETER" "$DM_DETECTED_BY" "$DM_SUPPORTED" <<'PY'
import json, sys
print(json.dumps({
    "display_manager": sys.argv[1],
    "pam_service": sys.argv[2],
    "pam_file": sys.argv[3],
    "greeter": sys.argv[4],
    "detected_by": sys.argv[5],
    "supported": sys.argv[6] == "true",
}, indent=2))
PY
        ;;
    text)
        echo "Display Manager: $DM_NAME (detected by: ${DM_DETECTED_BY:-none})"
        [[ -n "$DM_GREETER" ]] && echo "Greeter: $DM_GREETER"
        echo "PAM Service: ${DM_PAM_SERVICE:-n/a}"
        echo "PAM File: ${DM_PAM_FILE:-n/a}"
        echo "Supported: $DM_SUPPORTED"
        ;;
esac

[[ "$DM_SUPPORTED" == "true" ]]
