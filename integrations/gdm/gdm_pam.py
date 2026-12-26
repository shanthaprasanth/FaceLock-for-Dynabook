#!/usr/bin/env python3
"""Dedicated GDM `gdm-face` PAM service generator, validator, and lifecycle manager.

IMPORTANT:
- This module manages ONLY `/etc/pam.d/gdm-face` (the dedicated PAM service
  expected by Gaze 0.7.0 and `gaze-gnome-extension`).
- It NEVER modifies `/etc/pam.d/gdm-password` or `/etc/pam.d/gdm-fingerprint`.
- It rejects deprecated `pam_gaze_grosshack.so` usage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent.parent
sys.path.insert(0, str(PROJECT_DIR / "facelock"))

import pam_manager  # noqa: E402

BEGIN_MARKER = "# >>> FaceLock-for-Dynabook GDM gdm-face managed block >>>"
END_MARKER = "# <<< FaceLock-for-Dynabook GDM gdm-face managed block <<<"
SUPPORTED_FAMILIES = ("arch", "fedora", "debian")
DEFAULT_GAZE_AUTH_LINE = "auth       [success=done default=ignore] pam_gaze.so"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def generate_gdm_face_pam(distro_family: str, has_keyring: bool = True) -> str:
    """Generate a distro-appropriate `/etc/pam.d/gdm-face` PAM service definition."""
    if distro_family not in SUPPORTED_FAMILIES:
        raise ValueError(
            f"Unsupported distro family for gdm-face generation: {distro_family!r}. "
            f"Supported: {', '.join(SUPPORTED_FAMILIES)}."
        )

    lines: List[str] = [
        "#%PAM-1.0",
        BEGIN_MARKER,
        "# Dedicated GDM face authentication PAM service for Gaze >= 0.7.0.",
        "# Managed by FaceLock-for-Dynabook. Do NOT add face auth to gdm-password.",
        "# Password (gdm-password) and fingerprint (gdm-fingerprint) services remain untouched.",
        "",
    ]

    if distro_family == "arch":
        lines.extend(
            [
                "auth       requisite    pam_nologin.so",
                DEFAULT_GAZE_AUTH_LINE,
                "auth       optional     pam_permit.so",
                "",
                "account    include      system-local-login",
                "",
                "password   include      system-local-login",
                "",
                "session    include      system-local-login",
            ]
        )
        if has_keyring:
            lines.append("session    optional     pam_gnome_keyring.so auto_start")
    elif distro_family == "fedora":
        # Fedora delegates shared account/password/session policy to authselect stacks.
        # Keep pam_gaze.so first in auth so gdm-face does not block on a password prompt;
        # password fallback is handled by the separate `gdm-password` GDM service.
        lines.extend(
            [
                "auth       requisite    pam_nologin.so",
                DEFAULT_GAZE_AUTH_LINE,
                "auth       optional     pam_permit.so",
                "",
                "account    include      password-auth",
                "",
                "password   include      password-auth",
                "",
                "session    include      password-auth",
            ]
        )
        if has_keyring:
            lines.append("session    optional     pam_gnome_keyring.so auto_start")
    elif distro_family == "debian":
        # Debian/Ubuntu use common-* stacks managed by pam-auth-update.
        lines.extend(
            [
                "auth       requisite    pam_nologin.so",
                DEFAULT_GAZE_AUTH_LINE,
                "auth       optional     pam_permit.so",
                "",
                "@include common-account",
                "",
                "@include common-password",
                "",
                "@include common-session",
            ]
        )
        if has_keyring:
            lines.append("session    optional     pam_gnome_keyring.so auto_start")

    lines.extend(["", END_MARKER, ""])
    return "\n".join(lines)


def _has_active_grosshack(text: str) -> bool:
    for item in pam_manager.parse_pam_lines(text):
        if item.kind == "rule" and item.module == "pam_gaze_grosshack.so":
            return True
    return False


def validate_gdm_face_content(text: str) -> Dict[str, object]:
    """Validate a `gdm-face` PAM service file for safety and Gaze 0.7.0 compliance."""
    issues: List[str] = []
    warnings: List[str] = []

    has_grosshack = _has_active_grosshack(text)
    if has_grosshack:
        issues.append(
            "Deprecated module pam_gaze_grosshack.so detected; Gaze 0.7.0+ requires pam_gaze.so."
        )

    info = pam_manager.inspect_pam(text)
    if not info["has_gaze"]:
        issues.append("No active pam_gaze.so auth rule found in gdm-face.")
    if not info["has_account"]:
        issues.append("Missing account stack in gdm-face.")
    if not info["has_session"]:
        issues.append("Missing session stack in gdm-face.")

    is_managed = BEGIN_MARKER in text and END_MARKER in text
    if not info["has_keyring"]:
        warnings.append(
            "pam_gnome_keyring.so not present; use `sudo gaze keyring` for TPM keyring unlock."
        )

    return {
        "valid": len(issues) == 0,
        "managed_by_facelock": is_managed,
        "has_gaze": info["has_gaze"],
        "has_account": info["has_account"],
        "has_session": info["has_session"],
        "has_keyring": info["has_keyring"],
        "has_deprecated_grosshack": has_grosshack,
        "issues": issues,
        "warnings": warnings,
        "sha256": _sha256(text),
    }


def check_fallbacks(pam_dir: Path) -> Dict[str, object]:
    """Verify gdm-password (required) and gdm-fingerprint (optional) remain intact."""
    gdm_password = pam_dir / "gdm-password"
    gdm_fingerprint = pam_dir / "gdm-fingerprint"

    result: Dict[str, object] = {
        "gdm_password_exists": gdm_password.is_file(),
        "gdm_password_has_fallback": False,
        "gdm_password_has_gaze": False,
        "gdm_password_has_keyring": False,
        "gdm_fingerprint_exists": gdm_fingerprint.is_file(),
        "gdm_fingerprint_has_fprintd": False,
        "ok": False,
        "issues": [],
    }
    issues: List[str] = []

    if not gdm_password.is_file():
        issues.append(f"Required password fallback service missing: {gdm_password}")
    else:
        pw_text = gdm_password.read_text(encoding="utf-8")
        pw_info = pam_manager.inspect_pam(pw_text)
        result["gdm_password_has_fallback"] = pw_info["has_password_fallback"]
        result["gdm_password_has_gaze"] = pw_info["has_gaze"]
        result["gdm_password_has_keyring"] = pw_info["has_keyring"]
        if not pw_info["has_password_fallback"]:
            issues.append(
                f"No password fallback module/include detected in {gdm_password}"
            )

    if gdm_fingerprint.is_file():
        fp_text = gdm_fingerprint.read_text(encoding="utf-8")
        fp_info = pam_manager.inspect_pam(fp_text)
        result["gdm_fingerprint_has_fprintd"] = fp_info["has_fingerprint"]

    result["issues"] = issues
    result["ok"] = len(issues) == 0
    return result


def is_managed_file(path: Path) -> bool:
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8")
    return BEGIN_MARKER in text and END_MARKER in text


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Dedicated GDM gdm-face PAM service manager"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_gen = sub.add_parser("generate", help="Print generated gdm-face PAM content")
    p_gen.add_argument("--distro-family", required=True, choices=SUPPORTED_FAMILIES)
    p_gen.add_argument("--no-keyring", action="store_true")

    p_val = sub.add_parser("validate", help="Validate a gdm-face PAM file")
    p_val.add_argument("file", type=Path)

    p_fb = sub.add_parser("check-fallbacks", help="Verify gdm-password / gdm-fingerprint")
    p_fb.add_argument("pam_dir", type=Path)

    p_inst = sub.add_parser("install", help="Write gdm-face if missing or already managed")
    p_inst.add_argument("--distro-family", required=True, choices=SUPPORTED_FAMILIES)
    p_inst.add_argument("--pam-dir", type=Path, required=True)
    p_inst.add_argument("--dry-run", action="store_true")
    p_inst.add_argument("--no-keyring", action="store_true")

    p_rm = sub.add_parser("remove", help="Remove only a FaceLock-managed gdm-face file")
    p_rm.add_argument("--pam-dir", type=Path, required=True)
    p_rm.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()

    if args.cmd == "generate":
        sys.stdout.write(generate_gdm_face_pam(args.distro_family, has_keyring=not args.no_keyring))
        return 0

    if args.cmd == "validate":
        if not args.file.is_file():
            print(json.dumps({"valid": False, "issues": [f"File not found: {args.file}"]}))
            return 1
        res = validate_gdm_face_content(args.file.read_text(encoding="utf-8"))
        print(json.dumps(res, indent=2))
        return 0 if res["valid"] else 1

    if args.cmd == "check-fallbacks":
        res = check_fallbacks(args.pam_dir)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    if args.cmd == "install":
        target = args.pam_dir / "gdm-face"
        if target.is_symlink():
            print(json.dumps({
                "status": "conflict_symlink",
                "file": str(target),
                "issues": [f"Refusing to follow symlink at {target}"],
            }))
            return 1
        desired = generate_gdm_face_pam(args.distro_family, has_keyring=not args.no_keyring)
        validation = validate_gdm_face_content(desired)
        if not validation["valid"]:
            print(json.dumps({"status": "error", "issues": validation["issues"]}))
            return 1

        if target.is_file():
            existing = target.read_text(encoding="utf-8")
            existing_val = validate_gdm_face_content(existing)
            if existing_val["managed_by_facelock"]:
                if existing == desired:
                    print(json.dumps({"status": "already_managed", "file": str(target), "dry_run": args.dry_run}))
                    return 0
                if not args.dry_run:
                    target.write_text(desired, encoding="utf-8")
                    target.chmod(0o644)
                print(json.dumps({"status": "updated", "file": str(target), "dry_run": args.dry_run}))
                return 0
            if existing_val["valid"]:
                print(json.dumps({
                    "status": "already_configured_external",
                    "file": str(target),
                    "dry_run": args.dry_run,
                    "warnings": existing_val["warnings"],
                }))
                return 0
            print(json.dumps({
                "status": "conflict_invalid_existing",
                "file": str(target),
                "issues": existing_val["issues"],
            }))
            return 1

        if not args.dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(desired, encoding="utf-8")
            target.chmod(0o644)
        print(json.dumps({"status": "created", "file": str(target), "dry_run": args.dry_run}))
        return 0

    if args.cmd == "remove":
        target = args.pam_dir / "gdm-face"
        if not target.exists():
            print(json.dumps({"status": "not_present", "file": str(target)}))
            return 0
        if not is_managed_file(target):
            print(json.dumps({"status": "preserved_external", "file": str(target)}))
            return 0
        if not args.dry_run:
            target.unlink()
        print(json.dumps({"status": "removed", "file": str(target), "dry_run": args.dry_run}))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
