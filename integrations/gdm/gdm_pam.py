#!/usr/bin/env python3
"""Dedicated GDM `gdm-face` PAM service generator, validator, and lifecycle manager.

IMPORTANT:
- This module manages ONLY `/etc/pam.d/gdm-face` (the dedicated PAM service
  expected by Gaze >= 0.7.0 and `gaze-gnome-extension`).
- It NEVER modifies `/etc/pam.d/gdm-password` or `/etc/pam.d/gdm-fingerprint`.
- It rejects deprecated `pam_gaze_grosshack.so` usage and fail-open auth stacks.
- The generated stacks follow Gaze upstream `packaging/pam/gdm-face*` exactly:
  `pam_faillock.so preauth` -> `[success=1 default=ignore] pam_gaze.so` ->
  `requisite pam_deny.so` -> `pam_faillock.so authsucc` -> `required pam_permit.so`.
  Rejected faces fail closed; password fallback lives in `gdm-password`.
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
import state_manager  # noqa: E402

BEGIN_MARKER = "# >>> FaceLock-for-Dynabook GDM gdm-face managed block >>>"
END_MARKER = "# <<< FaceLock-for-Dynabook GDM gdm-face managed block <<<"
SUPPORTED_FAMILIES = ("arch", "fedora", "debian", "suse")

# Ordered active auth rules shared by every upstream gdm-face variant.
COMMON_AUTH_RULES = [
    "auth        required     pam_env.so",
    "auth        requisite    pam_faillock.so preauth",
    "auth        [success=1 default=ignore] pam_gaze.so",
    "auth        requisite    pam_deny.so",
    "auth        required     pam_faillock.so authsucc",
    "auth        required     pam_permit.so",
]
COMMON_KEYRING_AUTH = [
    "-auth       optional     pam_gnome_keyring.so use_authtok",
    "-auth       optional     pam_oo7.so",
]
COMMON_KEYRING_SESSION = [
    "-session    optional     pam_gnome_keyring.so auto_start",
    "-session    optional     pam_oo7.so auto_start",
]


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def generate_gdm_face_pam(distro_family: str, has_keyring: bool = True) -> str:
    """Generate a distro-appropriate `/etc/pam.d/gdm-face` PAM service definition."""
    if distro_family not in SUPPORTED_FAMILIES:
        raise ValueError(
            f"Unsupported distro family for gdm-face generation: {distro_family!r}. "
            f"Supported: {', '.join(SUPPORTED_FAMILIES)}."
        )

    auth_rules = list(COMMON_AUTH_RULES)
    keyring_auth = list(COMMON_KEYRING_AUTH) if has_keyring else [COMMON_KEYRING_AUTH[1]]
    keyring_session = list(COMMON_KEYRING_SESSION) if has_keyring else [COMMON_KEYRING_SESSION[1]]

    lines: List[str] = [
        "#%PAM-1.0",
        BEGIN_MARKER,
        "# Dedicated GDM face authentication PAM service for Gaze >= 0.7.0.",
        "# Managed by FaceLock-for-Dynabook. Do NOT add face auth to gdm-password.",
        "# Password (gdm-password) and fingerprint (gdm-fingerprint) services remain untouched.",
        "# Face-only: pam_faillock preauth guards locked accounts; a rejected face fails closed.",
        "",
        *auth_rules,
    ]

    if distro_family == "arch":
        lines.extend(
            [
                *keyring_auth,
                "",
                "account     required     pam_nologin.so",
                "account     include      system-auth",
                "",
                "password    required     pam_deny.so",
                "",
                "# system-local-login registers the logind session GDM needs to finish login.",
                "session     include      system-local-login",
                *keyring_session,
            ]
        )
    elif distro_family == "fedora":
        lines.extend(
            [
                *keyring_auth,
                "auth        include      postlogin",
                "",
                "account     required     pam_nologin.so",
                "account     include      system-auth",
                "",
                "password    required     pam_deny.so",
                "",
                "session     required     pam_loginuid.so",
                "session     include      system-auth",
                "session     include      postlogin",
                *keyring_session,
            ]
        )
    elif distro_family == "debian":
        lines.extend(
            [
                *keyring_auth,
                "",
                "account     required     pam_nologin.so",
                "account     include      common-account",
                "",
                "password    required     pam_deny.so",
                "",
                "# common-session registers the logind session GDM needs to finish login.",
                "session     required     pam_loginuid.so",
                "session     include      common-session",
                *keyring_session,
            ]
        )
    elif distro_family == "suse":
        lines.extend(
            [
                *keyring_auth,
                "auth        include      postlogin-auth",
                "",
                "account     required     pam_nologin.so",
                "account     substack     common-account",
                "account     include      postlogin-account",
                "",
                "password    required     pam_deny.so",
                "",
                "session     required     pam_loginuid.so",
                "session     optional     pam_keyinit.so force revoke",
                "session     substack     common-session",
                "session     include      postlogin-session",
                *keyring_session,
            ]
        )

    lines.extend(["", END_MARKER, ""])
    return "\n".join(lines)


def _has_active_grosshack(text: str) -> bool:
    for item in pam_manager.parse_pam_lines(text):
        if item.kind == "rule" and item.module == "pam_gaze_grosshack.so":
            return True
    return False


def _is_optional_line(item: pam_manager.PamLine) -> bool:
    return item.kind == "rule" and item.raw.lstrip().startswith("-")


def _gaze_control_is_safe(control: str) -> bool:
    """Only `[success=1 default=ignore]` is safe for the face-only gdm-face gate."""
    if not control.startswith("[") or not control.endswith("]"):
        return False
    tokens = [t.strip() for t in control[1:-1].split()]
    return "success=1" in tokens and "default=ignore" in tokens


def validate_gdm_face_content(text: str) -> Dict[str, object]:
    """Validate a `gdm-face` PAM service for Gaze 0.7.0 safety (fail closed).

    Checks the ordered auth chain, rejects fail-open controls, deprecated modules,
    lockout-counting faces, and missing account/password/session stacks.
    """
    issues: List[str] = []
    warnings: List[str] = []

    has_grosshack = _has_active_grosshack(text)
    if has_grosshack:
        issues.append(
            "Deprecated module pam_gaze_grosshack.so detected; Gaze 0.7.0+ requires pam_gaze.so."
        )

    parsed = pam_manager.parse_pam_lines(text)
    active_auth = [
        item for item in parsed
        if item.kind == "rule" and item.pam_type == "auth" and not _is_optional_line(item)
    ]
    optional_auth = [
        item for item in parsed
        if item.kind == "rule" and item.pam_type == "auth" and _is_optional_line(item)
    ]
    account_rules = [item for item in parsed if item.kind == "rule" and item.pam_type == "account"]
    session_rules = [item for item in parsed if item.kind == "rule" and item.pam_type == "session"]
    password_rules = [item for item in parsed if item.kind == "rule" and item.pam_type == "password"]

    gaze_rules = [i for i in active_auth if i.module == "pam_gaze.so"]
    has_gaze = bool(gaze_rules)
    if len(gaze_rules) != 1:
        issues.append(
            f"gdm-face must contain exactly one active pam_gaze.so auth rule (found {len(gaze_rules)})."
        )

    faillock_preauth = any(
        i.module == "pam_faillock.so" and "preauth" in (i.args or []) and i.control == "requisite"
        for i in active_auth
    )
    faillock_authsucc = any(
        i.module == "pam_faillock.so" and "authsucc" in (i.args or []) and i.control == "required"
        for i in active_auth
    )
    has_faillock_authfail = any(
        i.module == "pam_faillock.so" and "authfail" in (i.args or []) for i in active_auth
    )
    pam_deny = [i for i in active_auth if i.module == "pam_deny.so" and i.control == "requisite"]
    pam_permit = [i for i in active_auth if i.module == "pam_permit.so"]
    has_fail_open_permit = any(
        i.module == "pam_permit.so" and i.control in {"optional", "sufficient"}
        for i in active_auth + optional_auth + account_rules + password_rules + session_rules
    )

    # Expected active auth chain: pam_env -> faillock preauth -> pam_gaze ->
    # requisite pam_deny -> faillock authsucc -> required pam_permit [-> postlogin include].
    expected_modules = [
        "pam_env.so",
        "pam_faillock.so",
        "pam_gaze.so",
        "pam_deny.so",
        "pam_faillock.so",
        "pam_permit.so",
    ]
    auth_chain_ok = (
        not has_grosshack
        and has_gaze
        and faillock_preauth
        and faillock_authsucc
        and not has_faillock_authfail
        and not has_fail_open_permit
        and [i.module for i in active_auth[:6]] == expected_modules
        and len(active_auth) >= 6
        and active_auth[0].control == "required"
        and _gaze_control_is_safe(active_auth[2].control)
        and "simultaneous" not in (active_auth[2].args or [])
    )
    trailing_auth = active_auth[6:]
    if trailing_auth and not (
        len(trailing_auth) == 1
        and trailing_auth[0].kind == "rule"
        and trailing_auth[0].control == "include"
        and trailing_auth[0].module in {"postlogin", "postlogin-auth"}
    ):
        auth_chain_ok = False

    if not faillock_preauth:
        issues.append("Missing 'auth requisite pam_faillock.so preauth' before pam_gaze.so.")
    if not faillock_authsucc:
        issues.append("Missing 'auth required pam_faillock.so authsucc' after pam_deny.so.")
    if has_faillock_authfail:
        issues.append(
            "pam_faillock.so authfail in gdm-face counts rejected faces toward lockout; "
            "remove it per Gaze 0.7.0 upstream packaging."
        )
    if len(active_auth) >= 3 and active_auth[2].module == "pam_gaze.so":
        if not _gaze_control_is_safe(active_auth[2].control):
            issues.append(
                "Unsafe pam_gaze.so control; gdm-face requires '[success=1 default=ignore]'."
            )
        if "simultaneous" in (active_auth[2].args or []):
            issues.append(
                "pam_gaze.so simultaneous does not supply PAM_AUTHTOK; "
                "gdm-face must use default sequential mode."
            )
    if has_fail_open_permit:
        issues.append("Fail-open pam_permit.so (optional/sufficient) detected in gdm-face.")
    if [i.module for i in active_auth[:6]] != expected_modules or trailing_auth:
        if auth_chain_ok is False and not any(
            k in " ".join(issues) for k in ("Unsafe pam_gaze.so", "Missing 'auth requisite", "Missing 'auth required", "authfail", "simultaneous", "Fail-open")
        ):
            issues.append(
                "Unsafe/unexpected active auth chain in gdm-face. Expected: "
                "pam_env.so, pam_faillock.so preauth, [success=1 default=ignore] pam_gaze.so, "
                "requisite pam_deny.so, pam_faillock.so authsucc, required pam_permit.so."
            )

    has_account = bool(account_rules)
    has_session = bool(session_rules)
    has_password_deny = any(
        i.control == "required" and i.module == "pam_deny.so" for i in password_rules
    )

    if not any(i.module == "pam_nologin.so" and i.control == "required" for i in account_rules):
        issues.append("Missing 'account required pam_nologin.so' in gdm-face.")
    has_account_stack = any(
        (i.control in {"include", "substack"} and i.module in {"system-auth", "common-account", "postlogin-account"})
        for i in account_rules
    )
    if not has_account_stack:
        issues.append("Missing distribution account stack include/substack in gdm-face.")
    if any(i.module == "pam_permit.so" for i in account_rules):
        issues.append("Fail-open pam_permit.so detected in account stack.")

    if not has_password_deny or len(password_rules) != 1:
        issues.append("gdm-face must use 'password required pam_deny.so' only.")
    if any(i.module == "pam_permit.so" for i in password_rules):
        issues.append("Fail-open pam_permit.so detected in password stack.")

    has_session_stack = any(
        (i.control in {"include", "substack"} and
         i.module in {"system-local-login", "system-auth", "common-session", "postlogin", "postlogin-session"})
        for i in session_rules
    )
    if not has_session_stack:
        issues.append("Missing distribution session stack include (logind registration) in gdm-face.")

    has_keyring = any(
        i.module == "pam_gnome_keyring.so" or i.module == "pam_oo7.so"
        for i in optional_auth + session_rules
    )
    if not has_keyring:
        warnings.append(
            "No optional keyring/oo7 hooks in gdm-face; use `sudo gaze keyring` for TPM keyring unlock."
        )
    if faillock_preauth and not any(
        i.module == "pam_gnome_keyring.so" and "use_authtok" in (i.args or [])
        for i in optional_auth
    ):
        warnings.append("pam_gnome_keyring.so use_authtok hook is absent.")

    is_managed = BEGIN_MARKER in text and END_MARKER in text

    return {
        "valid": len(issues) == 0,
        "managed_by_facelock": is_managed,
        "auth_chain_safe": auth_chain_ok,
        "faillock_preauth": faillock_preauth,
        "faillock_authsucc": faillock_authsucc,
        "pam_deny_after_gaze": bool(pam_deny),
        "password_denied": has_password_deny,
        "has_gaze": has_gaze,
        "has_account": has_account,
        "has_session": has_session,
        "has_keyring": has_keyring,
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
        "warnings": [],
    }
    issues: List[str] = []
    warnings: List[str] = []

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
        if pw_info["has_gaze"]:
            warnings.append(
                "gdm-password already reaches pam_gaze.so via a distribution shared stack "
                "(authselect / pam-auth-update); FaceLock did not modify gdm-password."
            )

    if gdm_fingerprint.is_file():
        fp_text = gdm_fingerprint.read_text(encoding="utf-8")
        fp_info = pam_manager.inspect_pam(fp_text)
        result["gdm_fingerprint_has_fprintd"] = fp_info["has_fingerprint"]

    result["issues"] = issues
    result["warnings"] = warnings
    result["ok"] = len(issues) == 0
    return result


def is_managed_file(path: Path) -> bool:
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8")
    return BEGIN_MARKER in text and END_MARKER in text


def strip_managed_block(path: Path, dry_run: bool = False) -> str:
    """Remove only the FaceLock managed block from a file (for safe uninstall)."""
    if not path.is_file() or path.is_symlink():
        return "not_present"
    text = path.read_text(encoding="utf-8")
    if BEGIN_MARKER not in text or END_MARKER not in text:
        return "not_managed"
    lines = text.splitlines()
    kept: List[str] = []
    inside = False
    for line in lines:
        if line.strip() == BEGIN_MARKER:
            inside = True
            continue
        if inside and line.strip() == END_MARKER:
            inside = False
            continue
        if not inside:
            kept.append(line)
    remaining = "\n".join(kept) + ("\n" if text.endswith("\n") else "")
    if not dry_run:
        state_manager.atomic_write(path, remaining)
    return "removed"


def install_managed(
    target: Path,
    distro_family: str,
    has_keyring: bool = True,
    dry_run: bool = False,
    force: bool = False,
) -> Tuple[Dict[str, object], int]:
    """Install/validate gdm-face with atomic writes and pre-write manifest recording."""
    if target.is_symlink():
        return {
            "status": "conflict_symlink",
            "file": str(target),
            "issues": [f"Refusing to follow symlink at {target}"],
        }, 1

    desired = generate_gdm_face_pam(distro_family, has_keyring=has_keyring)
    validation = validate_gdm_face_content(desired)
    if not validation["valid"]:
        return {"status": "error", "issues": validation["issues"]}, 1

    if target.is_file():
        existing = target.read_text(encoding="utf-8")
        existing_val = validate_gdm_face_content(existing)
        if existing_val["managed_by_facelock"]:
            if existing == desired:
                return {
                    "status": "already_managed",
                    "file": str(target),
                    "dry_run": dry_run,
                }, 0
            if not dry_run:
                state_manager.backup_and_record(target, "gdm", managed_sha256=_sha256(desired))
                state_manager.atomic_write(target, desired)
                state_manager.record_post_hash(target)
            return {
                "status": "updated",
                "file": str(target),
                "dry_run": dry_run,
            }, 0
        if existing_val["valid"]:
            return {
                "status": "already_configured_external",
                "file": str(target),
                "dry_run": dry_run,
                "warnings": existing_val["warnings"],
            }, 0
        if force:
            if not dry_run:
                state_manager.backup_and_record(target, "gdm", managed_sha256=_sha256(desired))
                state_manager.atomic_write(target, desired)
                state_manager.record_post_hash(target)
            return {
                "status": "updated_from_invalid",
                "file": str(target),
                "dry_run": dry_run,
                "backup_required": True,
            }, 0
        return {
            "status": "conflict_invalid_existing",
            "file": str(target),
            "issues": existing_val["issues"],
        }, 1

    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        # Record before writing so an interrupted install is always recoverable.
        state_manager.record_created(target, "gdm", managed_sha256=_sha256(desired))
        state_manager.atomic_write(target, desired)
    return {"status": "created", "file": str(target), "dry_run": dry_run}, 0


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
    p_inst.add_argument("--force", action="store_true", help="Back up and replace an invalid unmanaged gdm-face")

    p_rm = sub.add_parser("remove", help="Remove only a FaceLock-managed gdm-face file")
    p_rm.add_argument("--pam-dir", type=Path, required=True)
    p_rm.add_argument("--dry-run", action="store_true")

    p_strip = sub.add_parser("strip", help="Remove only the FaceLock managed block from a file")
    p_strip.add_argument("file", type=Path)
    p_strip.add_argument("--dry-run", action="store_true")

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
        res, rc = install_managed(
            args.pam_dir / "gdm-face",
            args.distro_family,
            has_keyring=not args.no_keyring,
            dry_run=args.dry_run,
            force=args.force,
        )
        print(json.dumps(res, indent=2))
        return rc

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

    if args.cmd == "strip":
        status = strip_managed_block(args.file, dry_run=args.dry_run)
        print(json.dumps({"status": status, "file": str(args.file), "dry_run": args.dry_run}))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
