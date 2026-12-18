#!/bin/sh
# FaceLock uninstaller.
# Removes only FaceLock-owned files. Keeps enrollment/config by default.

set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
FACELOCK_HOME=${FACELOCK_HOME:-"$SCRIPT_DIR"}
FACELOCK_DATA_DIR=${FACELOCK_DATA_DIR:-"$HOME/.local/share/facelock"}
FACELOCK_CONFIG_DIR=${FACELOCK_CONFIG_DIR:-"$HOME/.config/facelock"}
FACELOCK_BIN_DIR=${FACELOCK_BIN_DIR:-"$HOME/.local/bin"}
SYSTEMD_USER_DIR="$HOME/.config/systemd/user"
APPLICATIONS_DIR="$HOME/.local/share/applications"
SERVICE_NAME="facelock-ir.service"
SERVICE_PATH="$SYSTEMD_USER_DIR/$SERVICE_NAME"
DESKTOP_FILE="$APPLICATIONS_DIR/facelock.desktop"
APP_DIR="$FACELOCK_DATA_DIR/app"
ROLLBACK_MANIFEST="$FACELOCK_DATA_DIR/uninstall-rollback.json"
HYPR_CONF="$HOME/.config/hypr/hyprlock.conf"

DRY_RUN=0
ASSUME_YES=0
FORCE=0
VERBOSE=0
KEEP_DATA=1
PURGE_DATA=0

usage() {
    cat <<'USAGE'
Usage: uninstall.sh [options]

Remove FaceLock-owned files. By default keeps enrollment and config.

Options:
  --keep-data          Keep enrollment/config/data (default)
  --purge-data         Remove FaceLock data/config (requires --yes)
  --dry-run            Print actions without making changes
  --yes                Non-interactive confirmation
  --force              Allow removal of FaceLock-owned config files when ambiguous
  --verbose            Print extra diagnostics
  -h, --help           Show this help

Safety:
  - Stops/disables only facelock-ir.service.
  - Never touches PAM/greeter/authentication settings.
  - Never deletes models or legacy enrollment unless --purge-data --yes.
  - Restores hyprlock.conf from .facelock-bak-* only when a FaceLock marker is present.
USAGE
}

log() { printf '%s\n' "$*"; }
section() { printf '\n==> %s\n' "$*"; }
info() { printf '  - %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*" >&2; }
die() { printf 'Error: %s\n' "$*" >&2; exit 1; }
vlog() { if [ "$VERBOSE" -eq 1 ]; then printf '  [verbose] %s\n' "$*"; fi; }

run() {
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '  [dry-run]'; printf ' %s' "$@"; printf '\n'
        return 0
    fi
    vlog "run: $*"
    "$@"
}

confirm() {
    prompt=$1
    if [ "$ASSUME_YES" -eq 1 ]; then
        info "auto-yes: $prompt"
        return 0
    fi
    if [ ! -t 0 ]; then
        warn "non-interactive shell; refusing without --yes: $prompt"
        return 1
    fi
    printf '  ? %s [y/N] ' "$prompt"
    read -r ans || return 1
    case "$ans" in
        y|Y|yes|YES) return 0 ;;
        *) return 1 ;;
    esac
}

have_cmd() { command -v "$1" >/dev/null 2>&1; }

parse_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --keep-data) KEEP_DATA=1; PURGE_DATA=0 ;;
            --purge-data) PURGE_DATA=1; KEEP_DATA=0 ;;
            --dry-run) DRY_RUN=1 ;;
            --yes) ASSUME_YES=1 ;;
            --force) FORCE=1 ;;
            --verbose) VERBOSE=1 ;;
            -h|--help) usage; exit 0 ;;
            *) die "unknown argument: $1 (use --help)" ;;
        esac
        shift
    done

    if [ "$PURGE_DATA" -eq 1 ] && [ "$ASSUME_YES" -ne 1 ]; then
        die "--purge-data requires --yes (this removes FaceLock data/config; models in source are never deleted)"
    fi
}

# Manifest helpers (JSON lines written via python if available, else plain text fallback).
MANIFEST_ITEMS=""
record_manifest() {
    kind=$1
    path=$2
    detail=$3
    # Escape quotes minimally for JSON.
    safe_path=$(printf '%s' "$path" | sed 's/\\/\\\\/g; s/"/\\"/g')
    safe_detail=$(printf '%s' "$detail" | sed 's/\\/\\\\/g; s/"/\\"/g')
    entry="{\"kind\":\"$kind\",\"path\":\"$safe_path\",\"detail\":\"$safe_detail\"}"
    if [ -z "$MANIFEST_ITEMS" ]; then
        MANIFEST_ITEMS="$entry"
    else
        MANIFEST_ITEMS="$MANIFEST_ITEMS,$entry"
    fi
}

