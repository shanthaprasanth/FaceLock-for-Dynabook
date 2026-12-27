#!/usr/bin/env bash
# Restore backed-up PAM files or cleanly strip FaceLock blocks if modified externally

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../facelock/common.sh
source "${SCRIPT_DIR}/../facelock/common.sh"

DRY_RUN="false"
FORCE="false"
ROLLBACK="false"

for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN="true" ;;
        --force) FORCE="true" ;;
        --rollback) ROLLBACK="true" ;;
        -h|--help)
            echo "Usage: $0 [--dry-run] [--force] [--rollback]"
            exit 0
            ;;
        *)
            log_err "Unknown argument: $arg"
            exit 2
            ;;
    esac
done

MANIFEST_FILE="${FACELOCK_STATE_DIR}/manifest.json"
if [[ ! -f "$MANIFEST_FILE" ]]; then
    log_info "No FaceLock backup manifest found at $MANIFEST_FILE; nothing to restore."
    exit 0
fi

python3 - "$MANIFEST_FILE" "${SCRIPT_DIR}/../facelock/pam_manager.py" "${SCRIPT_DIR}/../integrations/gdm" "$DRY_RUN" "$FORCE" "$ROLLBACK" <<'PY'
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

manifest_path = Path(sys.argv[1])
pam_mgr = Path(sys.argv[2])
gdm_dir = Path(sys.argv[3])
dry_run = sys.argv[4] == "true"
force = sys.argv[5] == "true"
rollback = sys.argv[6] == "true"


def strip_managed_block(orig: Path, service: str, dry_run: bool) -> None:
    """Strip only FaceLock's managed block, using the GDM-specific stripper when needed."""
    if service == "gdm" and orig.name == "gdm-face":
        cmd = [sys.executable, str(gdm_dir / "gdm_pam.py"), "strip", str(orig)]
    elif service == "gdm" and orig.name == "99-gaze":
        cmd = [sys.executable, str(gdm_dir / "gnome_extension.py"), "strip", str(orig)]
    else:
        cmd = [sys.executable, str(pam_mgr), "remove", str(orig)]
    if dry_run:
        cmd.append("--dry-run")
    subprocess.run(cmd, check=True)


def atomic_restore_with_metadata(bak: Path, orig: Path) -> None:
    """Atomically restore bak to orig, preserving UID, GID, mode, and timestamps."""
    st = os.stat(bak)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{orig.name}.restore.", dir=str(orig.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as dst, bak.open("rb") as src:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        os.chown(tmp_path, st.st_uid, st.st_gid)
        shutil.copystat(bak, tmp_path)
        os.replace(tmp_path, orig)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


data = json.loads(manifest_path.read_text(encoding="utf-8"))
files = data.get("files", [])
if not files:
    print("[INFO] Manifest contains no modified files.")
    sys.exit(0)

remaining = []
for entry in files:
    orig = Path(entry["original_path"])
    bak = Path(entry["backup_path"]) if entry.get("backup_path") else None
    action = entry.get("action", "modified")
    managed_sha = entry.get("managed_sha256", "")

    service = entry.get("service", "unknown")

    if orig.is_symlink() and not force:
        print(
            f"[WARN] {orig} is a symlink; refusing to overwrite/remove it without --force."
        )
        remaining.append(entry)
        continue

    if not orig.exists():
        print(f"[WARN] Original file no longer exists: {orig}")
        continue

    current_sha = hashlib.sha256(orig.read_bytes()).hexdigest() if orig.is_file() and not orig.is_symlink() else ""
    modified_externally = bool(managed_sha and current_sha != managed_sha)

    if action == "created":
        if modified_externally and not force and not rollback:
            if service == "gdm" and orig.name in {"gdm-face", "99-gaze"}:
                # Preserve external edits while removing the unsafe/unwanted FaceLock block.
                print(
                    f"[WARN] {orig} was created by FaceLock and edited afterwards; "
                    "stripping only the FaceLock managed block (use --force to remove the file)."
                )
                strip_managed_block(orig, service, dry_run)
            else:
                print(
                    f"[WARN] {orig} was created by FaceLock but modified afterwards; "
                    "preserving file (use --force to remove)."
                )
            remaining.append(entry)
        elif dry_run:
            print(f"[DRY-RUN] Would remove FaceLock-created file {orig}")
            remaining.append(entry)
        else:
            orig.unlink()
            print(f"[OK] Removed FaceLock-created file {orig}")
        continue

    if modified_externally and not force and not rollback:
        print(
            f"[WARN] {orig} was modified after FaceLock installation. "
            "Removing only the FaceLock managed block to preserve your changes."
        )
        strip_managed_block(orig, service, dry_run)
    else:
        if bak is None or not bak.exists():
            print(f"[WARN] Backup missing for {orig} ({bak}); removing managed block only.")
            strip_managed_block(orig, service, dry_run)
        elif dry_run:
            print(f"[DRY-RUN] Would restore {orig} from {bak}")
            remaining.append(entry)
        else:
            atomic_restore_with_metadata(bak, orig)
            print(f"[OK] Restored {orig} from {bak}")

if not dry_run:
    if remaining:
        data["files"] = remaining
        manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    else:
        manifest_path.unlink(missing_ok=True)
PY
