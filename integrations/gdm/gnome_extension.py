#!/usr/bin/env python3
"""Gaze GNOME Shell extension (`gaze@gundulabs.com`) and GDM dconf lifecycle manager.

Documented Gaze 0.7.0 requirements:
- Extension UUID: `gaze@gundulabs.com` (package: `gaze-gnome-extension`)
- Extension path: `/usr/share/gnome-shell/extensions/gaze@gundulabs.com/`
- Supported GNOME Shell major versions: 45 through 51 (inclusive)
- GDM dconf keyfile: `/etc/dconf/db/gdm.d/99-gaze`
  [org/gnome/shell/extensions/gaze]
  enable-face-authentication=true
- Activation commands (live sessions only):
  `gnome-extensions enable gaze@gundulabs.com`
  `gsettings set org.gnome.shell.extensions.gaze enable-face-authentication true`
  `dconf update`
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

EXTENSION_UUID = "gaze@gundulabs.com"
EXTENSION_REL_DIR = Path("usr/share/gnome-shell/extensions") / EXTENSION_UUID
DCONF_REL_FILE = Path("etc/dconf/db/gdm.d/99-gaze")
SUPPORTED_SHELL_MIN = 45
SUPPORTED_SHELL_MAX = 51
GSETTINGS_SCHEMA = "org.gnome.shell.extensions.gaze"
GSETTINGS_KEY = "enable-face-authentication"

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


def inspect_extension(root: Path) -> Dict[str, object]:
    ext_dir = root_path(root, EXTENSION_REL_DIR)
    meta_file = ext_dir / "metadata.json"
    dconf_file = root_path(root, DCONF_REL_FILE)

    shell_ver_raw = detect_gnome_shell_version()
    shell_major = parse_shell_major(shell_ver_raw) if shell_ver_raw else None

    result: Dict[str, object] = {
        "uuid": EXTENSION_UUID,
        "extension_dir": str(ext_dir),
        "installed": ext_dir.is_dir(),
        "metadata_present": meta_file.is_file(),
        "metadata_valid": False,
        "extension_version": None,
        "declared_shell_versions": [],
        "gnome_shell_version": shell_ver_raw,
        "gnome_shell_major": shell_major,
        "shell_compatible": None,
        "dconf_file": str(dconf_file),
        "dconf_present": dconf_file.is_file(),
        "dconf_enabled": False,
        "dconf_managed": False,
        "issues": [],
    }
    issues: List[str] = []

    if not ext_dir.is_dir():
        issues.append(
            f"Gaze GNOME extension not installed at {ext_dir}. "
            "Install the `gaze-gnome-extension` package."
        )
    elif not meta_file.is_file():
        issues.append(f"Extension metadata.json missing at {meta_file}.")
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
            if shell_major is not None:
                in_gaze_range = SUPPORTED_SHELL_MIN <= shell_major <= SUPPORTED_SHELL_MAX
                in_meta = str(shell_major) in declared or any(
                    v.startswith(f"{shell_major}.") for v in declared
                )
                compat = in_gaze_range and (in_meta if declared else True)
                result["shell_compatible"] = compat
                if not in_gaze_range:
                    issues.append(
                        f"GNOME Shell {shell_major} is outside Gaze 0.7.0 supported range "
                        f"({SUPPORTED_SHELL_MIN}-{SUPPORTED_SHELL_MAX})."
                    )
                elif declared and not in_meta:
                    issues.append(
                        f"GNOME Shell {shell_major} is not declared in extension metadata shell-version {declared}."
                    )
        except Exception as exc:
            issues.append(f"Failed to parse {meta_file}: {exc}")

    if dconf_file.is_file():
        text = dconf_file.read_text(encoding="utf-8")
        result["dconf_managed"] = DCONF_BEGIN in text and DCONF_END in text
        result["dconf_enabled"] = (
            "[org/gnome/shell/extensions/gaze]" in text
            and "enable-face-authentication=true" in text.replace(" ", "")
        )

    result["issues"] = issues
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


def _run_hook(env_var: str, default_cmd: List[str], dry_run: bool) -> Dict[str, object]:
    override = os.environ.get(env_var)
    exe = override if override else shutil.which(default_cmd[0])
    if not exe:
        return {"cmd": default_cmd, "status": "skipped_command_missing"}
    cmd = [exe, *default_cmd[1:]]
    if dry_run:
        return {"cmd": cmd, "status": "dry_run"}
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return {
        "cmd": cmd,
        "status": "ok" if proc.returncode == 0 else "failed",
        "returncode": proc.returncode,
        "stderr": proc.stderr.strip(),
    }


def enable_dconf_and_extension(root: Path, dry_run: bool = False) -> Tuple_result:
    info = inspect_extension(root)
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
                    dconf_file.write_text(desired, encoding="utf-8")
                    dconf_file.chmod(0o644)
                dconf_action = "updated"
        elif "[org/gnome/shell/extensions/gaze]" in existing and "enable-face-authentication=true" in existing.replace(" ", ""):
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
            dconf_file.write_text(desired, encoding="utf-8")
            dconf_file.chmod(0o644)
        dconf_action = "created"

    hooks = {
        "gnome_extensions": _run_hook(
            "FACELOCK_MOCK_GNOME_EXTENSIONS",
            ["gnome-extensions", "enable", EXTENSION_UUID],
            dry_run=dry_run,
        ),
        "gsettings": _run_hook(
            "FACELOCK_MOCK_GSETTINGS",
            ["gsettings", "set", GSETTINGS_SCHEMA, GSETTINGS_KEY, "true"],
            dry_run=dry_run,
        ),
        "dconf": _run_hook(
            "FACELOCK_MOCK_DCONF",
            ["dconf", "update"],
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

    return {
        "status": "dry_run" if dry_run else "enabled",
        "dconf_file": str(dconf_file),
        "dconf_action": dconf_action,
        "hooks": hooks,
        "note": "A reboot or GNOME Shell restart may be required if the extension was newly installed.",
    }, 0


def disable_dconf_and_extension(root: Path, dry_run: bool = False) -> Tuple_result:
    dconf_file = root_path(root, DCONF_REL_FILE)
    dconf_action = "not_present"

    if dconf_file.is_file():
        existing = dconf_file.read_text(encoding="utf-8")
        if DCONF_BEGIN in existing and DCONF_END in existing:
            if not dry_run:
                dconf_file.unlink()
            dconf_action = "removed"
        else:
            dconf_action = "preserved_external"

    hooks = {
        "gnome_extensions": _run_hook(
            "FACELOCK_MOCK_GNOME_EXTENSIONS",
            ["gnome-extensions", "disable", EXTENSION_UUID],
            dry_run=dry_run,
        ),
        "gsettings": _run_hook(
            "FACELOCK_MOCK_GSETTINGS",
            ["gsettings", "set", GSETTINGS_SCHEMA, GSETTINGS_KEY, "false"],
            dry_run=dry_run,
        ),
        "dconf": _run_hook(
            "FACELOCK_MOCK_DCONF",
            ["dconf", "update"],
            dry_run=dry_run,
        ),
    }

    return {
        "status": "dry_run" if dry_run else "disabled",
        "dconf_file": str(dconf_file),
        "dconf_action": dconf_action,
        "hooks": hooks,
    }, 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Gaze GNOME extension lifecycle manager")
    parser.add_argument("--root", type=Path, default=Path(os.environ.get("FACELOCK_ROOT", "/")))
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Inspect extension and GDM dconf state")

    p_en = sub.add_parser("enable", help="Enable extension and write GDM dconf config")
    p_en.add_argument("--dry-run", action="store_true")

    p_dis = sub.add_parser("disable", help="Disable extension and remove managed dconf config")
    p_dis.add_argument("--dry-run", action="store_true")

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

    return 1


if __name__ == "__main__":
    sys.exit(main())
