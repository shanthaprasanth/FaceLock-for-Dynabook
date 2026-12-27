#!/usr/bin/env python3
"""Automated mocked test suite for FaceLock-for-Dynabook.

All tests run against isolated temporary directories via FACELOCK_ROOT.
Real system PAM files are never modified.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Optional

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR / "facelock"))

import pam_manager  # noqa: E402


def make_mock_root(
    tmp: Path,
    os_id: str = "cachyos",
    os_like: str = "arch",
    vendor: str = "Dynabook Inc.",
    product: str = "PORTEGE X40-J",
    sku: str = "PPH13G",
    usb_id: str = "04f2:b6f0",
    dm: str = "greetd",
    pam_sec_dir: str = "usr/lib/security",
    with_gaze: bool = True,
) -> dict[str, str]:
    root = tmp / "root"
    (root / "etc/pam.d").mkdir(parents=True, exist_ok=True)
    (root / "etc/systemd/system").mkdir(parents=True, exist_ok=True)
    (root / "etc/gaze").mkdir(parents=True, exist_ok=True)
    (root / "sys/class/dmi/id").mkdir(parents=True, exist_ok=True)
    (root / "sys/class/video4linux/video0").mkdir(parents=True, exist_ok=True)
    (root / "sys/class/video4linux/video2").mkdir(parents=True, exist_ok=True)
    (root / "sys/class/video4linux/video3").mkdir(parents=True, exist_ok=True)
    (root / "dev").mkdir(parents=True, exist_ok=True)
    (root / pam_sec_dir).mkdir(parents=True, exist_ok=True)
    (root / "var/lib/facelock").mkdir(parents=True, exist_ok=True)

    (root / "etc/os-release").write_text(
        f'NAME="{os_id.title()}"\nPRETTY_NAME="{os_id.title()}"\nID={os_id}\nID_LIKE={os_like}\n',
        encoding="utf-8",
    )
    (root / "sys/class/dmi/id/sys_vendor").write_text(vendor, encoding="utf-8")
    (root / "sys/class/dmi/id/product_name").write_text(product, encoding="utf-8")
    (root / "sys/class/dmi/id/product_sku").write_text(sku, encoding="utf-8")

    (root / "sys/class/video4linux/video0/name").write_text("Web Camera - HD: Web Camera - H", encoding="utf-8")
    (root / "sys/class/video4linux/video2/name").write_text("Web Camera - HD: Face Authentic", encoding="utf-8")
    (root / "sys/class/video4linux/video3/name").write_text("Web Camera - HD: Face Authentic", encoding="utf-8")
    (root / "dev/video2").write_text("", encoding="utf-8")
    (root / "dev/video3").write_text("", encoding="utf-8")

    v4l_mock = tmp / "v4l2_mock"
    v4l_mock.mkdir(parents=True, exist_ok=True)
    (v4l_mock / "video2").write_text("[0]: 'GREY' (8-bit Greyscale)\n", encoding="utf-8")
    (v4l_mock / "video3").write_text("ioctl: VIDIOC_ENUM_FMT\n", encoding="utf-8")

    lsusb_mock = tmp / "lsusb.txt"
    lsusb_mock.write_text(f"Bus 003 Device 003: ID {usb_id} Chicony Electronics Co., Ltd\n", encoding="utf-8")

    (root / "etc/gaze/config.toml").write_text(
        '[cameras]\nir = "/dev/video2"\n[liveness]\nenabled = true\n',
        encoding="utf-8",
    )

    if with_gaze:
        (root / pam_sec_dir / "pam_gaze.so").write_text("ELF", encoding="utf-8")
        gaze_bin = tmp / "gaze"
        gaze_bin.write_text(
            "#!/usr/bin/env bash\n"
            'if [[ "$1" == "--version" ]]; then echo "gaze 0.7.0"; exit 0; fi\n'
            'if [[ "$1" == "list-faces" ]]; then echo "default"; exit 0; fi\n',
            encoding="utf-8",
        )
        gaze_bin.chmod(0o755)
    else:
        gaze_bin = tmp / "missing-gaze"

    if dm:
        service_map = {"greetd": "greetd.service", "gdm": "gdm.service", "sddm": "sddm.service"}
        target = f"/usr/lib/systemd/system/{service_map.get(dm, dm + '.service')}"
        (root / "etc/systemd/system/display-manager.service").symlink_to(target)

    # Default PAM files
    (root / "etc/pam.d/greetd").write_text(
        "#%PAM-1.0\n\n"
        "auth       required     pam_securetty.so\n"
        "auth       requisite    pam_nologin.so\n"
        "auth       sufficient   pam_fprintd.so max-tries=1 timeout=10\n"
        "auth       include      system-local-login\n"
        "account    include      system-local-login\n"
        "session    include      system-local-login\n",
        encoding="utf-8",
    )
    (root / "etc/pam.d/gdm-password").write_text(
        "#%PAM-1.0\n\n"
        "auth       requisite    pam_nologin.so\n"
        "auth       include      system-local-login\n"
        "auth       optional     pam_gnome_keyring.so\n"
        "account    include      system-local-login\n"
        "session    include      system-local-login\n"
        "session    optional     pam_gnome_keyring.so auto_start\n",
        encoding="utf-8",
    )
    (root / "etc/pam.d/sddm").write_text(
        "#%PAM-1.0\n\n"
        "auth       include      system-login\n"
        "-auth      optional     pam_kwallet5.so\n"
        "account    include      system-login\n"
        "session    include      system-login\n"
        "-session   optional     pam_kwallet5.so auto_start\n",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env.update(
        {
            "FACELOCK_ROOT": str(root),
            "FACELOCK_STATE_DIR": str(root / "var/lib/facelock"),
            "FACELOCK_MOCK_LSUSB": str(lsusb_mock),
            "FACELOCK_MOCK_V4L2": str(v4l_mock),
            "FACELOCK_MOCK_GAZE_BIN": str(gaze_bin),
            "FACELOCK_MOCK_SYSTEMCTL": "active",
        }
    )
    return env


class TestFaceLock(unittest.TestCase):
    def test_os_detection_all_supported_distros(self):
        cases = [
            ("cachyos", "arch", "pacman", "tested"),
            ("arch", "", "pacman", "supported"),
            ("fedora", "", "dnf", "supported"),
            ("opensuse-tumbleweed", "opensuse suse", "zypper", "supported"),
            ("debian", "", "apt", "supported"),
            ("ubuntu", "debian", "apt", "supported"),
        ]
        for os_id, os_like, pkg_mgr, tier in cases:
            with self.subTest(os_id=os_id), tempfile.TemporaryDirectory() as td:
                env = make_mock_root(Path(td), os_id=os_id, os_like=os_like)
                res = subprocess.run(
                    [str(PROJECT_DIR / "scripts/detect-os.sh"), "--json"],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                data = json.loads(res.stdout)
                self.assertTrue(data["supported"])
                self.assertEqual(data["pkg_manager"], pkg_mgr)
                self.assertEqual(data["support_tier"], tier)

    def test_unsupported_os(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="gentoo", os_like="")
            res = subprocess.run(
                [str(PROJECT_DIR / "scripts/detect-os.sh"), "--json"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertFalse(data["supported"])

    def test_hardware_detection_and_ir_node(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td))
            res = subprocess.run(
                [str(PROJECT_DIR / "scripts/detect-hardware.sh"), "--json"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            data = json.loads(res.stdout)
            self.assertTrue(data["supported"])
            self.assertTrue(data["dmi_match"])
            self.assertTrue(data["camera_usb_found"])
            self.assertEqual(data["ir_device"], "/dev/video2")

    def test_unsupported_hardware(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), vendor="Lenovo", product="ThinkPad X1", usb_id="1234:5678")
            res = subprocess.run(
                [str(PROJECT_DIR / "install.sh")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Unsupported hardware", res.stderr)

    def test_missing_gaze_without_mock_installer_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=False)
            pam_file = Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd"
            before = pam_file.read_text(encoding="utf-8")
            res = subprocess.run(
                [str(PROJECT_DIR / "install.sh")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Refusing official Gaze installation under non-root FACELOCK_ROOT", res.stderr)
            self.assertIn("FaceLock integration was NOT started", res.stderr)
            self.assertEqual(pam_file.read_text(encoding="utf-8"), before)

    def test_display_manager_detection(self):
        for dm, expected_pam in [("greetd", "greetd"), ("gdm", "gdm-face"), ("sddm", "sddm")]:
            with self.subTest(dm=dm), tempfile.TemporaryDirectory() as td:
                env = make_mock_root(Path(td), dm=dm)
                if dm == "greetd":
                    cfg = Path(env["FACELOCK_ROOT"]) / "etc/greetd"
                    cfg.mkdir(parents=True, exist_ok=True)
                    (cfg / "config.toml").write_text('command = "noctalia-greeter"\n', encoding="utf-8")
                res = subprocess.run(
                    [str(PROJECT_DIR / "scripts/detect-display-manager.sh"), "--json"],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                data = json.loads(res.stdout)
                self.assertEqual(data["display_manager"], dm)
                self.assertEqual(data["pam_service"], expected_pam)
                self.assertTrue(data["supported"])
                if dm == "greetd":
                    self.assertEqual(data["greeter"], "noctalia")

    def test_pam_parsing_debian_and_fallbacks(self):
        debian_pam = (
            "#%PAM-1.0\n"
            "auth       requisite    pam_nologin.so\n"
            "@include common-auth\n"
            "@include common-account\n"
            "@include common-session\n"
        )
        new_text, status = pam_manager.insert_gaze_block(debian_pam)
        self.assertEqual(status, "inserted")
        info = pam_manager.inspect_pam(new_text)
        self.assertTrue(info["has_gaze"])
        self.assertTrue(info["has_password_fallback"])
        self.assertLess(new_text.index("pam_gaze.so"), new_text.index("@include common-auth"))
        self.assertGreater(new_text.index("pam_gaze.so"), new_text.index("pam_nologin.so"))

    def test_install_idempotency_and_uninstall_for_all_dms(self):
        for dm, pam_rel in [("greetd", "etc/pam.d/greetd"), ("sddm", "etc/pam.d/sddm")]:
            with self.subTest(dm=dm), tempfile.TemporaryDirectory() as td:
                env = make_mock_root(Path(td), dm=dm)
                pam_file = Path(env["FACELOCK_ROOT"]) / pam_rel
                original_content = pam_file.read_text(encoding="utf-8")

                # Dry-run should not modify
                subprocess.run([str(PROJECT_DIR / "install.sh"), "--dry-run"], env=env, check=True, capture_output=True)
                self.assertEqual(pam_file.read_text(encoding="utf-8"), original_content)

                # First install
                subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, check=True, capture_output=True)
                after_first = pam_file.read_text(encoding="utf-8")
                self.assertIn("pam_gaze.so", after_first)
                info = pam_manager.inspect_pam(after_first)
                self.assertTrue(info["has_password_fallback"])
                if dm == "greetd":
                    self.assertTrue(info["has_fingerprint"])

                # Repeated install (idempotent)
                subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, check=True, capture_output=True)
                self.assertEqual(pam_file.read_text(encoding="utf-8"), after_first)

                # First uninstall restores exact original
                subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env, check=True, capture_output=True)
                self.assertEqual(pam_file.read_text(encoding="utf-8"), original_content)

                # Repeated uninstall is safe
                subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env, check=True, capture_output=True)
                self.assertEqual(pam_file.read_text(encoding="utf-8"), original_content)

    def test_uninstall_preserves_newer_user_edits(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), dm="greetd")
            pam_file = Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd"
            subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, check=True, capture_output=True)

            # User adds a custom comment/rule after install
            pam_file.write_text(pam_file.read_text(encoding="utf-8") + "# custom user rule\n", encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env, capture_output=True, text=True, check=True)
            self.assertIn("modified after FaceLock installation", res.stdout)
            final_text = pam_file.read_text(encoding="utf-8")
            self.assertNotIn("pam_gaze.so", final_text)
            self.assertIn("# custom user rule", final_text)

    def test_failed_installation_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), dm="greetd")
            pam_file = Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd"
            # Remove password fallback so integrate_pam_service refuses and fails
            pam_file.write_text("#%PAM-1.0\nauth requisite pam_nologin.so\n", encoding="utf-8")
            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertNotIn("pam_gaze.so", pam_file.read_text(encoding="utf-8"))



    def test_restore_preserves_permissions_and_timestamps(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), dm="greetd")
            pam_file = Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd"
            pam_file.chmod(0o640)
            os.utime(pam_file, (1700000000, 1700000000))
            orig_stat = pam_file.stat()

            subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, check=True, capture_output=True)
            subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env, check=True, capture_output=True)

            restored_stat = pam_file.stat()
            self.assertEqual(restored_stat.st_mode & 0o777, 0o640)
            self.assertEqual(int(restored_stat.st_mtime), int(orig_stat.st_mtime))
            self.assertEqual(restored_stat.st_uid, orig_stat.st_uid)
            self.assertEqual(restored_stat.st_gid, orig_stat.st_gid)

    def test_liveness_fail_closed_cases(self):
        bad_configs = [
            ("disabled", '[cameras]\nir = "/dev/video2"\n[liveness]\nenabled = false\n'),
            ("comment_spoof", '[cameras]\nir = "/dev/video2"\n[liveness]\nenabled = false # true\n'),
            ("missing_section", '[cameras]\nir = "/dev/video2"\n'),
            ("duplicate_key", '[liveness]\nenabled = true\nenabled = false\n'),
            ("malformed_toml", '[liveness\nenabled = true\n'),
            ("string_value", '[liveness]\nenabled = "true"\n'),
        ]
        for label, cfg_text in bad_configs:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as td:
                env = make_mock_root(Path(td), dm="greetd")
                cfg_path = Path(env["FACELOCK_ROOT"]) / "etc/gaze/config.toml"
                cfg_path.write_text(cfg_text, encoding="utf-8")
                res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("Gaze liveness check failed", res.stderr)

        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), dm="greetd")
            (Path(env["FACELOCK_ROOT"]) / "etc/gaze/config.toml").unlink()
            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("missing_or_unreadable", res.stderr)

    def test_invalid_dm_override_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), dm="greetd")
            for bad_dm in ("lightdm", "../greetd", "foo;id"):
                res = subprocess.run(
                    [str(PROJECT_DIR / "install.sh"), "--dm", bad_dm],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 2)
                self.assertIn("Invalid display manager override", res.stderr)

    def test_detection_failure_when_os_release_missing(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), dm="greetd")
            (Path(env["FACELOCK_ROOT"]) / "etc/os-release").unlink()
            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("OS detection failed", res.stderr)
            self.assertNotIn("unbound variable", res.stderr)



    def test_restore_explicit_uid_gid_handling(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), dm="greetd")
            pam_file = Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd"
            subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, check=True, capture_output=True)

            manifest_path = Path(env["FACELOCK_STATE_DIR"]) / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            bak_path = Path(manifest["files"][0]["backup_path"])

            if os.geteuid() == 0:
                os.chown(bak_path, 65534, 65534)
                subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env, check=True, capture_output=True)
                st = pam_file.stat()
                self.assertEqual(st.st_uid, 65534)
                self.assertEqual(st.st_gid, 65534)
            else:
                # Non-root cannot chown to arbitrary UIDs; verify via PYTHONPATH spy that restore.sh
                # invokes os.chown with the exact backup (st_uid, st_gid) before os.replace.
                spy_dir = Path(td) / "spy"
                spy_dir.mkdir()
                log_file = Path(td) / "chown_calls.log"
                (spy_dir / "sitecustomize.py").write_text(
                    "import os, pathlib\n"
                    "_orig_chown = os.chown\n"
                    "def _spy_chown(path, uid, gid, *a, **kw):\n"
                    f"    pathlib.Path({str(log_file)!r}).write_text(f'{{uid}}:{{gid}}', encoding='utf-8')\n"
                    "    return _orig_chown(path, uid, gid, *a, **kw)\n"
                    "os.chown = _spy_chown\n",
                    encoding="utf-8",
                )
                env_spy = env.copy()
                env_spy["PYTHONPATH"] = str(spy_dir)
                bak_stat = bak_path.stat()
                subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env_spy, check=True, capture_output=True)
                self.assertEqual(log_file.read_text(encoding="utf-8").strip(), f"{bak_stat.st_uid}:{bak_stat.st_gid}")

    def test_restore_aborts_safely_when_chown_fails(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), dm="greetd")
            pam_file = Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd"
            subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, check=True, capture_output=True)
            before_restore = pam_file.read_text(encoding="utf-8")

            spy_dir = Path(td) / "fail_chown"
            spy_dir.mkdir()
            (spy_dir / "sitecustomize.py").write_text(
                "import os\n"
                "def _fail_chown(*args, **kwargs):\n"
                "    raise PermissionError('simulated chown failure')\n"
                "os.chown = _fail_chown\n",
                encoding="utf-8",
            )
            env_fail = env.copy()
            env_fail["PYTHONPATH"] = str(spy_dir)

            res = subprocess.run([str(PROJECT_DIR / "scripts/restore.sh")], env=env_fail, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("simulated chown failure", res.stderr)
            # Original file must remain untouched and no temp files left behind
            self.assertEqual(pam_file.read_text(encoding="utf-8"), before_restore)
            leftover = [p for p in pam_file.parent.iterdir() if ".restore." in p.name]
            self.assertEqual(leftover, [])




class TestArchAdapter(unittest.TestCase):
    def _run(self, env, args=None):
        cmd = [str(PROJECT_DIR / "integrations/distros/arch/adapter.sh")]
        if args:
            cmd.extend(args)
        return subprocess.run(cmd, env=env, capture_output=True, text=True)

    def test_cachyos_valid(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="cachyos", os_like="arch", dm="greetd")
            res = self._run(env)
            self.assertEqual(res.returncode, 0)

    def test_arch_valid(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="arch", os_like="", dm="greetd")
            res = self._run(env)
            self.assertEqual(res.returncode, 0)

    def test_fedora_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="fedora", os_like="", dm="greetd")
            res = self._run(env)
            self.assertNotEqual(res.returncode, 0)

    def test_missing_os_release(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="cachyos", os_like="arch", dm="greetd")
            (Path(env["FACELOCK_ROOT"]) / "etc/os-release").unlink()
            res = self._run(env)
            self.assertNotEqual(res.returncode, 0)

    def test_missing_pam(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="cachyos", os_like="arch", dm="greetd")
            (Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd").unlink()
            res = self._run(env)
            self.assertNotEqual(res.returncode, 0)

    def test_package_managed(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="cachyos", os_like="arch", dm="greetd")
            pam = Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd"
            pam.write_text(pam.read_text() + "# pambase managed\n", encoding="utf-8")
            res = self._run(env)
            self.assertNotEqual(res.returncode, 0)

    def test_dry_run_no_change(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="cachyos", os_like="arch", dm="greetd")
            pam = Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd"
            before = pam.read_text()
            res = self._run(env, ["--dry-run"])
            self.assertEqual(res.returncode, 0)
            self.assertEqual(pam.read_text(), before)

    def test_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="cachyos", os_like="arch", dm="greetd")
            self._run(env)
            res = self._run(env)
            self.assertEqual(res.returncode, 0)


class TestFedoraAdapter(unittest.TestCase):
    def _run(self, env, args=None):
        cmd = [str(PROJECT_DIR / "integrations/distros/fedora/adapter.sh")]
        if args:
            cmd.extend(args)
        return subprocess.run(cmd, env=env, capture_output=True, text=True)

    def test_fedora_rejected_without_authselect(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="fedora", os_like="", dm="greetd")
            res = self._run(env)
            self.assertNotEqual(res.returncode, 0)

    def test_non_fedora_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="cachyos", os_like="arch", dm="greetd")
            res = self._run(env)
            self.assertNotEqual(res.returncode, 0)

    def test_missing_os_release(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="fedora", os_like="", dm="greetd")
            (Path(env["FACELOCK_ROOT"]) / "etc/os-release").unlink()
            res = self._run(env)
            self.assertNotEqual(res.returncode, 0)

    def test_dry_run_no_change(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="fedora", os_like="", dm="greetd")
            pam = Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd"
            before = pam.read_text()
            res = self._run(env, ["--dry-run"])
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual(pam.read_text(), before)

class TestFedoraInspectionLayer(unittest.TestCase):
    def _run(self, env, args=None, authselect_output=None):
        if authselect_output is not None:
            bindir = Path(env["FACELOCK_ROOT"]).parent / "bindir"
            bindir.mkdir(parents=True, exist_ok=True)
            (bindir / "authselect").write_text(
                "#!/usr/bin/env bash\nprintf '%s\\n' " + repr(authselect_output) + "\n",
                encoding="utf-8",
            )
            (bindir / "authselect").chmod(0o755)
            env = dict(env)
            env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
        cmd = [str(PROJECT_DIR / "integrations/distros/fedora/adapter.sh")]
        if args:
            cmd.extend(args)
        return subprocess.run(cmd, env=env, capture_output=True, text=True)

    def test_vendor_profile(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="fedora", os_like="", dm="greetd")
            res = self._run(env, authselect_output="sssd")
            self.assertEqual(res.returncode, 0)
            self.assertIn("base=sssd", res.stdout)

    def test_custom_profile(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="fedora", os_like="", dm="greetd")
            res = self._run(env, authselect_output="custom/test")
            self.assertEqual(res.returncode, 0)
            self.assertIn("profile=facelock", res.stdout)

    def test_features(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="fedora", os_like="", dm="greetd")
            res = self._run(env, authselect_output="sssd\nwith-fingerprint\nwith-silent-lastlog")
            self.assertEqual(res.returncode, 0)
            self.assertIn("with-fingerprint", res.stdout)

    def test_missing_authselect(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="fedora", os_like="", dm="greetd")
            res = self._run(env)
            self.assertNotEqual(res.returncode, 0)

    def test_invalid_output(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="fedora", os_like="", dm="greetd")
            res = self._run(env, authselect_output="")
            self.assertNotEqual(res.returncode, 0)

    def test_non_fedora(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="cachyos", os_like="arch", dm="greetd")
            res = self._run(env)
            self.assertNotEqual(res.returncode, 0)

    def test_dry_run_no_change(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), os_id="fedora", os_like="", dm="greetd")
            pam = Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd"
            before = pam.read_text()
            res = self._run(env, ["--dry-run"], authselect_output="sssd")
            self.assertEqual(res.returncode, 0)
            self.assertEqual(pam.read_text(), before)


def make_gdm_extension(root: Path, shell_versions=None, uuid="gaze@gundulabs.com", version="0.7.0") -> Path:
    ext_dir = root / "usr/share/gnome-shell/extensions" / uuid
    ext_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "uuid": uuid,
        "name": "Gaze Face Authentication",
        "version": version,
        "shell-version": shell_versions if shell_versions is not None else ["45", "46", "47", "48", "49", "50", "51"],
        "session-modes": ["user", "unlock-dialog", "gdm"],
        "settings-schema": "org.gnome.shell.extensions.gaze",
    }
    (ext_dir / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    (ext_dir / "extension.js").write_text("// mock\n", encoding="utf-8")
    return ext_dir


def make_mock_tool(bindir: Path, name: str, script_body: str) -> Path:
    bindir.mkdir(parents=True, exist_ok=True)
    tool = bindir / name
    log_line = (
        'if [[ -n "${FACELOCK_MOCK_LOG:-}" ]]; then '
        f'printf "%s %s\\n" "{name}" "$*" >>"$FACELOCK_MOCK_LOG"; fi\n'
    )
    tool.write_text("#!/usr/bin/env bash\n" + log_line + script_body + "\n", encoding="utf-8")
    tool.chmod(0o755)
    return tool


class TestGdmArchitecture(unittest.TestCase):
    def _gdm_env(
        self,
        td: str,
        os_id: str = "cachyos",
        os_like: str = "arch",
        with_extension: bool = True,
        shell_version: str = "GNOME Shell 47.2",
        ext_shell_versions=None,
        gaze_version: str = "0.7.0",
        with_fingerprint: bool = True,
        with_authselect: bool = False,
        authselect_output: str = "gaze\nwith-silent-lastlog",
        with_pam_auth_update: bool = False,
        with_pam_config: bool = False,
        gdm_disable_user_extensions: Optional[str] = None,
    ) -> dict[str, str]:
        tmp = Path(td)
        env = make_mock_root(tmp, os_id=os_id, os_like=os_like, dm="gdm")
        root = Path(env["FACELOCK_ROOT"])

        # Override mock gaze binary version if needed
        gaze_bin = Path(env["FACELOCK_MOCK_GAZE_BIN"])
        gaze_bin.write_text(
            "#!/usr/bin/env bash\n"
            f'if [[ "$1" == "--version" ]]; then echo "gaze {gaze_version}"; exit 0; fi\n'
            'if [[ "$1" == "list-faces" ]]; then echo "default"; exit 0; fi\n',
            encoding="utf-8",
        )
        gaze_bin.chmod(0o755)

        if with_fingerprint:
            (root / "etc/pam.d/gdm-fingerprint").write_text(
                "#%PAM-1.0\n"
                "auth       required     pam_fprintd.so\n"
                "account    include      system-local-login\n"
                "session    include      system-local-login\n",
                encoding="utf-8",
            )

        if with_extension:
            make_gdm_extension(root, shell_versions=ext_shell_versions)

        bindir = tmp / "gdm_bindir"
        ext_mock = make_mock_tool(bindir, "gnome-extensions", "exit 0")
        gs_mock = make_mock_tool(bindir, "gsettings", "exit 0")
        dc_mock = make_mock_tool(bindir, "dconf", "exit 0")
        env["FACELOCK_MOCK_GNOME_SHELL_VERSION"] = shell_version
        env["FACELOCK_MOCK_GNOME_EXTENSIONS"] = str(ext_mock)
        env["FACELOCK_MOCK_GSETTINGS"] = str(gs_mock)
        env["FACELOCK_MOCK_DCONF"] = str(dc_mock)
        env["FACELOCK_MOCK_PACMAN_OWNER"] = ""

        if with_authselect:
            make_mock_tool(bindir, "authselect", f"printf '%s\\n' {authselect_output!r}")
        if with_pam_auth_update:
            make_mock_tool(bindir, "pam-auth-update", "exit 0")
            (root / "usr/share/pam-configs").mkdir(parents=True, exist_ok=True)
            (root / "usr/share/pam-configs/gaze").write_text("Name: Gaze\n", encoding="utf-8")

        if with_pam_config:
            make_mock_tool(bindir, "pam-config", "exit 0")
            def_file = root / "usr/lib/pam-config.d/gaze.conf"
            def_file.parent.mkdir(parents=True, exist_ok=True)
            def_file.write_text("[pam_gaze.so]\nAuth: auth\tsufficient\tpam_gaze.so\nAuth-Priority: 800\n", encoding="utf-8")

        if gdm_disable_user_extensions is not None:
            dis_mock = make_mock_tool(bindir, "gdm-disable-check", f"echo {gdm_disable_user_extensions}")
            env["FACELOCK_MOCK_GDM_DISABLE_EXTENSIONS"] = str(dis_mock)

        hook_log = tmp / "hook_log.txt"
        hook_log.write_text("", encoding="utf-8")
        env["FACELOCK_MOCK_LOG"] = str(hook_log)
        env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
        return env

    def test_gdm_face_generation_all_families(self):
        sys.path.insert(0, str(PROJECT_DIR / "integrations/gdm"))
        import gdm_pam  # noqa: E402

        expected_auth_chain = [
            "auth        required     pam_env.so",
            "auth        requisite    pam_faillock.so preauth",
            "auth        [success=1 default=ignore] pam_gaze.so",
            "auth        requisite    pam_deny.so",
            "auth        required     pam_faillock.so authsucc",
            "auth        required     pam_permit.so",
        ]
        family_stacks = {
            "arch": ["account     include      system-auth", "session     include      system-local-login"],
            "fedora": ["auth        include      postlogin", "account     include      system-auth", "session     include      system-auth"],
            "debian": ["account     include      common-account", "session     include      common-session"],
            "suse": ["auth        include      postlogin-auth", "account     substack     common-account", "session     substack     common-session"],
        }
        for family, expected_stacks in family_stacks.items():
            with self.subTest(family=family):
                content = gdm_pam.generate_gdm_face_pam(family)
                lines = [l.strip() for l in content.splitlines() if l.strip() and not l.strip().startswith("#")]
                self.assertEqual(lines[:6], [l.strip() for l in expected_auth_chain])
                for expected in expected_stacks:
                    self.assertIn(expected, lines)
                self.assertIn("password    required     pam_deny.so", lines)
                self.assertIn("-auth       optional     pam_gnome_keyring.so use_authtok", lines)
                self.assertIn("-auth       optional     pam_oo7.so", lines)
                self.assertIn("-session    optional     pam_gnome_keyring.so auto_start", lines)
                self.assertIn("-session    optional     pam_oo7.so auto_start", lines)
                self.assertNotIn("pam_gaze_grosshack.so", content)
                val = gdm_pam.validate_gdm_face_content(content)
                self.assertTrue(val["valid"], val["issues"])
                self.assertTrue(val["auth_chain_safe"])

        with self.assertRaises(ValueError):
            gdm_pam.generate_gdm_face_pam("unknown")

    def test_gdm_face_rejects_deprecated_grosshack(self):
        sys.path.insert(0, str(PROJECT_DIR / "integrations/gdm"))
        import gdm_pam  # noqa: E402

        bad = (
            "#%PAM-1.0\n"
            "auth       sufficient   pam_gaze_grosshack.so\n"
            "account    include      system-local-login\n"
            "session    include      system-local-login\n"
        )
        val = gdm_pam.validate_gdm_face_content(bad)
        self.assertFalse(val["valid"])
        self.assertTrue(val["has_deprecated_grosshack"])

    def test_gdm_install_idempotence_and_uninstall_preserves_fallbacks(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._gdm_env(td, os_id="cachyos", os_like="arch")
            root = Path(env["FACELOCK_ROOT"])
            gdm_pw = root / "etc/pam.d/gdm-password"
            gdm_fp = root / "etc/pam.d/gdm-fingerprint"
            gdm_face = root / "etc/pam.d/gdm-face"
            dconf_file = root / "etc/dconf/db/gdm.d/99-gaze"

            pw_orig = gdm_pw.read_text(encoding="utf-8")
            fp_orig = gdm_fp.read_text(encoding="utf-8")

            # Dry-run creates nothing
            res = subprocess.run([str(PROJECT_DIR / "install.sh"), "--dry-run"], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(gdm_face.exists())
            self.assertFalse(dconf_file.exists())

            # First install creates gdm-face and 99-gaze; leaves gdm-password & gdm-fingerprint untouched
            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(gdm_face.is_file())
            self.assertTrue(dconf_file.is_file())
            self.assertEqual(gdm_pw.read_text(encoding="utf-8"), pw_orig)
            self.assertEqual(gdm_fp.read_text(encoding="utf-8"), fp_orig)
            self.assertIn("pam_gaze.so", gdm_face.read_text(encoding="utf-8"))
            self.assertNotIn("pam_gaze.so", gdm_pw.read_text(encoding="utf-8"))

            face_first = gdm_face.read_text(encoding="utf-8")
            dconf_first = dconf_file.read_text(encoding="utf-8")

            # Second install is idempotent
            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(gdm_face.read_text(encoding="utf-8"), face_first)
            self.assertEqual(dconf_file.read_text(encoding="utf-8"), dconf_first)

            # Uninstall removes FaceLock-created gdm-face and 99-gaze; preserves fallbacks
            res = subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(gdm_face.exists())
            self.assertFalse(dconf_file.exists())
            self.assertEqual(gdm_pw.read_text(encoding="utf-8"), pw_orig)
            self.assertEqual(gdm_fp.read_text(encoding="utf-8"), fp_orig)

    def test_gdm_arch_package_owned_file_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._gdm_env(td, os_id="arch", os_like="")
            root = Path(env["FACELOCK_ROOT"])
            gdm_face = root / "etc/pam.d/gdm-face"
            pkg_content = (
                "#%PAM-1.0\n"
                "auth        required                                     pam_env.so\n"
                "auth        requisite                                    pam_faillock.so preauth\n"
                "auth        [success=1 default=ignore]                   pam_gaze.so\n"
                "auth        requisite                                    pam_deny.so\n"
                "auth        required                                     pam_faillock.so authsucc\n"
                "auth        required                                     pam_permit.so\n"
                "-auth       optional                                     pam_gnome_keyring.so use_authtok\n"
                "-auth       optional                                     pam_oo7.so\n"
                "account     required                                     pam_nologin.so\n"
                "account     include                                      system-auth\n"
                "password    required                                     pam_deny.so\n"
                "session     include                                      system-local-login\n"
                "-session    optional                                     pam_gnome_keyring.so auto_start\n"
                "-session    optional                                     pam_oo7.so auto_start\n"
            )
            gdm_face.write_text(pkg_content, encoding="utf-8")
            env["FACELOCK_MOCK_PACMAN_OWNER"] = f"{gdm_face} is owned by gaze-gnome-extension 0.7.0-1"

            res = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/adapter.sh")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(gdm_face.read_text(encoding="utf-8"), pkg_content)

            # An unsafe package-owned file must be preserved but NOT accepted.
            unsafe = "#%PAM-1.0\nauth sufficient pam_gaze.so\naccount include system-auth\nsession include system-local-login\n"
            gdm_face.write_text(unsafe, encoding="utf-8")
            res2 = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/adapter.sh")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res2.returncode, 0)
            self.assertEqual(gdm_face.read_text(encoding="utf-8"), unsafe)

    def test_gdm_fedora_authselect_handler(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._gdm_env(td, os_id="fedora", os_like="", with_authselect=True)
            root = Path(env["FACELOCK_ROOT"])
            gdm_pw = root / "etc/pam.d/gdm-password"
            pw_orig = gdm_pw.read_text(encoding="utf-8")

            res = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/adapter.sh")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            fedora_face = (root / "etc/pam.d/gdm-face").read_text(encoding="utf-8")
            self.assertIn("account     include      system-auth", fedora_face)
            self.assertIn("session     include      postlogin", fedora_face)
            self.assertIn("auth        include      postlogin", fedora_face)
            self.assertIn("password    required     pam_deny.so", fedora_face)
            self.assertEqual(gdm_pw.read_text(encoding="utf-8"), pw_orig)

    def test_gdm_debian_ubuntu_pam_auth_update_handler(self):
        for os_id, os_like in [("debian", ""), ("ubuntu", "debian")]:
            with self.subTest(os_id=os_id), tempfile.TemporaryDirectory() as td:
                env = self._gdm_env(td, os_id=os_id, os_like=os_like, with_pam_auth_update=True)
                root = Path(env["FACELOCK_ROOT"])
                gdm_pw = root / "etc/pam.d/gdm-password"
                pw_orig = gdm_pw.read_text(encoding="utf-8")

                res = subprocess.run(
                    [str(PROJECT_DIR / "integrations/gdm/adapter.sh")],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                deb_face = (root / "etc/pam.d/gdm-face").read_text(encoding="utf-8")
                self.assertIn("account     include      common-account", deb_face)
                self.assertIn("session     include      common-session", deb_face)
                self.assertIn("password    required     pam_deny.so", deb_face)
                self.assertEqual(gdm_pw.read_text(encoding="utf-8"), pw_orig)

    def test_gdm_unsupported_distro_and_gaze_version(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._gdm_env(td, os_id="nixos", os_like="")
            res = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/adapter.sh")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("UNSUPPORTED", res.stderr)

        with tempfile.TemporaryDirectory() as td:
            env = self._gdm_env(td, os_id="cachyos", os_like="arch", gaze_version="0.6.9")
            res = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/adapter.sh")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Unsupported Gaze version", res.stderr)

    def test_gdm_gnome_extension_version_compatibility(self):
        for bad_ver in ("GNOME Shell 44.5", "GNOME Shell 52.0"):
            with self.subTest(shell=bad_ver), tempfile.TemporaryDirectory() as td:
                env = self._gdm_env(td, os_id="cachyos", os_like="arch", shell_version=bad_ver)
                res = subprocess.run(
                    [str(PROJECT_DIR / "integrations/gdm/gnome_extension.py"), "status"],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertFalse(data["shell_compatible"])

    def test_gdm_failure_triggers_rollback_of_created_gdm_face(self):
        with tempfile.TemporaryDirectory() as td:
            # Missing GNOME extension causes step 5 to fail after step 4 creates gdm-face.
            env = self._gdm_env(td, os_id="cachyos", os_like="arch", with_extension=False)
            root = Path(env["FACELOCK_ROOT"])
            gdm_face = root / "etc/pam.d/gdm-face"
            gdm_pw = root / "etc/pam.d/gdm-password"
            pw_orig = gdm_pw.read_text(encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            # Rollback must remove the newly created gdm-face and preserve gdm-password.
            self.assertFalse(gdm_face.exists())
            self.assertEqual(gdm_pw.read_text(encoding="utf-8"), pw_orig)

    def test_gdm_uninstall_preserves_externally_modified_created_file(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._gdm_env(td, os_id="cachyos", os_like="arch")
            root = Path(env["FACELOCK_ROOT"])
            gdm_face = root / "etc/pam.d/gdm-face"
            manifest = Path(env["FACELOCK_STATE_DIR"]) / "manifest.json"

            subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, check=True, capture_output=True)
            gdm_face.write_text(gdm_face.read_text(encoding="utf-8") + "# custom edit\n", encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(gdm_face.exists())
            self.assertIn("# custom edit", gdm_face.read_text(encoding="utf-8"))
            # Manifest must be retained so a follow-up --force uninstall can remove it.
            self.assertTrue(manifest.is_file())
            data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(len(data["files"]), 1)
            self.assertEqual(data["files"][0]["original_path"], str(gdm_face))

            # Follow-up --force removes the preserved file and cleans up the manifest.
            res2 = subprocess.run([str(PROJECT_DIR / "uninstall.sh"), "--force"], env=env, capture_output=True, text=True)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertFalse(gdm_face.exists())
            self.assertFalse(manifest.exists())

    def test_gdm_fedora_auth_order_gaze_before_permit(self):
        sys.path.insert(0, str(PROJECT_DIR / "integrations/gdm"))
        import gdm_pam  # noqa: E402

        content = gdm_pam.generate_gdm_face_pam("fedora")
        idx = lambda needle: content.index(needle)
        self.assertLess(idx("pam_faillock.so preauth"), idx("pam_gaze.so"))
        self.assertLess(idx("pam_gaze.so"), idx("pam_deny.so"))
        self.assertLess(idx("pam_deny.so"), idx("pam_faillock.so authsucc"))
        self.assertLess(idx("pam_faillock.so authsucc"), idx("auth        required     pam_permit.so"))
        self.assertNotIn("auth       optional     pam_permit.so", content)
        self.assertNotIn("auth       substack     password-auth", content)
        self.assertIn("account     include      system-auth", content)
        self.assertIn("session     include      system-auth", content)

    def test_gdm_grosshack_comment_allowed_active_rejected(self):
        sys.path.insert(0, str(PROJECT_DIR / "integrations/gdm"))
        import gdm_pam  # noqa: E402

        safe = gdm_pam.generate_gdm_face_pam("arch")
        with_comment = safe.replace(
            gdm_pam.BEGIN_MARKER,
            gdm_pam.BEGIN_MARKER + "\n# Replaced pam_gaze_grosshack.so with pam_gaze.so",
        )
        val = gdm_pam.validate_gdm_face_content(with_comment)
        self.assertTrue(val["valid"], val["issues"])
        self.assertFalse(val["has_deprecated_grosshack"])

    def test_gdm_symlink_targets_refused(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._gdm_env(td, os_id="cachyos", os_like="arch")
            root = Path(env["FACELOCK_ROOT"])
            decoy = Path(td) / "decoy"
            decoy.write_text("do not overwrite\n", encoding="utf-8")

            gdm_face = root / "etc/pam.d/gdm-face"
            gdm_face.symlink_to(decoy)
            res = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/gdm_pam.py"), "install", "--distro-family", "arch", "--pam-dir", str(root / "etc/pam.d")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("conflict_symlink", res.stdout)
            self.assertEqual(decoy.read_text(encoding="utf-8"), "do not overwrite\n")

            dconf_file = root / "etc/dconf/db/gdm.d/99-gaze"
            dconf_file.parent.mkdir(parents=True, exist_ok=True)
            dconf_file.symlink_to(decoy)
            res2 = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/gnome_extension.py"), "enable"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res2.returncode, 0)
            self.assertIn("symlink_target_refused", res2.stdout)
            self.assertEqual(decoy.read_text(encoding="utf-8"), "do not overwrite\n")

    def test_gdm_dconf_update_failure_rolls_back_both_files(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._gdm_env(td, os_id="cachyos", os_like="arch")
            root = Path(env["FACELOCK_ROOT"])
            gdm_face = root / "etc/pam.d/gdm-face"
            dconf_file = root / "etc/dconf/db/gdm.d/99-gaze"
            gdm_pw = root / "etc/pam.d/gdm-password"
            pw_orig = gdm_pw.read_text(encoding="utf-8")

            fail_dconf = Path(td) / "fail_dconf"
            fail_dconf.write_text("#!/usr/bin/env bash\necho 'dconf db error' >&2\nexit 1\n", encoding="utf-8")
            fail_dconf.chmod(0o755)
            env["FACELOCK_MOCK_DCONF"] = str(fail_dconf)

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("dconf_update_failed", res.stderr)
            self.assertFalse(gdm_face.exists())
            self.assertFalse(dconf_file.exists())
            self.assertEqual(gdm_pw.read_text(encoding="utf-8"), pw_orig)

    def test_gdm_restore_refuses_symlink_without_force(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._gdm_env(td, os_id="cachyos", os_like="arch")
            root = Path(env["FACELOCK_ROOT"])
            gdm_face = root / "etc/pam.d/gdm-face"
            decoy = Path(td) / "decoy"
            decoy.write_text("target\n", encoding="utf-8")

            subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, check=True, capture_output=True)
            gdm_face.unlink()
            gdm_face.symlink_to(decoy)

            res = subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(gdm_face.is_symlink())
            self.assertTrue(decoy.exists())


class TestGdmHardening(unittest.TestCase):
    """Regression tests for GDM PAM fail-closed behavior, extension status,
    atomicity, distro safety, and interrupted/uninstall lifecycle.
    """

    def _env(self, td: str, **kwargs):
        return TestGdmArchitecture()._gdm_env(td, **kwargs)

    def test_gdm_face_rejects_auth_bypass_patterns(self):
        sys.path.insert(0, str(PROJECT_DIR / "integrations/gdm"))
        import gdm_pam  # noqa: E402

        safe = gdm_pam.generate_gdm_face_pam("arch")
        unsafe_cases = {
            "original_bypass_success_done_plus_optional_permit": safe.replace(
                "[success=1 default=ignore] pam_gaze.so", "[success=done default=ignore] pam_gaze.so"
            ).replace(
                "auth        requisite    pam_deny.so", "auth        optional     pam_permit.so\nauth        requisite    pam_deny.so"
            ),
            "optional_permit_after_gaze": safe.replace(
                "auth        requisite    pam_deny.so", "auth        optional     pam_permit.so\nauth        requisite    pam_deny.so"
            ),
            "success_sufficient_gaze": safe.replace(
                "auth        [success=1 default=ignore] pam_gaze.so", "auth        sufficient   pam_gaze.so"
            ),
            "simultaneous_option": safe.replace(
                "pam_gaze.so", "pam_gaze.so simultaneous"
            ),
            "missing_faillock_preauth": safe.replace(
                "auth        requisite    pam_faillock.so preauth\n", ""
            ),
            "missing_faillock_authsucc": safe.replace(
                "auth        required     pam_faillock.so authsucc\n", ""
            ),
            "authfail_counts_rejected_faces": safe.replace(
                "auth        requisite    pam_deny.so",
                "auth        [default=bad success=ok user_unknown=ignore] pam_faillock.so authfail\n"
                "auth        requisite    pam_deny.so",
            ),
            "missing_pam_deny": safe.replace("auth        requisite    pam_deny.so\n", ""),
            "password_not_denied": safe.replace(
                "password    required     pam_deny.so", "password    include      system-local-login"
            ),
            "missing_session_stack": safe.replace(
                "session     include      system-local-login\n", ""
            ),
            "account_fail_open": safe.replace(
                "account     required     pam_nologin.so", "account     sufficient   pam_permit.so"
            ),
            "grosshack_active": safe.replace("pam_gaze.so", "pam_gaze_grosshack.so"),
        }
        auth_chain_cases = {
            "original_bypass_success_done_plus_optional_permit",
            "optional_permit_after_gaze",
            "success_sufficient_gaze",
            "simultaneous_option",
            "missing_faillock_preauth",
            "missing_faillock_authsucc",
            "authfail_counts_rejected_faces",
            "missing_pam_deny",
            "grosshack_active",
        }
        for name, content in unsafe_cases.items():
            with self.subTest(case=name):
                res = gdm_pam.validate_gdm_face_content(content)
                self.assertFalse(res["valid"], f"{name} was accepted")
                if name in auth_chain_cases:
                    self.assertFalse(res["auth_chain_safe"], f"{name} auth chain marked safe")

    def test_gdm_face_accepts_upstream_packaged_stacks(self):
        sys.path.insert(0, str(PROJECT_DIR / "integrations/gdm"))
        import gdm_pam  # noqa: E402

        upstream_common = (
            "auth        required                                     pam_env.so\n"
            "# Face-only, so the lockout gate has to sit in front of Gaze.\n"
            "auth        requisite                                    pam_faillock.so preauth\n"
            "auth        [success=1 default=ignore]                   pam_gaze.so\n"
            "auth        requisite                                    pam_deny.so\n"
            "auth        required                                     pam_faillock.so authsucc\n"
            "auth        required                                     pam_permit.so\n"
            "-auth       optional                                     pam_gnome_keyring.so use_authtok\n"
            "-auth       optional                                     pam_oo7.so\n"
        )
        stacks = {
            "fedora": upstream_common + "auth        include                                      postlogin\n"
            "account     required                                     pam_nologin.so\n"
            "account     include                                      system-auth\n"
            "password    required                                     pam_deny.so\n"
            "session     required                                     pam_loginuid.so\n"
            "session     include                                      system-auth\n"
            "session     include                                      postlogin\n"
            "-session    optional                                     pam_gnome_keyring.so auto_start\n"
            "-session    optional                                     pam_oo7.so auto_start\n",
            "arch": upstream_common +
            "account     required                                     pam_nologin.so\n"
            "account     include                                      system-auth\n"
            "password    required                                     pam_deny.so\n"
            "session     include                                      system-local-login\n"
            "-session    optional                                     pam_gnome_keyring.so auto_start\n"
            "-session    optional                                     pam_oo7.so auto_start\n",
            "debian": upstream_common +
            "account     required                                     pam_nologin.so\n"
            "account     include                                      common-account\n"
            "password    required                                     pam_deny.so\n"
            "session     required                                     pam_loginuid.so\n"
            "session     include                                      common-session\n"
            "-session    optional                                     pam_gnome_keyring.so auto_start\n"
            "-session    optional                                     pam_oo7.so auto_start\n",
            "suse": upstream_common + "auth        include                                      postlogin-auth\n"
            "account     required                                     pam_nologin.so\n"
            "account     substack                                     common-account\n"
            "account     include                                      postlogin-account\n"
            "password    required                                     pam_deny.so\n"
            "session     required                                     pam_loginuid.so\n"
            "session     optional                                     pam_keyinit.so force revoke\n"
            "session     substack                                     common-session\n"
            "session     include                                      postlogin-session\n"
            "-session    optional                                     pam_gnome_keyring.so auto_start\n"
            "-session    optional                                     pam_oo7.so auto_start\n",
        }
        for family, content in stacks.items():
            with self.subTest(family=family):
                res = gdm_pam.validate_gdm_face_content(content)
                self.assertTrue(res["valid"], res["issues"])
                self.assertFalse(res["managed_by_facelock"])

    def test_gdm_extension_metadata_authoritative_and_gdm_mode(self):
        sys.path.insert(0, str(PROJECT_DIR / "integrations/gdm"))
        import gnome_extension  # noqa: E402

        with tempfile.TemporaryDirectory() as td:
            env = self._env(td, ext_shell_versions=["45", "46", "47"])
            root = Path(env["FACELOCK_ROOT"])
            res = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/gnome_extension.py"), "status"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertTrue(data["shell_compatible"])
            self.assertTrue(data["gdm_session_mode_declared"])
            self.assertFalse(data["extension_activation_verified"])
            self.assertIn("45-51", data["upstream_documented_shell_range"])

            # Shell 52 not declared by installed metadata -> incompatible.
            env["FACELOCK_MOCK_GNOME_SHELL_VERSION"] = "GNOME Shell 52.0"
            res2 = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/gnome_extension.py"), "status"],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(res2.returncode, 0)
            self.assertFalse(json.loads(res2.stdout)["shell_compatible"])

            # Metadata without 'gdm' session mode is rejected.
            meta_path = root / "usr/share/gnome-shell/extensions/gaze@gundulabs.com/metadata.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["session-modes"] = ["user", "unlock-dialog"]
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            env["FACELOCK_MOCK_GNOME_SHELL_VERSION"] = "GNOME Shell 47.2"
            info = gnome_extension.inspect_extension(root)
            self.assertFalse(info["gdm_session_mode_declared"])
            self.assertTrue(info["issues"])

    def test_gdm_extension_dconf_not_conflated_with_activation(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._env(td)
            root = Path(env["FACELOCK_ROOT"])
            log = Path(env["FACELOCK_MOCK_LOG"])

            res = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/gnome_extension.py"), "enable"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["dconf_action"], "created")
            self.assertEqual(data["status"], "configured")
            self.assertFalse(data["extension_activation_verified"])
            self.assertTrue(data["reboot_or_restart_required"])
            self.assertIn("does NOT activate", data["note"])
            self.assertIn("dconf update", log.read_text(encoding="utf-8"))

            # Status must not claim activation just because dconf keyfile exists.
            status = json.loads(subprocess.check_output(
                [str(PROJECT_DIR / "integrations/gdm/gnome_extension.py"), "status"],
                env=env, text=True,
            ))
            self.assertTrue(status["dconf_enabled"])
            self.assertFalse(status["extension_activation_verified"])

            # Upstream's expected pre-reboot failure of gnome-extensions enable is non-fatal.
            bindir = Path(td) / "another_bindir"
            missing_mock = make_mock_tool(
                bindir, "gnome-extensions",
                "echo 'Extension \"gaze@gundulabs.com\" does not exist' >&2\nexit 1",
            )
            env["FACELOCK_MOCK_GNOME_EXTENSIONS"] = str(missing_mock)
            (root / "etc/dconf/db/gdm.d/99-gaze").unlink()
            res2 = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/gnome_extension.py"), "enable"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)
            data2 = json.loads(res2.stdout)
            self.assertEqual(data2["activation_status"], "pending_shell_restart")
            self.assertTrue(data2["warnings"])

            # A real hook error must fail closed.
            err_mock = make_mock_tool(bindir, "gnome-extensions", "echo 'permission denied' >&2\nexit 1")
            env["FACELOCK_MOCK_GNOME_EXTENSIONS"] = str(err_mock)
            (root / "etc/dconf/db/gdm.d/99-gaze").unlink()
            res3 = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/gnome_extension.py"), "enable"],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(res3.returncode, 0)
            self.assertEqual(json.loads(res3.stdout)["status"], "partial")

    def test_gdm_extension_gdm_disable_user_extensions_blocks(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._env(td, gdm_disable_user_extensions="true")
            root = Path(env["FACELOCK_ROOT"])
            res = subprocess.run(
                [str(PROJECT_DIR / "install.sh")],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("gdm_user_extensions_disabled", res.stderr)
            self.assertFalse((root / "etc/dconf/db/gdm.d/99-gaze").exists())
            self.assertFalse((root / "etc/pam.d/gdm-face").exists())

    def test_gdm_dry_run_no_files_and_no_hooks(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._env(td)
            root = Path(env["FACELOCK_ROOT"])
            log = Path(env["FACELOCK_MOCK_LOG"])
            res = subprocess.run(
                [str(PROJECT_DIR / "install.sh"), "--dry-run"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse((root / "etc/pam.d/gdm-face").exists())
            self.assertFalse((root / "etc/dconf/db/gdm.d/99-gaze").exists())
            self.assertEqual(log.read_text(encoding="utf-8"), "")
            self.assertFalse((Path(env["FACELOCK_STATE_DIR"]) / "manifest.json").exists())

    def test_gdm_atomic_write_preserves_metadata_and_records_manifest(self):
        sys.path.insert(0, str(PROJECT_DIR / "integrations/gdm"))
        import gdm_pam  # noqa: E402

        with tempfile.TemporaryDirectory() as td:
            env = self._env(td)
            root = Path(env["FACELOCK_ROOT"])
            gdm_face = root / "etc/pam.d/gdm-face"
            old = gdm_pam.generate_gdm_face_pam("arch")
            gdm_face.write_text(old, encoding="utf-8")
            gdm_face.chmod(0o640)
            manifest = Path(env["FACELOCK_STATE_DIR"]) / "manifest.json"
            manifest.write_text(json.dumps({
                "version": 1,
                "files": [{
                    "service": "gdm", "action": "created",
                    "original_path": str(gdm_face), "backup_path": "",
                    "original_sha256": "", "managed_sha256": gdm_pam._sha256(old),
                    "timestamp": "20260101T000000",
                }],
            }), encoding="utf-8")

            res = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/gdm_pam.py"), "install",
                 "--distro-family", "arch", "--no-keyring", "--pam-dir", str(root / "etc/pam.d")],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(json.loads(res.stdout)["status"], "updated")
            self.assertEqual(stat.S_IMODE(gdm_face.stat().st_mode), 0o640)
            data = json.loads(manifest.read_text(encoding="utf-8"))
            entry = data["files"][0]
            self.assertTrue(Path(entry["backup_path"]).is_file())
            self.assertEqual(Path(entry["backup_path"]).read_text(encoding="utf-8"), old)
            self.assertEqual(list(gdm_face.parent.glob(".*facelock*")), [])

    def test_gdm_opensuse_pam_config_fail_closed_and_safe_path(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._env(td, os_id="opensuse-tumbleweed", os_like="opensuse suse")
            root = Path(env["FACELOCK_ROOT"])
            res = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/adapter.sh")],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("failing closed", res.stderr)
            self.assertFalse((root / "etc/pam.d/gdm-face").exists())

        with tempfile.TemporaryDirectory() as td:
            env = self._env(td, os_id="opensuse-tumbleweed", os_like="opensuse suse", with_pam_config=True)
            root = Path(env["FACELOCK_ROOT"])
            common_auth = root / "etc/pam.d/common-auth"
            common_auth.write_text("# pam-config managed\nauth sufficient pam_unix.so\n", encoding="utf-8")
            common_auth_orig = common_auth.read_text(encoding="utf-8")
            res = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/adapter.sh")],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            face = (root / "etc/pam.d/gdm-face").read_text(encoding="utf-8")
            self.assertIn("auth        include      postlogin-auth", face)
            self.assertIn("account     substack     common-account", face)
            self.assertEqual(common_auth.read_text(encoding="utf-8"), common_auth_orig)
            self.assertNotIn("pam-config update", Path(env["FACELOCK_MOCK_LOG"]).read_text(encoding="utf-8"))
            val = json.loads(subprocess.check_output(
                [str(PROJECT_DIR / "integrations/gdm/gdm_pam.py"), "validate", str(root / "etc/pam.d/gdm-face")],
                env=env, text=True,
            ))
            self.assertTrue(val["valid"], val["issues"])

    def test_gdm_shared_stacks_untouched_all_distros(self):
        cases = [
            ("cachyos", "arch", {}),
            ("fedora", "", {"with_authselect": True}),
            ("debian", "", {"with_pam_auth_update": True}),
            ("opensuse-tumbleweed", "opensuse suse", {"with_pam_config": True}),
        ]
        for os_id, os_like, extra in cases:
            with self.subTest(os_id=os_id), tempfile.TemporaryDirectory() as td:
                env = self._env(td, os_id=os_id, os_like=os_like, **extra)
                root = Path(env["FACELOCK_ROOT"])
                shared = {}
                for name, content in [
                    ("common-auth", "# common-auth managed\nauth sufficient pam_unix.so\n"),
                    ("system-auth", "# pambase managed\nauth required pam_unix.so\n"),
                    ("password-auth", "# authselect managed\nauth required pam_unix.so\n"),
                ]:
                    path = root / "etc/pam.d" / name
                    path.write_text(content, encoding="utf-8")
                    shared[name] = content
                protected = ["gdm-password", "gdm-fingerprint"]
                before = {n: (root / "etc/pam.d" / n).read_bytes() for n in protected}

                res = subprocess.run(
                    [str(PROJECT_DIR / "integrations/gdm/adapter.sh")],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                for name, content in shared.items():
                    self.assertEqual((root / "etc/pam.d" / name).read_text(encoding="utf-8"), content)
                for name, data in before.items():
                    self.assertEqual((root / "etc/pam.d" / name).read_bytes(), data)

    def test_gdm_repeated_install_uninstall_cycles(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._env(td)
            root = Path(env["FACELOCK_ROOT"])
            gdm_face = root / "etc/pam.d/gdm-face"
            dconf_file = root / "etc/dconf/db/gdm.d/99-gaze"
            pw = (root / "etc/pam.d/gdm-password").read_bytes()
            fp = (root / "etc/pam.d/gdm-fingerprint").read_bytes()
            manifest = Path(env["FACELOCK_STATE_DIR"]) / "manifest.json"

            for cycle in range(3):
                with self.subTest(cycle=cycle):
                    res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertTrue(gdm_face.is_file())
                    self.assertTrue(dconf_file.is_file())
                    res = subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env, capture_output=True, text=True)
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertFalse(gdm_face.exists())
                    self.assertFalse(dconf_file.exists())
                    self.assertEqual((root / "etc/pam.d/gdm-password").read_bytes(), pw)
                    self.assertEqual((root / "etc/pam.d/gdm-fingerprint").read_bytes(), fp)
                    self.assertFalse(manifest.exists())

    def test_gdm_uninstall_strips_unsafe_external_edits(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._env(td)
            root = Path(env["FACELOCK_ROOT"])
            gdm_face = root / "etc/pam.d/gdm-face"
            manifest = Path(env["FACELOCK_STATE_DIR"]) / "manifest.json"
            subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, check=True, capture_output=True)
            original = gdm_face.read_text(encoding="utf-8")
            gdm_face.write_text(original + "# custom edit\n", encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            remaining = gdm_face.read_text(encoding="utf-8")
            self.assertIn("# custom edit", remaining)
            self.assertNotIn("pam_gaze.so", remaining)
            self.assertNotIn("pam_faillock.so", remaining)
            self.assertTrue(manifest.is_file())

            res2 = subprocess.run([str(PROJECT_DIR / "uninstall.sh"), "--force"], env=env, capture_output=True, text=True)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertFalse(gdm_face.exists())
            self.assertFalse(manifest.exists())

    def test_gdm_adapter_uninstall_cleans_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._env(td)
            root = Path(env["FACELOCK_ROOT"])
            gdm_face = root / "etc/pam.d/gdm-face"
            dconf_file = root / "etc/dconf/db/gdm.d/99-gaze"
            manifest = Path(env["FACELOCK_STATE_DIR"]) / "manifest.json"
            subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, check=True, capture_output=True)
            self.assertTrue(manifest.is_file())

            res = subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/adapter.sh"), "--uninstall"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(gdm_face.exists())
            self.assertFalse(dconf_file.exists())
            self.assertFalse(manifest.exists())

    def test_gdm_install_force_replaces_invalid_file_only_with_backup(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._env(td)
            root = Path(env["FACELOCK_ROOT"])
            gdm_face = root / "etc/pam.d/gdm-face"
            unsafe = "#%PAM-1.0\nauth optional pam_permit.so\naccount include system-auth\nsession include system-local-login\n"
            gdm_face.write_text(unsafe, encoding="utf-8")
            manifest = Path(env["FACELOCK_STATE_DIR"]) / "manifest.json"

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual(gdm_face.read_text(encoding="utf-8"), unsafe)

            res2 = subprocess.run(
                [str(PROJECT_DIR / "install.sh"), "--force"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)
            sys.path.insert(0, str(PROJECT_DIR / "integrations/gdm"))
            import gdm_pam  # noqa: E402
            val = gdm_pam.validate_gdm_face_content(gdm_face.read_text(encoding="utf-8"))
            self.assertTrue(val["valid"], val["issues"])
            data = json.loads(manifest.read_text(encoding="utf-8"))
            face_entries = [e for e in data["files"] if e["original_path"] == str(gdm_face)]
            self.assertEqual(len(face_entries), 1)
            bak = Path(face_entries[0]["backup_path"])
            self.assertEqual(bak.read_text(encoding="utf-8"), unsafe)

            # Symlink refusal still applies with --force.
            gdm_face.unlink()
            decoy = Path(td) / "decoy"
            decoy.write_text("untouched\n", encoding="utf-8")
            gdm_face.symlink_to(decoy)
            res3 = subprocess.run(
                [str(PROJECT_DIR / "install.sh"), "--force"],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(res3.returncode, 0)
            self.assertEqual(decoy.read_text(encoding="utf-8"), "untouched\n")
            self.assertTrue(gdm_face.is_symlink())

    def test_gdm_interrupted_install_recoverable_by_uninstall(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._env(td)
            root = Path(env["FACELOCK_ROOT"])
            gdm_face = root / "etc/pam.d/gdm-face"
            dconf_file = root / "etc/dconf/db/gdm.d/99-gaze"
            manifest = Path(env["FACELOCK_STATE_DIR"]) / "manifest.json"
            # Simulate crash right after first atomic write, before GDM dconf step.
            subprocess.run(
                [str(PROJECT_DIR / "integrations/gdm/gdm_pam.py"), "install",
                 "--distro-family", "arch", "--pam-dir", str(root / "etc/pam.d")],
                env=env, check=True, capture_output=True,
            )
            self.assertTrue(manifest.is_file())
            self.assertEqual(len(json.loads(manifest.read_text())["files"]), 1)
            self.assertFalse(dconf_file.exists())

            res = subprocess.run([str(PROJECT_DIR / "uninstall.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(gdm_face.exists())
            self.assertFalse(manifest.exists())


class TestGazeFirstInstallation(unittest.TestCase):
    """Mocked tests proving Gaze >= 0.7.0 installation/verification is the first
    installation operation, dry-run is non-mutating, and no live PAM is touched.
    """

    @staticmethod
    def _install_gaze_installer_mock(env: dict[str, str]) -> Path:
        """Create an executable stand-in for scripts/install-gaze.sh's mock hook.

        It logs its invocation and the PAM state at the exact moment it runs,
        then populates the mocked Gaze binary, pam_gaze.so and (only when absent)
        a default Gaze config. Failures and config clobbering are opt-in for
        negative-path tests.
        """
        tmp = Path(env["FACELOCK_ROOT"]).parent
        mock = tmp / "mock_gaze_installer"
        body = r"""#!/usr/bin/env bash
