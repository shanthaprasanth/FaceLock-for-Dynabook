import os
import socket
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUTH_DIR = ROOT / "auth"
AUTHD_BIN = AUTH_DIR / "facelock-authd"

FL_PROTOCOL_MAGIC = 0x464C4B31
FL_PROTOCOL_VERSION = 1
FL_MSG_AUTH_REQUEST = 1
FL_MSG_AUTH_RESPONSE = 2

FL_RESULT_DENY = 0
FL_RESULT_ALLOW = 1

FL_REASON_BAD_REQUEST = 2
FL_REASON_INTERNAL = 15

# struct fl_auth_request:
# uint32 magic, version, message_type, uid, flags, timeout_ms,
# uint64 request_ts_ns, uint8[32] nonce, char[16] service
REQ_STRUCT = struct.Struct("<IIIIIIQ32s16s")
# struct fl_auth_response:
# uint32 magic, version, message_type, result, reason, pad_status,
# uint64 response_ts_ns, uint8[32] nonce
RES_STRUCT = struct.Struct("<IIIIIIQ32s")


def make_request(uid: int, service: str = "sudo", timeout_ms: int = 1000, ts_ns: int | None = None) -> bytes:
    nonce = os.urandom(32)
    svc = service.encode("utf-8")[:15].ljust(16, b"\x00")
    if ts_ns is None:
        ts_ns = time.monotonic_ns()
    return REQ_STRUCT.pack(
        FL_PROTOCOL_MAGIC,
        FL_PROTOCOL_VERSION,
        FL_MSG_AUTH_REQUEST,
        uid,
        0,
        timeout_ms,
        ts_ns,
        nonce,
        svc,
    )


class AuthSecurityAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        subprocess.run(["make", "-C", str(AUTH_DIR), "all"], check=True)

    def _write_base_env(self, tmp: Path, verifier_script: str, enabled: bool = True) -> tuple[Path, Path, Path]:
        cfg_dir = tmp / "etc"
        cfg_dir.mkdir(mode=0o755)
        model_dir = tmp / "models"
        model_dir.mkdir(mode=0o755)
        tpl_dir = tmp / "templates"
        tpl_dir.mkdir(mode=0o755)
        sock_dir = tmp / "run"
        sock_dir.mkdir(mode=0o755)

        for name in ("face_detection_yunet_2023mar.onnx", "face_recognition_sface_2021dec.onnx"):
            (model_dir / name).write_bytes(b"dummy-model-" + name.encode("utf-8"))
            os.chmod(model_dir / name, 0o644)

        import hashlib
        manifest = cfg_dir / "models.sha256"
        lines = []
        for name in ("face_detection_yunet_2023mar.onnx", "face_recognition_sface_2021dec.onnx"):
            digest = hashlib.sha256((model_dir / name).read_bytes()).hexdigest()
            lines.append(f"{digest}  {name}\n")
        manifest.write_text("".join(lines), encoding="utf-8")
        os.chmod(manifest, 0o644)

        uid = os.getuid()
        tpl = tpl_dir / f"{uid}.npz"
        tpl.write_bytes(b"dummy-template")
        os.chmod(tpl, 0o600)

        libexec_dir = tmp / "libexec"
        libexec_dir.mkdir(mode=0o755)
        verifier = libexec_dir / "verifier.py"
        verifier.write_text(verifier_script, encoding="utf-8")
        os.chmod(verifier, 0o755)

        sock_path = sock_dir / "authd.sock"
        conf_path = cfg_dir / "auth.conf"
        conf_path.write_text(
            f"enabled = {'true' if enabled else 'false'}\n"
            f"require_pad = true\n"
            f"timeout_ms = 1000\n"
            f"min_uid = 1000\n"
            f"socket_path = {sock_path}\n"
            f"template_dir = {tpl_dir}\n"
            f"model_dir = {model_dir}\n"
            f"manifest_path = {manifest}\n"
            f"verifier_exec = {verifier}\n",
            encoding="utf-8",
        )
        os.chmod(conf_path, 0o644)
        return conf_path, sock_path, verifier

    def _start_authd(self, conf_path: Path) -> subprocess.Popen:
        return subprocess.Popen(
            [str(AUTHD_BIN), "--config", str(conf_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _wait_socket(self, sock_path: Path, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if sock_path.exists():
                return
            time.sleep(0.02)
        self.fail(f"Socket {sock_path} did not appear")

    def test_socket_rejects_existing_file_symlink_and_writable_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            conf_path, sock_path, _ = self._write_base_env(
                tmp, "#!/usr/bin/python3\nprint('DENY NO_MATCH')\n", enabled=False
            )

            # 1. Existing regular file at socket_path must not be unlinked
            sock_path.write_text("do-not-unlink", encoding="utf-8")
            proc = self._start_authd(conf_path)
            rc = proc.wait(timeout=3)
            self.assertNotEqual(rc, 0)
            self.assertEqual(sock_path.read_text(encoding="utf-8"), "do-not-unlink")
            sock_path.unlink()

            # 2. Existing symlink at socket_path must be rejected
            target = tmp / "target_file"
            target.write_text("keep", encoding="utf-8")
            sock_path.symlink_to(target)
            proc = self._start_authd(conf_path)
            rc = proc.wait(timeout=3)
            self.assertNotEqual(rc, 0)
            self.assertTrue(sock_path.is_symlink())
            sock_path.unlink()

            # 3. Group/world-writable parent directory must be rejected
            os.chmod(sock_path.parent, 0o777)
            proc = self._start_authd(conf_path)
            rc = proc.wait(timeout=3)
            self.assertNotEqual(rc, 0)

    def test_config_rejects_symlink_and_writable_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            conf_path, _, _ = self._write_base_env(
                tmp, "#!/usr/bin/python3\nprint('DENY NO_MATCH')\n", enabled=False
            )

            # 1. Symlink config must be rejected (O_NOFOLLOW)
            sym_conf = tmp / "sym.conf"
            sym_conf.symlink_to(conf_path)
            proc = self._start_authd(sym_conf)
            self.assertNotEqual(proc.wait(timeout=3), 0)

            # 2. World-writable config must be rejected (fstat)
            os.chmod(conf_path, 0o666)
            proc = self._start_authd(conf_path)
            self.assertNotEqual(proc.wait(timeout=3), 0)

    def test_slow_client_does_not_block_legitimate_client(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            conf_path, sock_path, _ = self._write_base_env(
                tmp, "#!/usr/bin/python3\nprint('DENY NO_MATCH')\n", enabled=False
            )
            proc = self._start_authd(conf_path)
            try:
                self._wait_socket(sock_path)

                # Connect a slow client that sends 1 byte and stalls
                slow = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                slow.connect(str(sock_path))
                slow.sendall(b"\x01")

                # Legitimate client should still be served immediately
                fast = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                fast.settimeout(1.0)
                t0 = time.monotonic()
                fast.connect(str(sock_path))
                fast.sendall(make_request(os.getuid()))
                data = fast.recv(RES_STRUCT.size)
                elapsed = time.monotonic() - t0
                fast.close()
                slow.close()

                self.assertEqual(len(data), RES_STRUCT.size)
                self.assertLess(elapsed, 0.4)
            finally:
                proc.terminate()
                proc.wait(timeout=3)

    def test_unsafe_verifier_parent_dir_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            conf_path, sock_path, verifier = self._write_base_env(
                tmp, "#!/usr/bin/python3\nprint('ALLOW PAD_PASS')\n", enabled=True
            )
            # Make verifier's parent directory world-writable
            os.chmod(verifier.parent, 0o777)

            proc = self._start_authd(conf_path)
            try:
                self._wait_socket(sock_path)
                cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                cli.settimeout(2.0)
                cli.connect(str(sock_path))
                cli.sendall(make_request(os.getuid()))
                data = cli.recv(RES_STRUCT.size)
                cli.close()

                self.assertEqual(len(data), RES_STRUCT.size)
                _, _, _, result, reason, _, _, _ = RES_STRUCT.unpack(data)
                self.assertEqual(result, FL_RESULT_DENY)
                self.assertEqual(reason, FL_REASON_INTERNAL)
            finally:
                proc.terminate()
                proc.wait(timeout=3)

    def test_malformed_worker_outputs_rejected(self) -> None:
        cases = [
            "#!/usr/bin/python3\nprint('ALLOW PAD_PASS\\nextra_line')\n",
            "#!/usr/bin/python3\nimport sys\nprint('ALLOW PAD_PASS')\nsys.exit(1)\n",
            "#!/usr/bin/python3\nprint('DENY BOGUS_TOKEN')\n",
            "#!/usr/bin/python3\nprint('ALLOW PAD_PASS ' + 'A' * 400)\n",
        ]
        for script in cases:
            with self.subTest(script=script):
                with tempfile.TemporaryDirectory() as td:
                    tmp = Path(td)
                    conf_path, sock_path, _ = self._write_base_env(tmp, script, enabled=True)
                    proc = self._start_authd(conf_path)
                    try:
                        self._wait_socket(sock_path)
                        cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                        cli.settimeout(2.0)
                        cli.connect(str(sock_path))
                        cli.sendall(make_request(os.getuid()))
                        data = cli.recv(RES_STRUCT.size)
                        cli.close()

                        self.assertEqual(len(data), RES_STRUCT.size)
                        _, _, _, result, reason, _, _, _ = RES_STRUCT.unpack(data)
                        self.assertEqual(result, FL_RESULT_DENY)
                        self.assertEqual(reason, FL_REASON_INTERNAL)
                    finally:
                        proc.terminate()
                        proc.wait(timeout=3)

    def test_stale_socket_recovered_and_live_socket_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            conf_path, sock_path, _ = self._write_base_env(
                tmp, "#!/usr/bin/python3\nprint('DENY NO_MATCH')\n", enabled=False
            )

            # 1. Stale AF_UNIX socket (closed listener) is safely recovered
            stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            stale.bind(str(sock_path))
            stale.close()
            stale_ino = sock_path.stat().st_ino

            proc = self._start_authd(conf_path)
            try:
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        self.fail(f"facelock-authd exited early with {proc.returncode}")
                    if sock_path.exists() and sock_path.stat().st_ino != stale_ino:
                        break
                    time.sleep(0.02)
                cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                cli.settimeout(2.0)
                cli.connect(str(sock_path))
                cli.sendall(make_request(os.getuid()))
                data = cli.recv(RES_STRUCT.size)
                cli.close()
                self.assertEqual(len(data), RES_STRUCT.size)

                # 2. Second daemon must refuse to take over a live socket
                proc2 = self._start_authd(conf_path)
                self.assertNotEqual(proc2.wait(timeout=3), 0)
                if proc2.stdout:
                    proc2.stdout.close()
                if proc2.stderr:
                    proc2.stderr.close()
            finally:
                proc.terminate()
                proc.wait(timeout=3)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_stale_and_future_timestamps_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            conf_path, sock_path, _ = self._write_base_env(
                tmp, "#!/usr/bin/python3\nprint('DENY NO_MATCH')\n", enabled=False
            )
            proc = self._start_authd(conf_path)
            try:
                self._wait_socket(sock_path)
                now = time.monotonic_ns()
                bad_timestamps = [0, 1000, now + 30_000_000_000]
                if now > 120_000_000_000:
                    bad_timestamps.append(now - 120_000_000_000)
                for bad_ts in bad_timestamps:
                    cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    cli.settimeout(2.0)
                    cli.connect(str(sock_path))
                    cli.sendall(make_request(os.getuid(), ts_ns=bad_ts))
                    data = cli.recv(RES_STRUCT.size)
                    cli.close()
                    self.assertEqual(len(data), RES_STRUCT.size)
                    _, _, _, result, reason, *_ = RES_STRUCT.unpack(data)
                    self.assertEqual(result, FL_RESULT_DENY)
                    self.assertEqual(reason, FL_REASON_BAD_REQUEST)
            finally:
                proc.terminate()
                proc.wait(timeout=3)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_overlong_socket_override_and_env_shebang_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            conf_path, sock_path, _ = self._write_base_env(
                tmp, "#!/usr/bin/env -S python3\nprint('ALLOW PAD_PASS')\n", enabled=True
            )
            # Overlong --socket override must fail
            overlong = "/" + "a" * 260
            bad_proc = subprocess.run(
                [str(AUTHD_BIN), "--config", str(conf_path), "--socket", overlong],
                capture_output=True, text=True, timeout=5,
            )
            self.assertNotEqual(bad_proc.returncode, 0)

            # #!/usr/bin/env -S ... must be rejected by check_verifier_interpreter
            proc = self._start_authd(conf_path)
            try:
                self._wait_socket(sock_path)
                cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                cli.settimeout(2.0)
                cli.connect(str(sock_path))
                cli.sendall(make_request(os.getuid()))
                data = cli.recv(RES_STRUCT.size)
                cli.close()
                _, _, _, result, reason, *_ = RES_STRUCT.unpack(data)
                self.assertEqual(result, FL_RESULT_DENY)
                self.assertEqual(reason, FL_REASON_INTERNAL)
            finally:
                proc.terminate()
                proc.wait(timeout=3)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_fake_allow_pad_pass_token_never_authorizes(self) -> None:
        # Regression: a verifier must not be able to authorize auth by printing a
        # plain-text success token. The daemon has no authenticated hardware PAD
        # evidence channel in this release, so ALLOW PAD_PASS is always denied.
        scripts = [
            "#!/usr/bin/python3\nprint('ALLOW PAD_PASS')\n",
            "#!/bin/sh\necho 'ALLOW PAD_PASS'\n",
            "#!/usr/bin/python3\nimport sys; sys.stdout.write('ALLOW PAD_PASS\\n')\n",
        ]
        for script in scripts:
            with self.subTest(script=script):
                with tempfile.TemporaryDirectory() as td:
                    tmp = Path(td)
                    conf_path, sock_path, _ = self._write_base_env(tmp, script, enabled=True)
                    proc = self._start_authd(conf_path)
                    try:
                        self._wait_socket(sock_path)
                        cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                        cli.settimeout(2.0)
                        cli.connect(str(sock_path))
                        cli.sendall(make_request(os.getuid()))
                        data = cli.recv(RES_STRUCT.size)
                        cli.close()
                        self.assertEqual(len(data), RES_STRUCT.size)
                        _, _, _, result, reason, pad_status, _, _ = RES_STRUCT.unpack(data)
                        self.assertEqual(result, FL_RESULT_DENY)
                        self.assertEqual(reason, 13)  # FL_REASON_PAD_UNAVAILABLE
                        self.assertEqual(pad_status, 2)  # FL_PAD_UNAVAILABLE
                    finally:
                        proc.terminate()
                        proc.wait(timeout=3)
                        if proc.stdout:
                            proc.stdout.close()
                        if proc.stderr:
                            proc.stderr.close()

    def test_worker_has_no_pad_opt_out(self) -> None:
        import sys
        res = subprocess.run(
            [sys.executable, str(AUTH_DIR / "facelock_verify_worker.py"), "--help"],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("--no-require-pad", res.stdout)

    def test_worker_rejects_symlink_template(self) -> None:
        import sys
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            real_tpl = tmp / "real.npz"
            real_tpl.write_bytes(b"stub")
            sym_tpl = tmp / "sym.npz"
            sym_tpl.symlink_to(real_tpl)
            res = subprocess.run(
                [
                    sys.executable, str(AUTH_DIR / "facelock_verify_worker.py"),
                    "--uid", str(os.getuid()),
                    "--template", str(sym_tpl),
                    "--model-dir", str(ROOT / "models"),
                    "--camera", "/dev/nonexistent-facelock-cam",
                    "--require-pad",
                ],
                capture_output=True, text=True, timeout=10,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertTrue(res.stdout.strip().startswith("DENY "))


if __name__ == "__main__":
    unittest.main()
