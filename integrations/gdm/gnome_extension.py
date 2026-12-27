#!/usr/bin/env python3
"""Gaze GNOME Shell extension (`gaze@gundulabs.com`) and GDM dconf lifecycle manager.

Gaze 0.7.0 upstream facts (verified against `gaze-gnome-extension` packaging and
https://gaze.gundulabs.com/main/guide/gnome.html):
- Extension UUID: `gaze@gundulabs.com` in `/usr/share/gnome-shell/extensions/gaze@gundulabs.com/`
- Upstream `metadata.json` declares `shell-version` 45..51 and `session-modes`
  `["user", "unlock-dialog", "gdm"]`; the *installed* metadata is authoritative.
- GDM face authentication is disabled by default; `/etc/dconf/db/gdm.d/99-gaze`
  sets `[org/gnome/shell/extensions/gaze] enable-face-authentication=true`
  and `dconf update` compiles the GDM database.
- `dconf update` does NOT activate the extension in a running GNOME Shell.
  Shell scans extension directories at session start, so `gnome-extensions enable`
  fails before a reboot/session restart; a reboot or GDM restart is required.
- GDM's `org.gnome.shell disable-user-extensions=true` stops Gaze from loading
  in the greeter even with valid dconf keyfiles.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent.parent
sys.path.insert(0, str(PROJECT_DIR / "facelock"))

import state_manager  # noqa: E402

EXTENSION_UUID = "gaze@gundulabs.com"
EXTENSION_REL_DIR = Path("usr/share/gnome-shell/extensions") / EXTENSION_UUID
DCONF_REL_FILE = Path("etc/dconf/db/gdm.d/99-gaze")
GSETTINGS_SCHEMA = "org.gnome.shell.extensions.gaze"
GSETTINGS_KEY = "enable-face-authentication"
UPSTREAM_DOCUMENTED_SHELL_RANGE = "45-51 (Gaze 0.7.0 upstream metadata.json / GNOME guide)"

DCONF_BEGIN = "# >>> FaceLock-for-Dynabook GDM dconf managed block >>>"
DCONF_END = "# <<< FaceLock-for-Dynabook GDM dconf managed block <<<"

Tuple_result = tuple[Dict[str, object], int]


def root_path(root: Path, rel: Path) -> Path:
    return root / rel


def parse_shell_major(version_str: str) -> Optional[int]:
    m = re.search(r"(\d+)(?:\.\d+)*", version_str.strip())
    if not m:
        return None
    return int(m.group(1))


def detect_gnome_shell_version() -> Optional[str]:
    mock_ver = os.environ.get("FACELOCK_MOCK_GNOME_SHELL_VERSION")
    if mock_ver is not None:
        return mock_ver.strip() or None
    exe = shutil.which("gnome-shell")
    if not exe:
        return None
    try:
        out = subprocess.check_output([exe, "--version"], text=True, stderr=subprocess.DEVNULL)
        return out.strip()
    except Exception:
        return None


def _version_in_declared(major: int, declared: List[str]) -> bool:
    for entry in declared:
        entry = entry.strip()
        if re.fullmatch(rf"{major}(?:\.\d+)*", entry):
            return True
    return False


def _read_dconf_enabled(text: str) -> bool:
    normalized = text.replace(" ", "")
    return (
        "[org/gnome/shell/extensions/gaze]" in normalized
        and "enable-face-authentication=true" in normalized
    )


def check_gdm_disable_user_extensions(root: Path, dry_run: bool = False) -> Dict[str, object]:
    """Read GDM's `disable-user-extensions` key when the environment permits it.

    Upstream requires:
      sudo env DCONF_PROFILE=gdm XDG_CONFIG_HOME=/var/lib/gdm/seat0/config \
        gsettings get org.gnome.shell disable-user-extensions
    On systems where sudo is required and unavailable, the result is `unknown`
    and the operator must check manually (documented in docs/GDM_INTEGRATION.md).
    """
    override = os.environ.get("FACELOCK_MOCK_GDM_DISABLE_EXTENSIONS")
    if not override and os.environ.get("FACELOCK_MOCK_GSETTINGS"):
        # In mocked test environments do not query the host's real dconf database.
        override = os.environ["FACELOCK_MOCK_GSETTINGS"]
    exe = override if override else shutil.which("gsettings")
    if not exe:
        return {"value": "unknown", "reason": "gsettings_unavailable"}
    cmd = [exe, "get", "org.gnome.shell", "disable-user-extensions"]
    if dry_run:
        return {"value": "unknown", "reason": "dry_run", "cmd": cmd}
    env = os.environ.copy()
    env.setdefault("DCONF_PROFILE", "gdm")
    seat_config = root / "var/lib/gdm/seat0/config"
    if not os.environ.get("FACELOCK_MOCK_GDM_DISABLE_EXTENSIONS"):
        env["XDG_CONFIG_HOME"] = str(seat_config if root != Path("/") else Path("/var/lib/gdm/seat0/config"))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=10)
        val = proc.stdout.strip().lower()
        if proc.returncode == 0 and val in {"true", "false"}:
            return {"value": val, "cmd": cmd}
    except Exception:
        pass
    return {"value": "unknown", "reason": "gsettings_get_failed", "cmd": cmd}


def inspect_extension(root: Path, check_gdm_profile: bool = True) -> Dict[str, object]:
    ext_dir = root_path(root, EXTENSION_REL_DIR)
    meta_file = ext_dir / "metadata.json"
    js_file = ext_dir / "extension.js"
    dconf_file = root_path(root, DCONF_REL_FILE)

    shell_ver_raw = detect_gnome_shell_version()
    shell_major = parse_shell_major(shell_ver_raw) if shell_ver_raw else None

    result: Dict[str, object] = {
        "uuid": EXTENSION_UUID,
        "extension_dir": str(ext_dir),
        "installed": ext_dir.is_dir(),
        "metadata_present": meta_file.is_file(),
        "extension_js_present": js_file.is_file(),
        "metadata_valid": False,
        "extension_version": None,
        "declared_shell_versions": [],
        "session_modes": [],
        "settings_schema": None,
        "upstream_documented_shell_range": UPSTREAM_DOCUMENTED_SHELL_RANGE,
        "gnome_shell_version": shell_ver_raw,
        "gnome_shell_major": shell_major,
        "shell_compatible": None,
        "gdm_session_mode_declared": False,
        "dconf_file": str(dconf_file),
        "dconf_present": dconf_file.is_file(),
        "dconf_enabled": False,  # keyfile state ONLY, not activation
        "gdm_dconf_face_enabled": False,
        "dconf_managed": False,
        "extension_activation_verified": False,
        "activation_status": "unverified",
        "gdm_disable_user_extensions": "unknown",
        "issues": [],
        "warnings": [],
    }
    issues: List[str] = []
    warnings: List[str] = []

    if not ext_dir.is_dir():
        issues.append(
            f"Gaze GNOME extension not installed at {ext_dir}. "
            "Install the `gaze-gnome-extension` package."
        )
    elif not meta_file.is_file():
        issues.append(f"Extension metadata.json missing at {meta_file}.")
    elif not js_file.is_file():
        issues.append(f"Extension entry point extension.js missing at {ext_dir}.")
    else:
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            if meta.get("uuid") != EXTENSION_UUID:
                issues.append(
                    f"Extension UUID mismatch in metadata.json: expected {EXTENSION_UUID}, got {meta.get('uuid')!r}."
                )
            else:
                result["metadata_valid"] = True
            result["extension_version"] = meta.get("version")
            declared = [str(v) for v in meta.get("shell-version", [])]
            result["declared_shell_versions"] = declared
            modes = [str(v) for v in meta.get("session-modes", [])]
            result["session_modes"] = modes
            result["gdm_session_mode_declared"] = "gdm" in modes
            result["settings_schema"] = meta.get("settings-schema")
            if "gdm" not in modes:
                issues.append(
                    "Extension metadata session-modes does not declare 'gdm'; "
                    "GDM face login cannot be verified."
                )
            if result["settings_schema"] != GSETTINGS_SCHEMA:
                warnings.append(
                    f"Extension settings-schema is {result['settings_schema']!r}; "
                    f"expected {GSETTINGS_SCHEMA!r}."
                )
            if shell_major is None:
                warnings.append(
                    "GNOME Shell version could not be detected; compatibility is unverified."
                )
            elif declared:
                compat = _version_in_declared(shell_major, declared)
                result["shell_compatible"] = compat
                if not compat:
                    issues.append(
                        f"GNOME Shell {shell_major} is not declared in installed extension "
                        f"metadata shell-version {declared}."
                    )
            else:
                result["shell_compatible"] = None
                issues.append("Installed extension metadata.json declares no shell-version.")
        except Exception as exc:
            issues.append(f"Failed to parse {meta_file}: {exc}")

    if dconf_file.is_symlink():
        issues.append(f"GDM dconf keyfile is a symlink: {dconf_file}")
    elif dconf_file.is_file():
        text = dconf_file.read_text(encoding="utf-8")
        result["dconf_managed"] = DCONF_BEGIN in text and DCONF_END in text
        enabled = _read_dconf_enabled(text)
        result["dconf_enabled"] = enabled
        result["gdm_dconf_face_enabled"] = enabled

    if check_gdm_profile:
        disable_check = check_gdm_disable_user_extensions(root)
        result["gdm_disable_user_extensions"] = disable_check["value"]
    if result["gdm_disable_user_extensions"] == "true":
        issues.append(
            "GDM has org.gnome.shell disable-user-extensions=true; Gaze cannot load in the "
            "greeter. Remove /var/lib/gdm/seat0/config/dconf/user (or /var/lib/gdm3 on "
            "Debian/Ubuntu), then reboot."
        )

    warnings.append(
        "dconf keyfile state does not prove extension activation; a reboot or GNOME Shell/GDM "
        "restart is required after first install, and `gnome-extensions info "
        f"{EXTENSION_UUID}` must report ENABLED in a live session."
    )

    result["issues"] = issues
    result["warnings"] = warnings
    return result


def render_dconf_content() -> str:
    return "\n".join(
        [
            DCONF_BEGIN,
            "[org/gnome/shell/extensions/gaze]",
            "enable-face-authentication=true",
            DCONF_END,
            "",
        ]
    )


def strip_dconf_block(path: Path, dry_run: bool = False) -> str:
    """Remove only the FaceLock managed block from a dconf keyfile."""
    if path.is_symlink():
        return "symlink_refused"
    if not path.is_file():
        return "not_present"
    text = path.read_text(encoding="utf-8")
    if DCONF_BEGIN not in text or DCONF_END not in text:
        return "not_managed"
    lines = text.splitlines()
    kept: List[str] = []
    inside = False
    for line in lines:
        if line.strip() == DCONF_BEGIN:
            inside = True
            continue
        if inside and line.strip() == DCONF_END:
            inside = False
            continue
        if not inside:
            kept.append(line)
    remaining = "\n".join(kept) + ("\n" if text.endswith("\n") else "")
    if not dry_run:
        state_manager.atomic_write(path, remaining)
    return "removed"


def _run_hook(env_var: str, default_cmd: List[str], dry_run: bool, extra_env: Optional[Dict[str, str]] = None) -> Dict[str, object]:
    override = os.environ.get(env_var)
    exe = override if override else shutil.which(default_cmd[0])
    if not exe:
        return {"cmd": default_cmd, "status": "skipped_command_missing"}
    cmd = [exe, *default_cmd[1:]]
    if dry_run:
        return {"cmd": cmd, "status": "dry_run"}
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return {
        "cmd": cmd,
        "status": "ok" if proc.returncode == 0 else "failed",
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def enable_dconf_and_extension(root: Path, dry_run: bool = False) -> Tuple_result:
    info = inspect_extension(root, check_gdm_profile=not dry_run)
    if not info["installed"] or not info["metadata_valid"]:
        return {
            "status": "unsupported",
            "reason": "extension_missing_or_invalid",
            "issues": info["issues"],
        }, 1
    if info["shell_compatible"] is False:
        return {
            "status": "unsupported",
            "reason": "gnome_shell_version_incompatible",
            "issues": info["issues"],
        }, 1
    if info["shell_compatible"] is None:
        return {
            "status": "unsupported",
            "reason": "gnome_shell_version_unverified",
            "issues": info["issues"],
            "warnings": info["warnings"],
        }, 1
    if info["gdm_disable_user_extensions"] == "true":
        return {
            "status": "conflict",
            "reason": "gdm_user_extensions_disabled",
            "issues": info["issues"],
        }, 1

    dconf_file = root_path(root, DCONF_REL_FILE)
    if dconf_file.is_symlink():
        return {
            "status": "conflict",
            "reason": "symlink_target_refused",
            "dconf_file": str(dconf_file),
        }, 1
    desired = render_dconf_content()
    dconf_action = "unchanged"

    if dconf_file.is_file():
        existing = dconf_file.read_text(encoding="utf-8")
        if DCONF_BEGIN in existing and DCONF_END in existing:
            if existing == desired:
                dconf_action = "already_managed"
            else:
                if not dry_run:
                    state_manager.backup_and_record(dconf_file, "gdm", managed_sha256=state_manager.sha256_bytes(desired.encode("utf-8")))
                    state_manager.atomic_write(dconf_file, desired)
                    state_manager.record_post_hash(dconf_file)
                dconf_action = "updated"
        elif _read_dconf_enabled(existing):
            dconf_action = "already_configured_external"
        else:
            return {
                "status": "conflict",
                "reason": "existing_unmanaged_dconf_file",
                "dconf_file": str(dconf_file),
            }, 1
    else:
        if not dry_run:
            dconf_file.parent.mkdir(parents=True, exist_ok=True)
            state_manager.record_created(
                dconf_file,
                "gdm",
                managed_sha256=state_manager.sha256_bytes(desired.encode("utf-8")),
            )
            state_manager.atomic_write(dconf_file, desired)
        dconf_action = "created"

    hooks = {
        "dconf": _run_hook("FACELOCK_MOCK_DCONF", ["dconf", "update"], dry_run=dry_run),
        "gsettings": _run_hook(
            "FACELOCK_MOCK_GSETTINGS",
            ["gsettings", "set", GSETTINGS_SCHEMA, GSETTINGS_KEY, "true"],
            dry_run=dry_run,
        ),
        "gnome_extensions": _run_hook(
            "FACELOCK_MOCK_GNOME_EXTENSIONS",
            ["gnome-extensions", "enable", EXTENSION_UUID],
            dry_run=dry_run,
        ),
    }

    dconf_hook = hooks["dconf"]
    if dconf_hook.get("status") == "failed":
        return {
            "status": "failed",
            "reason": "dconf_update_failed",
            "dconf_file": str(dconf_file),
            "dconf_action": dconf_action,
            "hooks": hooks,
        }, 1

    activation_status = "pending_restart"
    warnings: List[str] = []
    rc = 0
    status = "dry_run" if dry_run else "configured"

    ext_hook = hooks["gnome_extensions"]
    if not dry_run:
        if ext_hook.get("status") == "ok":
            activation_status = "activation_command_succeeded_restart_still_required"
        elif ext_hook.get("status") == "failed":
            combined = f"{ext_hook.get('stdout', '')} {ext_hook.get('stderr', '')}".lower()
            if "does not exist" in combined or "not found" in combined:
                # Upstream: Shell only scans extension directories at session start.
                activation_status = "pending_shell_restart"
                warnings.append(
                    "gnome-extensions enable reported the extension as not yet discovered; "
                    "reboot so GNOME Shell scans it, then enable it in the live session."
                )
            else:
                activation_status = "activation_command_failed"
                status = "partial"
                rc = 1
                warnings.append("gnome-extensions enable failed; extension activation is unverified.")
        if hooks["gsettings"].get("status") == "failed":
            status = "partial"
            rc = 1
            activation_status = "gsettings_failed"
            warnings.append("gsettings set enable-face-authentication failed.")

    if dconf_action == "already_configured_external":
        warnings.append("An external 99-gaze keyfile was preserved; verify its settings manually.")

    return {
        "status": status,
        "dconf_file": str(dconf_file),
        "dconf_action": dconf_action,
        "hooks": hooks,
        "activation_status": activation_status,
        "extension_activation_verified": False,
        "reboot_or_restart_required": True,
        "gdm_disable_user_extensions": info["gdm_disable_user_extensions"],
        "warnings": warnings,
        "note": (
            "dconf update only compiles the GDM dconf database; it does NOT activate the "
            "extension. Reboot (or restart GDM, which logs out active sessions) so Shell "
            "discovers the extension, then verify with `gnome-extensions info "
            f"{EXTENSION_UUID}` and a lock-screen / GDM login test."
        ),
    }, rc


def disable_dconf_and_extension(root: Path, dry_run: bool = False) -> Tuple_result:
    dconf_file = root_path(root, DCONF_REL_FILE)
    dconf_action = "not_present"

    if dconf_file.is_symlink():
        return {"status": "conflict", "reason": "symlink_target_refused", "dconf_file": str(dconf_file)}, 1
    if dconf_file.is_file():
        existing = dconf_file.read_text(encoding="utf-8")
        if DCONF_BEGIN in existing and DCONF_END in existing:
            dconf_action = strip_dconf_block(dconf_file, dry_run=dry_run)
        else:
            dconf_action = "preserved_external"

    hooks = {
        "dconf": _run_hook("FACELOCK_MOCK_DCONF", ["dconf", "update"], dry_run=dry_run),
        "gsettings": _run_hook(
            "FACELOCK_MOCK_GSETTINGS",
            ["gsettings", "set", GSETTINGS_SCHEMA, GSETTINGS_KEY, "false"],
            dry_run=dry_run,
        ),
        "gnome_extensions": _run_hook(
            "FACELOCK_MOCK_GNOME_EXTENSIONS",
            ["gnome-extensions", "disable", EXTENSION_UUID],
            dry_run=dry_run,
        ),
    }
    if hooks["dconf"].get("status") == "failed":
        return {
            "status": "failed",
            "reason": "dconf_update_failed",
            "dconf_file": str(dconf_file),
            "dconf_action": dconf_action,
            "hooks": hooks,
        }, 1

    return {
        "status": "dry_run" if dry_run else "disabled",
        "dconf_file": str(dconf_file),
        "dconf_action": dconf_action,
        "hooks": hooks,
        "activation_status": "disabled_pending_restart",
    }, 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Gaze GNOME extension lifecycle manager")
    parser.add_argument("--root", type=Path, default=Path(os.environ.get("FACELOCK_ROOT", "/")))
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Inspect extension and GDM dconf state")

    p_en = sub.add_parser("enable", help="Configure GDM dconf and request extension enablement")
    p_en.add_argument("--dry-run", action="store_true")

    p_dis = sub.add_parser("disable", help="Disable extension and remove managed dconf config")
    p_dis.add_argument("--dry-run", action="store_true")

    p_strip = sub.add_parser("strip", help="Remove only the FaceLock managed dconf block")
    p_strip.add_argument("file", type=Path)
    p_strip.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()

    if args.cmd == "status":
        info = inspect_extension(args.root)
        print(json.dumps(info, indent=2))
        return 0 if info["installed"] and info["metadata_valid"] and info["shell_compatible"] is not False else 1

    if args.cmd == "enable":
        res, rc = enable_dconf_and_extension(args.root, dry_run=args.dry_run)
        print(json.dumps(res, indent=2))
        return rc

    if args.cmd == "disable":
        res, rc = disable_dconf_and_extension(args.root, dry_run=args.dry_run)
        print(json.dumps(res, indent=2))
        return rc

    if args.cmd == "strip":
        status = strip_dconf_block(args.file, dry_run=args.dry_run)
        print(json.dumps({"status": status, "file": str(args.file), "dry_run": args.dry_run}))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
