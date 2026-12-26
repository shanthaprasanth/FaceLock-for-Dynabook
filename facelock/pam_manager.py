#!/usr/bin/env python3
"""PAM configuration parser and idempotent FaceLock block manager."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import List, Optional

BEGIN_MARKER = "# >>> FaceLock-for-Dynabook managed block >>>"
END_MARKER = "# <<< FaceLock-for-Dynabook managed block <<<"
GAZE_PAM_LINE = "auth       [success=done default=ignore] pam_gaze.so"

PRECHECK_MODULES = {
    "pam_securetty.so",
    "pam_nologin.so",
    "pam_succeed_if.so",
    "pam_env.so",
    "pam_selinux.so",
}

PASSWORD_FALLBACK_MODULES = {
    "pam_unix.so",
    "pam_sss.so",
    "pam_systemd_home.so",
}

PASSWORD_FALLBACK_INCLUDES = {
    "system-local-login",
    "system-login",
    "system-auth",
    "password-auth",
    "common-auth",
}


@dataclass
class PamLine:
    raw: str
    line_no: int
    kind: str  # comment, empty, include_at, rule
    pam_type: Optional[str] = None
    control: Optional[str] = None
    module: Optional[str] = None
    args: Optional[List[str]] = None


def parse_pam_lines(text: str) -> List[PamLine]:
    """Parse a PAM service file into structured lines."""
    lines: List[PamLine] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            lines.append(PamLine(raw=raw, line_no=idx, kind="empty"))
            continue
        if stripped.startswith("#"):
            lines.append(PamLine(raw=raw, line_no=idx, kind="comment"))
            continue
        if stripped.startswith("@include"):
            parts = stripped.split(None, 1)
            target = parts[1].strip() if len(parts) > 1 else ""
            lines.append(
                PamLine(
                    raw=raw,
                    line_no=idx,
                    kind="include_at",
                    pam_type="auth" if "auth" in target else None,
                    control="include",
                    module=target,
                    args=[],
                )
            )
            continue

        # Parse standard PAM rule: [-]<type> <control> <module> [args...]
        # Control can be bracketed like [success=done default=ignore]
        m = re.match(
            r"^(-?[a-z]+)\s+(\[[^\]]+\]|\S+)\s+(\S+)(?:\s+(.*))?$",
            stripped,
        )
        if not m:
            lines.append(PamLine(raw=raw, line_no=idx, kind="comment"))
            continue

        pam_type = m.group(1).lstrip("-")
        control = m.group(2)
        module = Path(m.group(3)).name
        args = m.group(4).split() if m.group(4) else []
        lines.append(
            PamLine(
                raw=raw,
                line_no=idx,
                kind="rule",
                pam_type=pam_type,
                control=control,
                module=module,
                args=args,
            )
        )
    return lines


def inspect_pam(text: str) -> dict:
    """Inspect a PAM file and return detected stack capabilities."""
    parsed = parse_pam_lines(text)
    has_managed_block = BEGIN_MARKER in text and END_MARKER in text
    has_gaze = False
    has_fingerprint = False
    has_password_fallback = False
    has_keyring = False
    has_kwallet = False
    has_account = False
    has_session = False

    for item in parsed:
        if item.kind == "include_at" and item.module:
            if item.module in PASSWORD_FALLBACK_INCLUDES:
                has_password_fallback = True
            if "common-account" in item.module:
                has_account = True
            if "common-session" in item.module:
                has_session = True
            continue

        if item.kind != "rule":
            continue

        if item.pam_type == "account":
            has_account = True
        elif item.pam_type == "session":
            has_session = True

        mod = item.module or ""
        if mod in {"pam_gaze.so", "pam_gaze_grosshack.so"} and item.pam_type == "auth":
            has_gaze = True
        if mod == "pam_fprintd.so" and item.pam_type == "auth":
            has_fingerprint = True
        if mod == "pam_gnome_keyring.so":
            has_keyring = True
        if mod in {"pam_kwallet.so", "pam_kwallet5.so"}:
            has_kwallet = True
        if item.pam_type == "auth":
            if mod in PASSWORD_FALLBACK_MODULES:
                has_password_fallback = True
            if item.control in {"include", "substack"} and mod in PASSWORD_FALLBACK_INCLUDES:
                has_password_fallback = True

    return {
        "has_managed_block": has_managed_block,
        "has_gaze": has_gaze,
        "has_fingerprint": has_fingerprint,
        "has_password_fallback": has_password_fallback,
        "has_keyring": has_keyring,
        "has_kwallet": has_kwallet,
        "has_account": has_account,
        "has_session": has_session,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def _is_precheck_rule(item: PamLine) -> bool:
    if item.kind != "rule" or item.pam_type != "auth":
        return False
    mod = item.module or ""
    if mod in PRECHECK_MODULES:
        return True
    if mod == "pam_faillock.so" and item.args and "preauth" in item.args:
        return True
    return False


def find_insertion_index(lines: List[str]) -> int:
    """Find the safe 0-based line index to insert the Gaze auth block."""
    parsed = parse_pam_lines("\n".join(lines))
    last_precheck_idx: Optional[int] = None
    first_auth_idx: Optional[int] = None
    pam_header_idx: Optional[int] = None

    for i, item in enumerate(parsed):
        if item.raw.strip().startswith("#%PAM"):
            pam_header_idx = i
        if item.kind == "rule" and item.pam_type == "auth":
            if first_auth_idx is None:
                first_auth_idx = i
            if _is_precheck_rule(item):
                last_precheck_idx = i
            else:
                # Stop advancing past the first real auth module (e.g. fprintd, unix, include)
                break
        elif item.kind == "include_at" and item.module in PASSWORD_FALLBACK_INCLUDES:
            if first_auth_idx is None:
                first_auth_idx = i
            break

    if last_precheck_idx is not None:
        return last_precheck_idx + 1
    if first_auth_idx is not None:
        return first_auth_idx
    if pam_header_idx is not None:
        return pam_header_idx + 1
    return 0


def insert_gaze_block(text: str, pam_line: str = GAZE_PAM_LINE) -> tuple[str, str]:
    """Insert FaceLock Gaze block idempotently. Returns (new_text, status)."""
    info = inspect_pam(text)
    if info["has_managed_block"]:
        return text, "already_managed"
    if info["has_gaze"]:
        return text, "already_configured_external"

    lines = text.splitlines()
    idx = find_insertion_index(lines)
    block = [BEGIN_MARKER, pam_line, END_MARKER]
    new_lines = lines[:idx] + block + lines[idx:]
    trailing_nl = "\n" if text.endswith("\n") or not text else ""
    new_text = "\n".join(new_lines) + trailing_nl

    after_info = inspect_pam(new_text)
    if not after_info["has_gaze"]:
        raise RuntimeError("Post-edit validation failed: pam_gaze.so not active")
    if info["has_password_fallback"] and not after_info["has_password_fallback"]:
        raise RuntimeError("Post-edit validation failed: password fallback lost")

    return new_text, "inserted"


def remove_gaze_block(text: str) -> tuple[str, str]:
    """Remove only the FaceLock managed block. Returns (new_text, status)."""
    if BEGIN_MARKER not in text:
        return text, "not_present"

    lines = text.splitlines()
    new_lines: List[str] = []
    inside = False
    removed = False
    for line in lines:
        if line.strip() == BEGIN_MARKER:
            inside = True
            removed = True
            continue
        if inside and line.strip() == END_MARKER:
            inside = False
            continue
        if not inside:
            new_lines.append(line)

    trailing_nl = "\n" if text.endswith("\n") else ""
    return "\n".join(new_lines) + trailing_nl, ("removed" if removed else "not_present")


def main() -> int:
    parser = argparse.ArgumentParser(description="FaceLock PAM manager")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_inspect = sub.add_parser("inspect", help="Inspect a PAM file")
    p_inspect.add_argument("file", type=Path)

    p_insert = sub.add_parser("insert", help="Idempotently insert Gaze PAM block")
    p_insert.add_argument("file", type=Path)
    p_insert.add_argument("--dry-run", action="store_true")
    p_insert.add_argument("--line", default=GAZE_PAM_LINE)

    p_remove = sub.add_parser("remove", help="Remove FaceLock PAM block")
    p_remove.add_argument("file", type=Path)
    p_remove.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()
    if not args.file.is_file():
        print(json.dumps({"error": f"PAM file not found: {args.file}"}))
        return 1

    text = args.file.read_text(encoding="utf-8")

    if args.cmd == "inspect":
        print(json.dumps(inspect_pam(text), indent=2))
        return 0

    if args.cmd == "insert":
        new_text, status = insert_gaze_block(text, pam_line=args.line)
        if status == "inserted" and not args.dry_run:
            args.file.write_text(new_text, encoding="utf-8")
        print(json.dumps({"status": status, "file": str(args.file), "dry_run": args.dry_run}))
        return 0

    if args.cmd == "remove":
        new_text, status = remove_gaze_block(text)
        if status == "removed" and not args.dry_run:
            args.file.write_text(new_text, encoding="utf-8")
        print(json.dumps({"status": status, "file": str(args.file), "dry_run": args.dry_run}))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
