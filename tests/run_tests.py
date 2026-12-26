#!/usr/bin/env python3
"""Automated mocked test suite for FaceLock-for-Dynabook.

All tests run against isolated temporary directories via FACELOCK_ROOT.
Real system PAM files are never modified.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

    def test_missing_gaze(self):
        with tempfile.TemporaryDirectory() as td:
            env = make_mock_root(Path(td), with_gaze=False)
            res = subprocess.run(
                [str(PROJECT_DIR / "install.sh")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Gaze >= 0.7.0 is required", res.stderr)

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
    }
    (ext_dir / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    (ext_dir / "extension.js").write_text("// mock\n", encoding="utf-8")
    return ext_dir


def make_mock_tool(bindir: Path, name: str, script_body: str) -> Path:
    bindir.mkdir(parents=True, exist_ok=True)
    tool = bindir / name
    tool.write_text("#!/usr/bin/env bash\n" + script_body + "\n", encoding="utf-8")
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

        env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
        return env

    def test_gdm_face_generation_all_families(self):
        sys.path.insert(0, str(PROJECT_DIR / "integrations/gdm"))
        import gdm_pam  # noqa: E402

        for family, expected_stack in [
            ("arch", "system-local-login"),
            ("fedora", "password-auth"),
            ("debian", "@include common-account"),
        ]:
            with self.subTest(family=family):
                content = gdm_pam.generate_gdm_face_pam(family)
                self.assertIn("pam_gaze.so", content)
                self.assertIn(expected_stack, content)
                self.assertNotIn("pam_gaze_grosshack.so", content)
                val = gdm_pam.validate_gdm_face_content(content)
                self.assertTrue(val["valid"], val["issues"])

        with self.assertRaises(ValueError):
            gdm_pam.generate_gdm_face_pam("suse")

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
                "auth       sufficient   pam_gaze.so\n"
                "account    include      system-local-login\n"
                "session    include      system-local-login\n"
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
            self.assertIn("password-auth", (root / "etc/pam.d/gdm-face").read_text(encoding="utf-8"))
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
                self.assertIn("@include common-account", (root / "etc/pam.d/gdm-face").read_text(encoding="utf-8"))
                self.assertEqual(gdm_pw.read_text(encoding="utf-8"), pw_orig)

    def test_gdm_unsupported_distro_and_gaze_version(self):
        with tempfile.TemporaryDirectory() as td:
            env = self._gdm_env(td, os_id="opensuse-tumbleweed", os_like="opensuse suse")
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
        self.assertNotIn("auth       substack     password-auth", content)
        self.assertLess(content.index("pam_gaze.so"), content.index("pam_permit.so"))
        self.assertIn("account    include      password-auth", content)
        self.assertIn("session    include      password-auth", content)

    def test_gdm_grosshack_comment_allowed_active_rejected(self):
        sys.path.insert(0, str(PROJECT_DIR / "integrations/gdm"))
        import gdm_pam  # noqa: E402

        with_comment = (
            "#%PAM-1.0\n"
            "# Replaced pam_gaze_grosshack.so with pam_gaze.so\n"
            "auth       [success=done default=ignore] pam_gaze.so\n"
            "account    include      system-local-login\n"
            "session    include      system-local-login\n"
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