write_manifest() {
    [ "$DRY_RUN" -eq 1 ] && { info "dry-run: would write rollback manifest: $ROLLBACK_MANIFEST"; return 0; }
    mkdir -p "$FACELOCK_DATA_DIR"
    ts=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date 2>/dev/null || echo unknown)
    tmp="$ROLLBACK_MANIFEST.tmp.$$"
    cat > "$tmp" <<JSON
{
  "timestamp": "$ts",
  "dry_run": false,
  "keep_data": $KEEP_DATA,
  "purge_data": $PURGE_DATA,
  "removed": [${MANIFEST_ITEMS}]
}
JSON
    mv "$tmp" "$ROLLBACK_MANIFEST"
    info "Rollback manifest: $ROLLBACK_MANIFEST"
}

remove_file_if_owned() {
    path=$1
    desc=$2
    if [ ! -e "$path" ] && [ ! -L "$path" ]; then
        vlog "not present: $path"
        return 0
    fi
    info "remove $desc: $path"
    record_manifest "remove" "$path" "$desc"
    run rm -f "$path"
}

remove_dir_if_empty() {
    path=$1
    desc=$2
    if [ ! -d "$path" ]; then
        return 0
    fi
    if [ "$(ls -A "$path" 2>/dev/null)" ]; then
        vlog "not empty, keeping: $path"
        return 0
    fi
    info "remove empty dir $desc: $path"
    record_manifest "rmdir" "$path" "$desc"
    run rmdir "$path"
}

stop_service() {
    section "Systemd user service"
    if ! have_cmd systemctl; then
        warn "systemctl not found; skipping service stop/disable."
        return 0
    fi

    # Only touch facelock-ir.service.
    if systemctl --user is-active --quiet "$SERVICE_NAME" 2>/dev/null; then
        info "Stopping $SERVICE_NAME"
        run systemctl --user stop "$SERVICE_NAME" || true
        record_manifest "service" "$SERVICE_NAME" "stopped"
    else
        info "$SERVICE_NAME is not active."
    fi

    if systemctl --user is-enabled --quiet "$SERVICE_NAME" 2>/dev/null; then
        info "Disabling $SERVICE_NAME"
        run systemctl --user disable "$SERVICE_NAME" || true
        record_manifest "service" "$SERVICE_NAME" "disabled"
    else
        info "$SERVICE_NAME is not enabled."
    fi

    remove_file_if_owned "$SERVICE_PATH" "user systemd unit"
    run systemctl --user daemon-reload || true
}