set -euo pipefail
log() { if [[ -n "${FACELOCK_MOCK_LOG:-}" ]]; then printf '%s\n' "$*" >>"$FACELOCK_MOCK_LOG"; fi; }
log "gaze-installer $*"
pam_file="${FACELOCK_ROOT}/etc/pam.d/greetd"
if [[ -f "$pam_file" ]] && grep -q "pam_gaze.so" "$pam_file"; then
    log "gaze-installer: pam_gaze_present_before_install=true"
else
    log "gaze-installer: pam_gaze_present_before_install=false"
fi
face_file="${FACELOCK_ROOT}/etc/pam.d/gdm-face"
if [[ -f "$face_file" ]]; then
    log "gaze-installer: gdm_face_present_before_install=true"
else
    log "gaze-installer: gdm_face_present_before_install=false"
fi
if [[ "${FACELOCK_MOCK_GAZE_INSTALL_FAIL:-0}" == "1" ]]; then
    log "gaze-installer: failed"
    exit 1
fi
mkdir -p "${FACELOCK_ROOT}/usr/lib/security" "${FACELOCK_ROOT}/etc/gaze"
echo ELF >"${FACELOCK_ROOT}/usr/lib/security/pam_gaze.so"
cat >"${FACELOCK_MOCK_GAZE_BIN}" <<'GAZE_EOF'
#!/usr/bin/env bash
if [[ "$1" == "--version" ]]; then echo "gaze __GAZE_VERSION__"; exit 0; fi
if [[ "$1" == "list-faces" ]]; then echo "__GAZE_FACES__"; exit 0; fi
GAZE_EOF
chmod 755 "${FACELOCK_MOCK_GAZE_BIN}"
cfg="${FACELOCK_ROOT}/etc/gaze/config.toml"
if [[ "${FACELOCK_MOCK_GAZE_DELETE_CONFIG:-0}" == "1" ]]; then
    rm -f "$cfg"
