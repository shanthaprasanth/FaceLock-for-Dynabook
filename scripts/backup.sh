#!/usr/bin/env bash
# Backup a system file before FaceLock modifies it and record it in manifest.json

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../facelock/common.sh
source "${SCRIPT_DIR}/../facelock/common.sh"

DRY_RUN="false"
ACTION="backup"
TARGET_FILE=""
SERVICE_NAME="unknown"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN="true"; shift ;;
        --service) SERVICE_NAME="$2"; shift 2 ;;
        --record-post-hash) ACTION="post-hash"; shift ;;
        --record-created) ACTION="created"; shift ;;
        -h|--help)
            echo "Usage: $0 [--dry-run] [--service NAME] [--record-post-hash|--record-created] <file>"
            exit 0
            ;;
        *)
            TARGET_FILE="$1"
            shift
            ;;
    esac
done

if [[ -z "$TARGET_FILE" ]]; then
    log_err "Target file is required"
    exit 2
fi

if [[ ! -f "$TARGET_FILE" ]]; then
    log_err "Cannot back up missing file: $TARGET_FILE"
    exit 1
fi

BACKUP_DIR="${FACELOCK_STATE_DIR}/backups"
MANIFEST_FILE="${FACELOCK_STATE_DIR}/manifest.json"

if [[ "$DRY_RUN" == "true" ]]; then
    log_dry "Would back up $TARGET_FILE to $BACKUP_DIR and update $MANIFEST_FILE"
    exit 0
fi

mkdir -p "$BACKUP_DIR"

if [[ "$ACTION" == "post-hash" ]]; then
    python3 - "$MANIFEST_FILE" "$TARGET_FILE" <<'PY'
import hashlib, json, sys
from pathlib import Path

manifest_path = Path(sys.argv[1])
target_path = Path(sys.argv[2])
if not manifest_path.exists():
    sys.exit(0)
data = json.loads(manifest_path.read_text(encoding="utf-8"))
sha = hashlib.sha256(target_path.read_bytes()).hexdigest()
for entry in data.get("files", []):
    if entry.get("original_path") == str(target_path):
        entry["managed_sha256"] = sha
manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY
    exit 0
fi

if [[ "$ACTION" == "created" ]]; then
    python3 - "$MANIFEST_FILE" "$TARGET_FILE" "$SERVICE_NAME" <<'PY'
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path

manifest_path = Path(sys.argv[1])
target_path = Path(sys.argv[2])
service = sys.argv[3]

if manifest_path.exists():
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
else:
    data = {"version": 1, "files": []}

sha = hashlib.sha256(target_path.read_bytes()).hexdigest()
for entry in data.get("files", []):
    if entry.get("original_path") == str(target_path):
        entry["action"] = "created"
        entry["managed_sha256"] = sha
        manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        sys.exit(0)

data["files"].append({
    "service": service,
    "action": "created",
    "original_path": str(target_path),
    "backup_path": "",
    "original_sha256": "",
    "managed_sha256": sha,
    "timestamp": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S"),
})
manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY
    log_ok "Recorded created file $TARGET_FILE in manifest"
    exit 0
fi

STAMP="$(date +%Y%m%dT%H%M%S)"
SAFE_NAME="$(basename "$TARGET_FILE")"
BACKUP_PATH="${BACKUP_DIR}/${SAFE_NAME}.${STAMP}.bak"

# Avoid overwriting an existing backup for the same original file if already backed up
EXISTING_BACKUP="$(python3 - "$MANIFEST_FILE" "$TARGET_FILE" <<'PY'
import json, sys
from pathlib import Path
m = Path(sys.argv[1])
if not m.exists():
    sys.exit(0)
data = json.loads(m.read_text(encoding="utf-8"))
for e in data.get("files", []):
    if e.get("original_path") == sys.argv[2]:
        print(e.get("backup_path", ""))
        break
PY
)"

if [[ -n "$EXISTING_BACKUP" && -f "$EXISTING_BACKUP" ]]; then
    log_info "Backup already recorded for $TARGET_FILE at $EXISTING_BACKUP"
    exit 0
fi

cp -p "$TARGET_FILE" "$BACKUP_PATH"

python3 - "$MANIFEST_FILE" "$TARGET_FILE" "$BACKUP_PATH" "$SERVICE_NAME" "$STAMP" <<'PY'
import hashlib, json, sys
from pathlib import Path

manifest_path = Path(sys.argv[1])
target_path = Path(sys.argv[2])
backup_path = sys.argv[3]
service = sys.argv[4]
stamp = sys.argv[5]

if manifest_path.exists():
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
else:
    data = {"version": 1, "files": []}

orig_sha = hashlib.sha256(target_path.read_bytes()).hexdigest()
data["files"].append({
    "service": service,
    "original_path": str(target_path),
    "backup_path": backup_path,
    "original_sha256": orig_sha,
    "managed_sha256": orig_sha,
    "timestamp": stamp,
})
manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY

log_ok "Backed up $TARGET_FILE -> $BACKUP_PATH"
