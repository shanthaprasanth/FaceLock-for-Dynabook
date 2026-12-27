#!/usr/bin/env bash
# Install a compatible Gaze release (>= 0.7.0) using Gundu Labs' official installer:
#   curl -fsSL https://gaze.gundulabs.com/install.sh | sh
#
# --yes     : non-interactive defaults (required when no TTY is present)
# --no-pam  : do NOT let the official installer edit PAM stacks, preserving
#             greetd, password, fingerprint, and sudo authentication
#
# Official docs (https://gaze.gundulabs.com/main/guide/installation.html):
#   "The installer runs as your normal user and asks for sudo when it needs it.
#    As root it runs without sudo, except on Arch, where AUR helpers refuse to
#    build as root."
#
# This helper never edits /etc/gaze/config.toml and never enrolls a face.
# For mocked tests, FACELOCK_MOCK_GAZE_INSTALLER can point to a stand-in script.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../facelock/common.sh
source "${SCRIPT_DIR}/../facelock/common.sh"

GAZE_INSTALLER_URL="${FACELOCK_GAZE_INSTALLER_URL:-https://gaze.gundulabs.com/install.sh}"
MOCK_INSTALLER="${FACELOCK_MOCK_GAZE_INSTALLER:-}"

# Fixed command string: GAZE_INSTALLER_URL is passed as positional argument $1,
# never interpolated into shell code. pipefail inside bash ensures a curl failure
# is never masked by `sh` exiting 0 on empty input. --no-pam is non-negotiable.
INSTALLER_CMD='set -o pipefail; curl -fsSL -- "$1" | sh -s -- --yes --no-pam'

if [[ -n "$MOCK_INSTALLER" ]]; then
    if [[ ! -x "$MOCK_INSTALLER" ]]; then
        log_err "Mock Gaze installer is not executable: $MOCK_INSTALLER"
        exit 1
    fi
    exec "$MOCK_INSTALLER" --yes --no-pam
fi

# Safety: never fetch or run a live installer against a mocked test root.
if [[ "${FACELOCK_ROOT:-/}" != "/" ]]; then
    log_err "Refusing official Gaze installation under non-root FACELOCK_ROOT='${FACELOCK_ROOT}'."
    log_err "Provide FACELOCK_MOCK_GAZE_INSTALLER for isolated tests."
    exit 1
fi

if ! command -v curl >/dev/null 2>&1; then
    log_err "curl is required to fetch the official Gaze installer from ${GAZE_INSTALLER_URL}."
    exit 1
fi

# Check the target distribution family (respects FACELOCK_ROOT for mocked roots).
OS_ENV_RC=0
OS_ENV_OUT="$("${SCRIPT_DIR}/detect-os.sh" --env)" || OS_ENV_RC=$?
eval "$OS_ENV_OUT"
OS_FAMILY="${FACELOCK_MOCK_OS_FAMILY:-${OS_FAMILY:-unknown}}"

# The official installer runs as a normal user and asks for sudo when needed.
# On Arch/CachyOS AUR helpers refuse root builds, so it must never run as root.
# When invoked through sudo, run the entire pipeline as the original invoking
# user with a valid desktop/sudo environment and verified sudo access.
run_as=()
if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    if [[ "$OS_FAMILY" == "arch" && ( -z "${SUDO_USER:-}" || "$SUDO_USER" == "root" ) ]]; then
        log_err "Official Gaze installer refuses to run as root on Arch/CachyOS (AUR helpers refuse to build as root)."
        log_err "Run 'sudo ./install.sh' from a normal user account so the installer can run Gaze as that user."
        exit 1
    fi
    if [[ -n "${SUDO_USER:-}" && "$SUDO_USER" != "root" ]]; then
        if ! command -v sudo >/dev/null 2>&1; then
            log_err "sudo is required to run the official Gaze installer as '${SUDO_USER}'."
            exit 1
        fi
        passwd_entry="$(getent passwd "$SUDO_USER" 2>/dev/null || true)"
        if [[ -z "$passwd_entry" ]]; then
            log_err "Invoking user '${SUDO_USER}' cannot be resolved; refusing to run the official Gaze installer."
            exit 1
        fi
        IFS=':' read -r _ _ _ _ _ invoking_home invoking_shell <<<"$passwd_entry"
        if [[ -z "$invoking_home" || ! -d "$invoking_home" ]]; then
            log_err "Home directory '${invoking_home}' for invoking user '${SUDO_USER}' is unavailable."
            exit 1
        fi
        if ! sudo -l -U "$SUDO_USER" >/dev/null 2>&1; then
            log_err "Invoking user '${SUDO_USER}' has no usable sudo access; the official Gaze installer needs sudo."
            exit 1
        fi
        # sudo's env_reset drops session variables that Gaze's per-user setup and
        # nested sudo calls need. Pass an explicit environment as argv elements;
        # clear root's SUDO_* variables so nested sudo establishes its own.
        user_env=(
            "HOME=${invoking_home}"
            "USER=${SUDO_USER}"
            "LOGNAME=${SUDO_USER}"
            "SHELL=${invoking_shell}"
            "PATH=${invoking_home}/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin${PATH:+:${PATH}}"
        )
        for var in TERM LANG LC_ALL XDG_RUNTIME_DIR XDG_CONFIG_HOME XDG_DATA_HOME \
                   DISPLAY WAYLAND_DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS \
                   XDG_CURRENT_DESKTOP XDG_SESSION_DESKTOP XDG_SESSION_TYPE \
                   DESKTOP_SESSION SUDO_ASKPASS SUDO_PROMPT FACELOCK_GAZE_INSTALLER_URL; do
            if [[ -n "${!var:-}" ]]; then
                user_env+=("${var}=${!var}")
            fi
        done
        # sudo's env_reset often drops XDG_RUNTIME_DIR. Re-derive the invoking
        # user's runtime directory when it is absent so the installer and its
        # nested sudo calls get a valid session environment.
        if [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then
            candidate_runtime="/run/user/$(id -u "$SUDO_USER")"
            if [[ -d "$candidate_runtime" ]]; then
                user_env+=("XDG_RUNTIME_DIR=${candidate_runtime}")
            fi
        fi
        run_as=(sudo -u "$SUDO_USER" -- env -u SUDO_USER -u SUDO_UID -u SUDO_GID -u SUDO_COMMAND "${user_env[@]}")
    fi
fi

log_info "Installing Gaze via official installer: ${GAZE_INSTALLER_URL} (--yes --no-pam)"
# Run the whole curl|sh pipeline under the same execution context (pipefail active).
if [[ ${#run_as[@]} -gt 0 ]]; then
    "${run_as[@]}" bash -c "$INSTALLER_CMD" _ "$GAZE_INSTALLER_URL"
else
    bash -c "$INSTALLER_CMD" _ "$GAZE_INSTALLER_URL"
fi