elif [[ "${FACELOCK_MOCK_GAZE_REPLACE_CONFIG:-0}" == "1" ]]; then
    # Replace with the opposite file type while keeping the exact same bytes.
    if [[ -L "$cfg" ]]; then
        cp -L -- "$cfg" "${cfg}.new"
        rm -f "$cfg"
        mv -- "${cfg}.new" "$cfg"
    elif [[ -f "$cfg" ]]; then
        mv -- "$cfg" "${cfg}.bytes"
        ln -s "${cfg}.bytes" "$cfg"
    fi
elif [[ "${FACELOCK_MOCK_GAZE_CLOBBER_CONFIG:-0}" == "1" ]]; then
    printf '[cameras]\nir = "/dev/video2"\n[liveness]\nenabled = true\n' >"$cfg"
elif [[ ! -e "$cfg" && "${FACELOCK_MOCK_GAZE_NO_CREATE_CONFIG:-0}" != "1" ]]; then
    printf '[cameras]\nir = "/dev/video2"\n[liveness]\nenabled = %s\n' "${FACELOCK_MOCK_GAZE_LIVENESS:-true}" >"$cfg"
fi
log "gaze-installer: done"
"""
        body = body.replace("__GAZE_VERSION__", env.get("FACELOCK_MOCK_GAZE_INSTALL_VERSION", "0.7.0"))
        body = body.replace("__GAZE_FACES__", env.get("FACELOCK_MOCK_GAZE_FACES", "default"))
        mock.write_text(body, encoding="utf-8")
        mock.chmod(0o755)
        env["FACELOCK_MOCK_GAZE_INSTALLER"] = str(mock)
        return mock

    def test_installer_step_order_gaze_before_hardware_dm_and_adapter(self):
        text = (PROJECT_DIR / "install.sh").read_text(encoding="utf-8")
        gaze_call = text.index('bash "${PROJECT_DIR}/scripts/install-gaze.sh"')
        hw_call = text.index('"${PROJECT_DIR}/scripts/detect-hardware.sh"')
        dm_call = text.index('"${PROJECT_DIR}/scripts/detect-display-manager.sh"')
        adapter_call = text.index('bash "$ADAPTER"')
        self.assertLess(gaze_call, hw_call)
        self.assertLess(gaze_call, dm_call)
        self.assertLess(gaze_call, adapter_call)
        self.assertLess(hw_call, adapter_call)
        self.assertLess(dm_call, adapter_call)
        # Rollback must not be armed until after Gaze verification and integration start.
        self.assertLess(gaze_call, text.index('ROLLBACK_ARMED="true"'))

    def test_gaze_installed_before_greetd_integration(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=False)
            log = Path(td) / "mock_log.txt"
            env["FACELOCK_MOCK_LOG"] = str(log)
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            pam_file = root / "etc/pam.d/greetd"
            before = pam_file.read_text(encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            lines = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], "gaze-installer --yes --no-pam")
            self.assertIn("gaze-installer: pam_gaze_present_before_install=false", lines)
            self.assertIn("gaze-installer: gdm_face_present_before_install=false", lines)
            self.assertIn("gaze-installer: done", lines)
            self.assertTrue((root / "usr/lib/security/pam_gaze.so").is_file())
            self.assertIn("pam_gaze.so", pam_file.read_text(encoding="utf-8"))
            self.assertNotEqual(pam_file.read_text(encoding="utf-8"), before)
            self.assertIn("Completed operations:", res.stdout)
            self.assertIn("Installed/upgraded Gaze via official installer", res.stdout)
            self.assertIn("Manual Gaze setup required", res.stdout)

    def test_gaze_installed_before_gdm_integration(self):
        with tempfile.TemporaryDirectory() as td:
            env = TestGdmArchitecture()._gdm_env(td, os_id="cachyos", os_like="arch")
            root = Path(env["FACELOCK_ROOT"])
            # Simulate missing Gaze while keeping all GDM/GNOME mocks intact.
            Path(env["FACELOCK_MOCK_GAZE_BIN"]).unlink()
            (root / "usr/lib/security/pam_gaze.so").unlink()
            log = Path(env["FACELOCK_MOCK_LOG"])
            self._install_gaze_installer_mock(env)
            gdm_pw = root / "etc/pam.d/gdm-password"
            pw_before = gdm_pw.read_bytes()

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            lines = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], "gaze-installer --yes --no-pam")
            self.assertIn("gaze-installer: pam_gaze_present_before_install=false", lines)
            self.assertIn("gaze-installer: gdm_face_present_before_install=false", lines)
            self.assertIn("gaze-installer: done", lines)
            self.assertGreater(lines.index("dconf update"), lines.index("gaze-installer: done"))
            self.assertTrue((root / "etc/pam.d/gdm-face").is_file())
            self.assertTrue((root / "etc/dconf/db/gdm.d/99-gaze").is_file())
            self.assertEqual(gdm_pw.read_bytes(), pw_before)

    def test_gaze_install_failure_stops_before_facelock_integration(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=False)
            log = Path(td) / "mock_log.txt"
            env["FACELOCK_MOCK_LOG"] = str(log)
            env["FACELOCK_MOCK_GAZE_INSTALL_FAIL"] = "1"
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            pam_file = root / "etc/pam.d/greetd"
            before = pam_file.read_text(encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Official Gaze installation failed", res.stderr)
            self.assertIn("FaceLock integration was NOT started", res.stderr)
            self.assertFalse((root / "usr/lib/security/pam_gaze.so").exists())
            self.assertEqual(pam_file.read_text(encoding="utf-8"), before)
            self.assertIn("Completed operations:", res.stdout)
            self.assertIn("Manual Gaze setup required", res.stdout)

    def test_outdated_gaze_below_0_7_0_is_upgraded_before_integration(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=True)
            gaze_bin = Path(env["FACELOCK_MOCK_GAZE_BIN"])
            gaze_bin.write_text(
                "#!/usr/bin/env bash\n"
                'if [[ "$1" == "--version" ]]; then echo "gaze 0.6.9"; exit 0; fi\n'
                'if [[ "$1" == "list-faces" ]]; then echo "default"; exit 0; fi\n',
                encoding="utf-8",
            )
            gaze_bin.chmod(0o755)
            log = Path(td) / "mock_log.txt"
            env["FACELOCK_MOCK_LOG"] = str(log)
            env["FACELOCK_MOCK_GAZE_INSTALL_VERSION"] = "0.7.0"
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            pam_file = root / "etc/pam.d/greetd"
            before = pam_file.read_text(encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("Gaze is missing or below 0.7.0 (found=0.6.9)", res.stdout)
            lines = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], "gaze-installer --yes --no-pam")
            self.assertIn("gaze-installer: pam_gaze_present_before_install=false", lines)
            self.assertIn("gaze-installer: done", lines)
            self.assertIn("Installed/upgraded Gaze via official installer", res.stdout)
            self.assertIn("Verified Gaze 0.7.0", res.stdout)
            self.assertNotEqual(pam_file.read_text(encoding="utf-8"), before)
            self.assertIn("pam_gaze.so", pam_file.read_text(encoding="utf-8"))

    def test_gaze_version_verification_failure_stops_before_integration(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=False)
            env["FACELOCK_MOCK_LOG"] = str(Path(td) / "mock_log.txt")
            env["FACELOCK_MOCK_GAZE_INSTALL_VERSION"] = "0.6.9"
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            pam_file = root / "etc/pam.d/greetd"
            before = pam_file.read_text(encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Gaze >= 0.7.0 verification failed", res.stderr)
            self.assertEqual(pam_file.read_text(encoding="utf-8"), before)

    def test_dry_run_and_check_do_not_install_gaze_or_modify_host(self):
        for flag in ("--dry-run", "--check"):
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as td:
                env = make_mock_root(Path(td), with_gaze=False)
                log = Path(td) / "mock_log.txt"
                env["FACELOCK_MOCK_LOG"] = str(log)
                self._install_gaze_installer_mock(env)
                root = Path(env["FACELOCK_ROOT"])
                pam_file = root / "etc/pam.d/greetd"
                cfg_file = root / "etc/gaze/config.toml"
                cfg_before = cfg_file.read_bytes()
                host_snapshot = {p.name: p.read_bytes() for p in Path("/etc/pam.d").iterdir() if p.is_file()}
                host_gaze_cfg = Path("/etc/gaze/config.toml")
                host_gaze_before = host_gaze_cfg.read_bytes() if host_gaze_cfg.is_file() else None

                res = subprocess.run([str(PROJECT_DIR / "install.sh"), flag], env=env, capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("Would install Gaze >= 0.7.0", res.stdout)
                self.assertFalse(log.exists())
                self.assertFalse((root / "usr/lib/security/pam_gaze.so").exists())
                self.assertFalse((root / "var/lib/facelock/manifest.json").exists())
                self.assertEqual(
                    host_gaze_cfg.read_bytes() if host_gaze_cfg.is_file() else None,
                    host_gaze_before,
                )
                self.assertEqual(pam_file.read_text(encoding="utf-8"), "#%PAM-1.0\n\n"
                                 "auth       required     pam_securetty.so\n"
                                 "auth       requisite    pam_nologin.so\n"
                                 "auth       sufficient   pam_fprintd.so max-tries=1 timeout=10\n"
                                 "auth       include      system-local-login\n"
                                 "account    include      system-local-login\n"
                                 "session    include      system-local-login\n")
                self.assertEqual(cfg_file.read_bytes(), cfg_before)
                self.assertEqual({p.name: p.read_bytes() for p in Path("/etc/pam.d").iterdir() if p.is_file()}, host_snapshot)

    def test_existing_gaze_config_never_overwritten_and_manual_setup_reported(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=False)
            env["FACELOCK_MOCK_LOG"] = str(Path(td) / "mock_log.txt")
            env["FACELOCK_MOCK_GAZE_FACES"] = ""
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            cfg = root / "etc/gaze/config.toml"
            custom_cfg = '[cameras]\nir = "/dev/video3"\n[liveness]\nenabled = true\n# operator custom\n'
            cfg.write_text(custom_cfg, encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(cfg.read_text(encoding="utf-8"), custom_cfg)
            self.assertIn("pam_gaze.so", (root / "etc/pam.d/greetd").read_text(encoding="utf-8"))
            self.assertIn("Manual Gaze setup required", res.stdout)
            self.assertIn("Enroll your face", res.stdout)

    def test_gaze_installer_clobbering_existing_config_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=False)
            env["FACELOCK_MOCK_LOG"] = str(Path(td) / "mock_log.txt")
            env["FACELOCK_MOCK_GAZE_CLOBBER_CONFIG"] = "1"
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            cfg = root / "etc/gaze/config.toml"
            custom_cfg = '[cameras]\nir = "/dev/video3"\n[liveness]\nenabled = false\n# operator custom\n'
            cfg.write_text(custom_cfg, encoding="utf-8")
            pam_file = root / "etc/pam.d/greetd"
            before = pam_file.read_text(encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Existing Gaze configuration", res.stderr)
            self.assertIn("changed during Gaze installation", res.stderr)
            self.assertEqual(pam_file.read_text(encoding="utf-8"), before)

    def test_manual_liveness_setup_reported_without_modifying_config(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=False)
            env["FACELOCK_MOCK_LOG"] = str(Path(td) / "mock_log.txt")
            env["FACELOCK_MOCK_GAZE_LIVENESS"] = "false"
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            cfg = root / "etc/gaze/config.toml"
            cfg.write_text('[cameras]\nir = "/dev/video2"\n[liveness]\nenabled = false\n', encoding="utf-8")
            before = cfg.read_text(encoding="utf-8")
            pam_file = root / "etc/pam.d/greetd"
            pam_before = pam_file.read_text(encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Gaze liveness check failed", res.stderr)
            self.assertIn("Enable liveness", res.stdout)
            self.assertEqual(cfg.read_text(encoding="utf-8"), before)
            self.assertEqual(pam_file.read_text(encoding="utf-8"), pam_before)

    def test_existing_compatible_gaze_is_not_downgraded_or_reinstalled(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=True)
            gaze_bin = Path(env["FACELOCK_MOCK_GAZE_BIN"])
            gaze_bin.write_text(
                "#!/usr/bin/env bash\n"
                'if [[ "$1" == "--version" ]]; then echo "gaze 0.9.0"; exit 0; fi\n'
                'if [[ "$1" == "list-faces" ]]; then echo "default"; exit 0; fi\n',
                encoding="utf-8",
            )
            gaze_bin.chmod(0o755)
            log = Path(td) / "mock_log.txt"
            env["FACELOCK_MOCK_LOG"] = str(log)
            env["FACELOCK_MOCK_GAZE_INSTALL_VERSION"] = "0.7.0"
            self._install_gaze_installer_mock(env)

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(log.exists())
            self.assertIn("Detected existing compatible Gaze 0.9.0", res.stdout)
            self.assertIn("pam_gaze.so", (Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd").read_text(encoding="utf-8"))

    def test_gaze_config_creation_during_install_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=False)
            env["FACELOCK_MOCK_LOG"] = str(Path(td) / "mock_log.txt")
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            cfg = root / "etc/gaze/config.toml"
            cfg.unlink()  # no Gaze configuration existed before installation
            pam_file = root / "etc/pam.d/greetd"
            before = pam_file.read_text(encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Gaze configuration", res.stderr)
            self.assertIn("was created during Gaze installation", res.stderr)
            self.assertEqual(pam_file.read_text(encoding="utf-8"), before)

    def test_gaze_config_deletion_during_install_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=False)
            env["FACELOCK_MOCK_LOG"] = str(Path(td) / "mock_log.txt")
            env["FACELOCK_MOCK_GAZE_DELETE_CONFIG"] = "1"
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            cfg = root / "etc/gaze/config.toml"
            original = cfg.read_bytes()
            pam_file = root / "etc/pam.d/greetd"
            before = pam_file.read_text(encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("was deleted during Gaze installation", res.stderr)
            self.assertFalse(cfg.exists())
            self.assertEqual(pam_file.read_text(encoding="utf-8"), before)
            self.assertNotEqual(original, b"")

    def test_gaze_config_replacement_with_identical_bytes_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=False)
            env["FACELOCK_MOCK_LOG"] = str(Path(td) / "mock_log.txt")
            env["FACELOCK_MOCK_GAZE_REPLACE_CONFIG"] = "1"
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            cfg = root / "etc/gaze/config.toml"
            cfg.write_text('[cameras]\nir = "/dev/video2"\n[liveness]\nenabled = true\n', encoding="utf-8")
            original_bytes = cfg.read_bytes()
            pam_file = root / "etc/pam.d/greetd"
            before = pam_file.read_text(encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("was replaced during Gaze installation", res.stderr)
            self.assertTrue(cfg.is_symlink())  # bytes identical, file type changed
            self.assertEqual(cfg.read_bytes(), original_bytes)
            self.assertEqual(pam_file.read_text(encoding="utf-8"), before)

    def test_gaze_config_symlink_preserved_and_target_swap_detected(self):
        with tempfile.TemporaryDirectory() as td:
            # A symlinked config with identical bytes must be preserved verbatim.
            env = make_mock_root(Path(td), with_gaze=False)
            env["FACELOCK_MOCK_LOG"] = str(Path(td) / "mock_log.txt")
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            cfg = root / "etc/gaze/config.toml"
            real_cfg = root / "etc/gaze/real-config.toml"
            content = '[cameras]\nir = "/dev/video3"\n[liveness]\nenabled = true\n# custom\n'
            real_cfg.write_text(content, encoding="utf-8")
            cfg.unlink()
            cfg.symlink_to(real_cfg)

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(cfg.is_symlink())
            self.assertEqual(cfg.read_bytes(), content.encode("utf-8"))
            self.assertEqual((root / "etc/pam.d/greetd").read_text(encoding="utf-8").count("pam_gaze.so"), 1)

        with tempfile.TemporaryDirectory() as td:
            # Swapping the symlink target to another file with identical bytes fails.
            env = make_mock_root(Path(td), with_gaze=False)
            env["FACELOCK_MOCK_LOG"] = str(Path(td) / "mock_log.txt")
            self._install_gaze_installer_mock(env)
            root = Path(env["FACELOCK_ROOT"])
            cfg = root / "etc/gaze/config.toml"
            first = root / "etc/gaze/first.toml"
            second = root / "etc/gaze/second.toml"
            content = '[cameras]\nir = "/dev/video2"\n[liveness]\nenabled = true\n'
            first.write_text(content, encoding="utf-8")
            second.write_text(content, encoding="utf-8")
            cfg.unlink()
            cfg.symlink_to(first)
            pam_file = root / "etc/pam.d/greetd"
            before = pam_file.read_text(encoding="utf-8")

            swap = Path(td) / "swap_target"
            swap.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "\"${FACELOCK_MOCK_GAZE_INSTALLER_ORIG}\" \"$@\"\n"
                "ln -sfn \"${FACELOCK_ROOT}/etc/gaze/second.toml\" \"${FACELOCK_ROOT}/etc/gaze/config.toml\"\n",
                encoding="utf-8",
            )
            swap.chmod(0o755)
            env["FACELOCK_MOCK_GAZE_INSTALLER_ORIG"] = env["FACELOCK_MOCK_GAZE_INSTALLER"]
            env["FACELOCK_MOCK_GAZE_INSTALLER"] = str(swap)

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("was replaced during Gaze installation", res.stderr)
            self.assertEqual(cfg.readlink(), second)
            self.assertEqual(pam_file.read_text(encoding="utf-8"), before)

    def test_outdated_gaze_upgrade_without_version_bump_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=True)
            gaze_bin = Path(env["FACELOCK_MOCK_GAZE_BIN"])
            gaze_bin.write_text(
                "#!/usr/bin/env bash\n"
                'if [[ "$1" == "--version" ]]; then echo "gaze 0.6.9"; exit 0; fi\n'
                'if [[ "$1" == "list-faces" ]]; then echo "default"; exit 0; fi\n',
                encoding="utf-8",
            )
            gaze_bin.chmod(0o755)
            env["FACELOCK_MOCK_LOG"] = str(Path(td) / "mock_log.txt")
            env["FACELOCK_MOCK_GAZE_INSTALL_VERSION"] = "0.6.9"  # upgrade did not reach 0.7.0
            self._install_gaze_installer_mock(env)
            pam_file = Path(env["FACELOCK_ROOT"]) / "etc/pam.d/greetd"
            before = pam_file.read_text(encoding="utf-8")

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Gaze >= 0.7.0 verification failed (found=0.6.9)", res.stderr)
            self.assertEqual(pam_file.read_text(encoding="utf-8"), before)

    def test_rollback_after_integration_failure_preserves_gaze_files(self):
        with tempfile.TemporaryDirectory() as td:
            env = TestGdmArchitecture()._gdm_env(td, os_id="cachyos", os_like="arch")
            root = Path(env["FACELOCK_ROOT"])
            Path(env["FACELOCK_MOCK_GAZE_BIN"]).unlink()
            (root / "usr/lib/security/pam_gaze.so").unlink()
            env["FACELOCK_MOCK_LOG"] = str(Path(td) / "mock_log.txt")
            self._install_gaze_installer_mock(env)
            cfg = root / "etc/gaze/config.toml"
            custom_cfg = '[cameras]\nir = "/dev/video3"\n[liveness]\nenabled = true\n# operator custom\n'
            cfg.write_text(custom_cfg, encoding="utf-8")
            cfg_bytes = cfg.read_bytes()
            gdm_pw = root / "etc/pam.d/gdm-password"
            pw_before = gdm_pw.read_bytes()

            fail_dconf = Path(td) / "fail_dconf"
            fail_dconf.write_text("#!/usr/bin/env bash\necho 'dconf db error' >&2\nexit 1\n", encoding="utf-8")
            fail_dconf.chmod(0o755)
            env["FACELOCK_MOCK_DCONF"] = str(fail_dconf)

            res = subprocess.run([str(PROJECT_DIR / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("dconf_update_failed", res.stderr)
            # FaceLock-managed GDM files are rolled back...
            self.assertFalse((root / "etc/pam.d/gdm-face").exists())
            self.assertFalse((root / "etc/dconf/db/gdm.d/99-gaze").exists())
            self.assertEqual(gdm_pw.read_bytes(), pw_before)
            # ...while Gaze's config, module, and binary remain untouched.
            self.assertEqual(cfg.read_bytes(), cfg_bytes)
            self.assertTrue((root / "usr/lib/security/pam_gaze.so").is_file())
            self.assertTrue(Path(env["FACELOCK_MOCK_GAZE_BIN"]).is_file())


class TestGazeInstallerWrapper(unittest.TestCase):
    """Exercise scripts/install-gaze.sh execution requirements without network
    access or live system changes, using a local file:// installer stand-in.
    """

    @staticmethod
    def _installer_mock(path: Path, fail_code: int = 0) -> Path:
        path.write_text(
            "#!/usr/bin/env bash\n"
            'printf "official-installer %s\\n" "$*" >>"${FAKE_GAZE_LOG}"\n'
            'printf "official-installer-uid %s\\n" "$(id -u)" >>"${FAKE_GAZE_LOG}"\n'
            "for k in HOME USER LOGNAME SUDO_USER XDG_RUNTIME_DIR DISPLAY "
            "DBUS_SESSION_BUS_ADDRESS XDG_CURRENT_DESKTOP TERM SUDO_ASKPASS "
            "FACELOCK_GAZE_INSTALLER_URL; do\n"
            '    printf "official-installer-env %s=%s\\n" "$k" "${!k:-<unset>}" >>"${FAKE_GAZE_LOG}"\n'
            "done\n"
            + (f"exit {fail_code}\n" if fail_code else ""),
            encoding="utf-8",
        )
        path.chmod(0o755)
        return path

    @staticmethod
    def _piped_installer_mock(path: Path, fail_code: int = 0) -> Path:
        """POSIX sh stand-in for the official installer, used when the
        installer is piped into `sh -s` rather than executed directly.
        """
        body = (
            "#!/bin/sh\n"
            'printf "official-installer %s\\n" "$*" >>"${FAKE_GAZE_LOG}"\n'
            'printf "official-installer-uid %s\\n" "$(id -u)" >>"${FAKE_GAZE_LOG}"\n'
            "for k in HOME USER LOGNAME SUDO_USER XDG_RUNTIME_DIR DISPLAY "
            "DBUS_SESSION_BUS_ADDRESS XDG_CURRENT_DESKTOP TERM SUDO_ASKPASS "
            "FACELOCK_GAZE_INSTALLER_URL; do\n"
            '    if value="$(printenv "$k")"; then\n'
            '        printf "official-installer-env %s=%s\\n" "$k" "$value" >>"${FAKE_GAZE_LOG}"\n'
            "    else\n"
            '        printf "official-installer-env %s=<unset>\\n" "$k" >>"${FAKE_GAZE_LOG}"\n'
            "    fi\n"
            "done\n"
            + (f"exit {fail_code}\n" if fail_code else "")
        )
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
        return path

    @classmethod
    def _wrapper_env(
        cls,
        td: Path,
        os_family: str = "arch",
        sudo_user: Optional[str] = None,
        installer_script: Optional[Path] = None,
        installer_url: Optional[str] = None,
    ) -> dict[str, str]:
        td.chmod(0o777)  # allow uid-dropped fake sudo child to write logs
        bindir = td / "bin"
        bindir.mkdir(exist_ok=True)
        bindir.chmod(0o755)
        installer = installer_script or cls._installer_mock(td / "official_installer_mock")

        fake_sudo = bindir / "sudo"
        fake_sudo.write_text(
            "#!/usr/bin/env bash\n"
            'printf "sudo %s\\n" "$*" >>"${FAKE_SUDO_LOG}"\n'
            "while [[ $# -gt 0 && $1 == -* ]]; do\n"
            '    case "$1" in\n'
            '        -l) [[ "${FAKE_SUDO_NO_ACCESS:-0}" == "1" ]] && exit 1; exit 0 ;;\n'
            '        -u) shift 2 ;;\n'
            '        *) shift ;;\n'
            "    esac\n"
            "done\n"
            '[[ "${1:-}" == "--" ]] && shift\n'
            'if [[ -n "${FAKE_SUDO_DROP_UID:-}" ]]; then\n'
            '    exec setpriv --reuid="$FAKE_SUDO_DROP_UID" --regid="$FAKE_SUDO_DROP_UID" --clear-groups "$@"\n'
            "fi\n"
            'exec "$@"\n',
            encoding="utf-8",
        )
        fake_sudo.chmod(0o755)

        fake_curl = bindir / "curl"
        fake_curl.write_text(
            "#!/usr/bin/env bash\n"
            'printf "curl %s\\n" "$*" >>"${FAKE_CURL_LOG}"\n'
            'if [[ -n "${FAKE_CURL_FAIL:-}" ]]; then exit 22; fi\n'
            'if [[ "${FAKE_CURL_NO_NETWORK:-0}" == "1" ]]; then\n'
            '    cat "${FAKE_CURL_SCRIPT}"\n'
            '    exit 0\n'
            "fi\n"
            'exec /usr/bin/curl "$@"\n',
            encoding="utf-8",
        )
        fake_curl.chmod(0o755)

        env = os.environ.copy()
        env.pop("SUDO_USER", None)
        env.update(
            {
                "PATH": f"{bindir}:{env.get('PATH', '')}",
                "HOME": str(td),
                "TMPDIR": str(td),
                "TERM": "xterm-256color",
                "XDG_RUNTIME_DIR": str(td / "runtime"),
                "DISPLAY": ":7",
                "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
                "XDG_CURRENT_DESKTOP": "GNOME",
                "SUDO_ASKPASS": "/usr/bin/false",
                "FACELOCK_MOCK_OS_FAMILY": os_family,
                "FACELOCK_GAZE_INSTALLER_URL": installer_url or installer.as_uri(),
                "FAKE_GAZE_LOG": str(td / "gaze.log"),
                "FAKE_SUDO_LOG": str(td / "sudo.log"),
                "FAKE_CURL_LOG": str(td / "curl.log"),
            }
        )
        if sudo_user:
            env["SUDO_USER"] = sudo_user
        return env

    @staticmethod
    def _run_as_root(cmd: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        # --map-subids maps host uid 1000 to 0 and subuid 100000 to 100000 inside
        # the userns, so fake sudo can genuinely drop to a non-root uid.
        prefix = ["unshare", "-Ur", "--map-subids", "--"] if shutil.which("setpriv") else ["unshare", "-Ur", "--"]
        return subprocess.run(prefix + cmd, env=env, capture_output=True, text=True)

    def test_pipeline_uses_safe_argv_and_never_interpolates_url(self):
        wrapper = (PROJECT_DIR / "scripts/install-gaze.sh").read_text(encoding="utf-8")
        self.assertIn("INSTALLER_CMD='set -o pipefail; curl -fsSL -- \"$1\" | sh -s -- --yes --no-pam'", wrapper)
        self.assertNotIn("curl -fsSL '${GAZE_INSTALLER_URL}'", wrapper)
        self.assertIn('bash -c "$INSTALLER_CMD" _ "$GAZE_INSTALLER_URL"', wrapper)
        # --no-pam must never be weakened, and the wrapper must not edit PAM itself.
        self.assertIn('exec "$MOCK_INSTALLER" --yes --no-pam', wrapper)
        self.assertNotIn("/etc/pam.d", wrapper)
        for command in ("pam-auth-update", "authselect", "pam-config"):
            self.assertNotIn(command, wrapper)

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            payload = f"file:///tmp/x'; touch '{td_path}/PWNED' # $(id)"
            env = self._wrapper_env(td_path, installer_url=payload)
            piped = self._piped_installer_mock(td_path / "piped_installer_mock")
            env["FAKE_CURL_SCRIPT"] = str(piped)
            env["FAKE_CURL_NO_NETWORK"] = "1"
            res = subprocess.run([str(PROJECT_DIR / "scripts/install-gaze.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse((td_path / "PWNED").exists())
            self.assertEqual((td_path / "curl.log").read_text(encoding="utf-8").splitlines(), [f"curl -fsSL -- {payload}"])
            self.assertIn("official-installer --yes --no-pam", (td_path / "gaze.log").read_text(encoding="utf-8"))

    @unittest.skipIf(os.geteuid() == 0, "normal-user test must run as non-root")
    def test_normal_user_executes_official_installer_directly(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._wrapper_env(Path(td), os_family="arch")
            res = subprocess.run([str(PROJECT_DIR / "scripts/install-gaze.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse((Path(td) / "sudo.log").exists())
            lines = (Path(td) / "gaze.log").read_text(encoding="utf-8").splitlines()
            self.assertIn("official-installer --yes --no-pam", lines)
            self.assertIn(f"official-installer-uid {os.geteuid()}", lines)
            self.assertIn(f"official-installer-env HOME={td}", lines)
            self.assertIn(f"official-installer-env USER={os.environ.get('USER', '')}", lines)
            self.assertIn(f"official-installer-env DISPLAY=:7", lines)
            self.assertIn(f"official-installer-env XDG_CURRENT_DESKTOP=GNOME", lines)

    @unittest.skipUnless(shutil.which("unshare") and shutil.which("setpriv"), "unshare/setpriv not available")
    def test_arch_sudo_invoked_executes_official_installer_as_non_root_with_valid_env(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._wrapper_env(Path(td), os_family="arch", sudo_user="shan")
            env["FAKE_SUDO_DROP_UID"] = "100000"
            res = self._run_as_root([str(PROJECT_DIR / "scripts/install-gaze.sh")], env)
            self.assertEqual(res.returncode, 0, res.stderr)
            sudo_lines = (Path(td) / "sudo.log").read_text(encoding="utf-8").splitlines()
            self.assertEqual(sudo_lines[0], "sudo -l -U shan")
            self.assertTrue(any(line.startswith("sudo -u shan -- env -u SUDO_USER") for line in sudo_lines))
            lines = (Path(td) / "gaze.log").read_text(encoding="utf-8").splitlines()
            self.assertIn("official-installer --yes --no-pam", lines)
            self.assertIn("official-installer-uid 100000", lines)  # non-root
            self.assertIn("official-installer-env HOME=/home/shan", lines)
            self.assertIn("official-installer-env USER=shan", lines)
            self.assertIn("official-installer-env LOGNAME=shan", lines)
            self.assertIn("official-installer-env SUDO_USER=<unset>", lines)
            for expected in (
                f"official-installer-env DISPLAY=:7",
                f"official-installer-env XDG_RUNTIME_DIR={td}/runtime",
                "official-installer-env DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus",
                "official-installer-env XDG_CURRENT_DESKTOP=GNOME",
                "official-installer-env TERM=xterm-256color",
                "official-installer-env SUDO_ASKPASS=/usr/bin/false",
                f"official-installer-env FACELOCK_GAZE_INSTALLER_URL={env['FACELOCK_GAZE_INSTALLER_URL']}",
            ):
                self.assertIn(expected, lines)

    @unittest.skipUnless(shutil.which("unshare") and shutil.which("setpriv"), "unshare/setpriv not available")
    def test_non_arch_sudo_invoked_also_runs_as_invoking_user(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._wrapper_env(Path(td), os_family="debian", sudo_user="shan")
            env["FAKE_SUDO_DROP_UID"] = "100000"
            res = self._run_as_root([str(PROJECT_DIR / "scripts/install-gaze.sh")], env)
            self.assertEqual(res.returncode, 0, res.stderr)
            sudo_lines = (Path(td) / "sudo.log").read_text(encoding="utf-8").splitlines()
            self.assertIn("sudo -l -U shan", sudo_lines)
            self.assertTrue(any(line.startswith("sudo -u shan -- env -u SUDO_USER") for line in sudo_lines))
            lines = (Path(td) / "gaze.log").read_text(encoding="utf-8").splitlines()
            self.assertIn("official-installer --yes --no-pam", lines)
            self.assertIn("official-installer-uid 100000", lines)

    @unittest.skipUnless(shutil.which("unshare"), "unshare not available")
    def test_arch_direct_root_without_sudo_user_refuses_before_installer(self):
        for sudo_user in (None, "root"):
            with self.subTest(sudo_user=sudo_user), tempfile.TemporaryDirectory() as td:
                env = self._wrapper_env(Path(td), os_family="arch", sudo_user=sudo_user)
                res = self._run_as_root([str(PROJECT_DIR / "scripts/install-gaze.sh")], env)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("AUR helpers refuse to build as root", res.stderr)
                self.assertFalse((Path(td) / "gaze.log").exists())
                self.assertFalse((Path(td) / "sudo.log").exists())
                self.assertFalse((Path(td) / "curl.log").exists())

    @unittest.skipUnless(shutil.which("unshare"), "unshare not available")
    def test_sudo_invoked_without_usable_sudo_access_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._wrapper_env(Path(td), os_family="arch", sudo_user="shan")
            env["FAKE_SUDO_NO_ACCESS"] = "1"
            res = self._run_as_root([str(PROJECT_DIR / "scripts/install-gaze.sh")], env)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("no usable sudo access", res.stderr)
            self.assertFalse((Path(td) / "gaze.log").exists())
            self.assertFalse((Path(td) / "curl.log").exists())

    @unittest.skipUnless(shutil.which("unshare"), "unshare not available")
    def test_non_arch_direct_root_executes_official_installer_without_sudo(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._wrapper_env(Path(td), os_family="debian")
            res = self._run_as_root([str(PROJECT_DIR / "scripts/install-gaze.sh")], env)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse((Path(td) / "sudo.log").exists())
            self.assertIn("official-installer --yes --no-pam", (Path(td) / "gaze.log").read_text(encoding="utf-8"))

    def test_curl_failure_propagates_through_pipeline(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._wrapper_env(Path(td), installer_url=(Path(td) / "does-not-exist").as_uri())
            res = subprocess.run([str(PROJECT_DIR / "scripts/install-gaze.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse((Path(td) / "gaze.log").exists())

    def test_installer_failure_through_pipeline_propagates(self):
        with tempfile.TemporaryDirectory() as td:
            failing = self._piped_installer_mock(Path(td) / "failing_piped_installer_mock", fail_code=7)
            env = self._wrapper_env(Path(td), installer_url="https://example.invalid/install.sh")
            env["FAKE_CURL_SCRIPT"] = str(failing)
            env["FAKE_CURL_NO_NETWORK"] = "1"
            res = subprocess.run([str(PROJECT_DIR / "scripts/install-gaze.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 7)
            self.assertIn("official-installer --yes --no-pam", (Path(td) / "gaze.log").read_text(encoding="utf-8"))

    def test_official_installer_failure_propagates(self):
        with tempfile.TemporaryDirectory() as td:
            failing = self._installer_mock(Path(td) / "failing_installer_mock", fail_code=7)
            env = self._wrapper_env(Path(td), installer_script=failing)
            res = subprocess.run([str(PROJECT_DIR / "scripts/install-gaze.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 7)
            self.assertIn("official-installer --yes --no-pam", (Path(td) / "gaze.log").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
