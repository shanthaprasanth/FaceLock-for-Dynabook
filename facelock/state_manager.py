#!/usr/bin/env python3
"""Atomic file writes and SHA-256 manifest/backup tracking for FaceLock.

The manifest schema is intentionally compatible with scripts/backup.sh and
scripts/restore.sh:

    {"version": 1, "files": [
        {"service": "...", "action": "created"|"modified",
         "original_path": "...", "backup_path": "...",
         "original_sha256": "...", "managed_sha256": "...",
         "timestamp": "YYYYMMDDTHHMMSS"}
    ]}

All writes are atomic and refuse symlink targets. Recording a created file or
backup happens *before* the target is modified, so an interrupted installation
can always be rolled back cleanly.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional


class StateError(RuntimeError):
    """Raised when a state write is unsafe or fails."""


def state_dir() -> Path:
    override = os.environ.get("FACELOCK_STATE_DIR")
    if override:
        return Path(override)
    root = os.environ.get("FACELOCK_ROOT", "/")
    return Path(root.rstrip("/")) / "var" / "lib" / "facelock"


def manifest_path() -> Path:
    return state_dir() / "manifest.json"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def _check_destination(path: Path) -> None:
    if path.is_symlink():
        raise StateError(f"Refusing to write through symlink: {path}")
    parent = path.parent
    if parent.is_symlink():
        raise StateError(f"Refusing to write inside symlinked directory: {parent}")
    if not parent.is_dir():
        raise StateError(f"Parent directory does not exist: {parent}")
    parent_mode = parent.stat().st_mode
    if parent_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise StateError(
            f"Refusing to write in group/world-writable directory: {parent} "
            f"(mode {stat.S_IMODE(parent_mode):04o})"
        )


def atomic_write(
    path: Path,
    content: str | bytes,
    mode: Optional[int] = None,
) -> None:
    """Atomically write content to path, preserving existing ownership/mode.

    Refuses symlink destinations and group/world-writable parent directories.
    """
    _check_destination(path)
    data = content.encode("utf-8") if isinstance(content, str) else content
    existing_stat: Optional[os.stat_result] = None
    if path.exists():
        if path.is_symlink():
            raise StateError(f"Refusing to overwrite symlink: {path}")
        existing_stat = path.stat()

    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.facelock.", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())

        if existing_stat is not None:
            try:
                os.chown(tmp, existing_stat.st_uid, existing_stat.st_gid)
            except PermissionError:
                pass
            final_mode = mode if mode is not None else stat.S_IMODE(existing_stat.st_mode)
        else:
            final_mode = mode if mode is not None else 0o644
        os.chmod(tmp, final_mode)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def load_manifest(path: Optional[Path] = None) -> Dict[str, object]:
    mpath = path or manifest_path()
    if not mpath.is_file() or mpath.is_symlink():
        return {"version": 1, "files": []}
    try:
        data = json.loads(mpath.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("files"), list):
            return {"version": 1, "files": []}
        return data
    except (OSError, ValueError):
        return {"version": 1, "files": []}


def save_manifest(data: Dict[str, object], path: Optional[Path] = None) -> None:
    mpath = path or manifest_path()
    mpath.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(mpath, json.dumps(data, indent=2) + "\n", mode=0o644)


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")


def _find_entry(data: Dict[str, object], original_path: str) -> Optional[Dict[str, object]]:
    for entry in data.get("files", []):  # type: ignore[union-attr]
        if isinstance(entry, dict) and entry.get("original_path") == original_path:
            return entry
    return None


def record_created(
    target: Path,
    service: str,
    managed_sha256: str,
    path: Optional[Path] = None,
) -> None:
    """Record a FaceLock-created file before it is written."""
    mpath = path or manifest_path()
    data = load_manifest(mpath)
    entry = _find_entry(data, str(target))
    if entry is None:
        data["files"].append({  # type: ignore[union-attr]
            "service": service,
            "action": "created",
            "original_path": str(target),
            "backup_path": "",
            "original_sha256": "",
            "managed_sha256": managed_sha256,
            "timestamp": _timestamp(),
        })
    else:
        entry["action"] = "created"
        entry["backup_path"] = ""
        entry["original_sha256"] = ""
        entry["managed_sha256"] = managed_sha256
    save_manifest(data, mpath)


def backup_and_record(
    target: Path,
    service: str,
    managed_sha256: Optional[str] = None,
    path: Optional[Path] = None,
) -> Optional[Path]:
    """Back up an existing FaceLock-managed file before overwriting it.

    Reuses an already recorded backup if one exists, so repeated installs never
    clobber the original pre-FaceLock content.
    """
    mpath = path or manifest_path()
    data = load_manifest(mpath)
    key = str(target)
    entry = _find_entry(data, key)
    if entry is not None and entry.get("backup_path"):
        existing_bak = Path(str(entry["backup_path"]))
        if existing_bak.is_file():
            if managed_sha256 is not None:
                entry["managed_sha256"] = managed_sha256
                save_manifest(data, mpath)
            return existing_bak

    if not target.is_file() or target.is_symlink():
        raise StateError(f"Cannot back up missing or symlinked file: {target}")

    backup_dir = state_dir() / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = _timestamp()
    bak = backup_dir / f"{target.name}.{stamp}.bak"
    atomic_write(bak, target.read_bytes(), mode=0o644)
    shutil.copystat(target, bak)
    original_sha = sha256_file(target)
    managed_sha = managed_sha256 or original_sha

    if entry is None:
        data["files"].append({  # type: ignore[union-attr]
            "service": service,
            "action": "modified",
            "original_path": key,
            "backup_path": str(bak),
            "original_sha256": original_sha,
            "managed_sha256": managed_sha,
            "timestamp": stamp,
        })
    else:
        entry["action"] = "modified"
        entry["backup_path"] = str(bak)
        entry["original_sha256"] = original_sha
        entry["managed_sha256"] = managed_sha
    save_manifest(data, mpath)
    return bak


def record_post_hash(target: Path, path: Optional[Path] = None) -> None:
    """Update managed_sha256 for an already-tracked file."""
    mpath = path or manifest_path()
    data = load_manifest(mpath)
    entry = _find_entry(data, str(target))
    if entry is None:
        return
    entry["managed_sha256"] = sha256_file(target)
    save_manifest(data, mpath)


def list_entries(path: Optional[Path] = None) -> List[Dict[str, object]]:
    data = load_manifest(path)
    return [e for e in data.get("files", []) if isinstance(e, dict)]  # type: ignore[union-attr]