remove_bins() {
    section "CLI commands"
    for name in facelock facelock-status facelock-enroll facelock-camera-check; do
        path="$FACELOCK_BIN_DIR/$name"
        if [ -L "$path" ]; then
            target=$(readlink "$path" 2>/dev/null || true)
            case "$target" in
                "$FACELOCK_HOME/bin/$name"|"$APP_DIR/bin/$name"|"$FACELOCK_DATA_DIR"/*)
                    remove_file_if_owned "$path" "symlink to FaceLock"
                    ;;
                *)
                    if [ "$FORCE" -eq 1 ]; then
                        warn "Removing symlink with unexpected target due to --force: $path -> $target"
                        remove_file_if_owned "$path" "symlink (forced)"
                    else
                        warn "Skipping $path: points to unexpected target '$target' (use --force to remove)"
                    fi
                    ;;
            esac
        elif [ -e "$path" ]; then
            warn "Skipping non-symlink $path (not removing unrelated file)"
        fi
    done
}

remove_launcher() {
    section "Desktop launcher"
    remove_file_if_owned "$DESKTOP_FILE" "desktop launcher"
}

restore_hyprlock() {
    section "Hyprlock config"
    if [ ! -f "$HYPR_CONF" ]; then
        info "No hyprlock config found."
        return 0
    fi

    if ! grep -q "# BEGIN FACELOCK VISUAL STATUS\|facelock-status" "$HYPR_CONF" 2>/dev/null; then
        info "Hyprlock config has no FaceLock marker; leaving unchanged."
        return 0
    fi

    # Find newest backup.
    latest_bak=""
    for f in "$HYPR_CONF".facelock-bak-*; do
        [ -f "$f" ] || continue
        latest_bak="$f"
    done
    # Pick the lexicographically last (timestamped) backup.
    if [ -z "$latest_bak" ]; then
        # Try to find by glob ordering
        latest_bak=$(ls -1 "$HYPR_CONF".facelock-bak-* 2>/dev/null | tail -n 1 || true)
    fi

    if [ -n "$latest_bak" ] && [ -f "$latest_bak" ]; then
        info "Restoring hyprlock config from backup: $latest_bak"
        record_manifest "restore" "$HYPR_CONF" "restored from $latest_bak"
        if [ "$DRY_RUN" -eq 1 ]; then
            printf '  [dry-run] cp -p %s %s\n' "$latest_bak" "$HYPR_CONF"
        else
            cp -p "$latest_bak" "$HYPR_CONF"
        fi
        return 0
    fi

    # No backup: remove only the marked block if present.
    if grep -q "# BEGIN FACELOCK VISUAL STATUS" "$HYPR_CONF" 2>/dev/null; then
        info "No backup found; removing only the FaceLock-marked block from $HYPR_CONF"
        record_manifest "edit" "$HYPR_CONF" "removed FaceLock marked block"
        if [ "$DRY_RUN" -eq 1 ]; then
            printf '  [dry-run] remove FaceLock block from %s\n' "$HYPR_CONF"
        else
            tmp="$HYPR_CONF.facelock-tmp.$$"
            awk '
              BEGIN {skip=0}
              /^# BEGIN FACELOCK VISUAL STATUS$/ {skip=1; next}
              /^# END FACELOCK VISUAL STATUS$/ {skip=0; next}
              skip==0 {print}
            ' "$HYPR_CONF" > "$tmp"
            mv "$tmp" "$HYPR_CONF"
        fi
    else
        warn "FaceLock marker found but no backup and no managed block markers; leaving $HYPR_CONF unchanged."
        warn "Remove the FaceLock label manually if desired."
    fi
}

safe_remove_owned_dir() {
    path=$1
    desc=$2
    case "$path" in
        "$FACELOCK_DATA_DIR"/app|"$FACELOCK_DATA_DIR"/app/*|"$FACELOCK_CONFIG_DIR"|"$FACELOCK_DATA_DIR")
            ;;
        *)
            warn "Refusing to remove unexpected dir (not a FaceLock-owned path): $path"
            return 1
            ;;
    esac
    if [ ! -d "$path" ]; then
        return 0
    fi
    info "Removing $desc: $path"
    record_manifest "remove-dir" "$path" "$desc"
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '  [dry-run] remove tree %s\n' "$path"
        return 0
    fi
    # Remove only within the owned directory (no recursive force-delete on arbitrary paths).
    find "$path" -depth -mindepth 1 -type f -exec rm -f {} + 2>/dev/null || true
    find "$path" -depth -mindepth 1 -type l -exec rm -f {} + 2>/dev/null || true
    find "$path" -depth -type d -empty -exec rmdir {} + 2>/dev/null || true
    rmdir "$path" 2>/dev/null || true
    if [ -d "$path" ]; then
        warn "Could not fully remove $path (unexpected contents); leaving in place."
        return 1
    fi
}

remove_app_dir() {
    section "Installed app copy"
    if [ -d "$APP_DIR" ]; then
        safe_remove_owned_dir "$APP_DIR" "FaceLock app copy"
    else
        info "No app copy at $APP_DIR"
    fi
}

purge_data() {
    section "Data/config purge"
    if [ "$PURGE_DATA" -ne 1 ]; then
        info "Keeping data/config (default)."
        info "Enrollment: $FACELOCK_DATA_DIR/face-ir.npz"
        info "Config:     $FACELOCK_CONFIG_DIR/config.toml"
        return 0
    fi

    warn "Purging FaceLock data/config as requested (--purge-data --yes)."
    warn "Legacy Aegis Face data and source models are NOT removed."

    # Remove only FaceLock-owned config/data paths.
    if [ -d "$FACELOCK_CONFIG_DIR" ]; then
        safe_remove_owned_dir "$FACELOCK_CONFIG_DIR" "config dir (purged)"
    fi

    if [ -d "$FACELOCK_DATA_DIR" ]; then
        safe_remove_owned_dir "$FACELOCK_DATA_DIR" "data dir (purged)"
    fi
}

print_summary() {
    section "Uninstall summary"
    info "FaceLock service/launchers/bins were removed where owned."
    if [ "$PURGE_DATA" -eq 1 ]; then
        info "FaceLock data/config were purged."
    else
        info "Data/config were kept."
    fi
    info "Source checkout was NOT removed: $FACELOCK_HOME"
    info "Legacy Aegis Face data/models were NOT removed."
}

main() {
    parse_args "$@"
    section "FaceLock uninstall"
    info "dry-run=$DRY_RUN yes=$ASSUME_YES force=$FORCE keep-data=$KEEP_DATA purge-data=$PURGE_DATA"
    stop_service
    remove_bins
    remove_launcher
    restore_hyprlock
    remove_app_dir
    # Write manifest before purge so the record survives in dry-run? For purge we still write to temp location.
    if [ "$PURGE_DATA" -eq 1 ]; then
        # Write manifest to /tmp-style location inside HOME if data dir will be removed.
        SAFE_MANIFEST="$HOME/.local/share/facelock-uninstall-rollback.json"
        ROLLBACK_MANIFEST="$SAFE_MANIFEST"
    fi
    write_manifest
    purge_data
    print_summary
}

main "$@"
