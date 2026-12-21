"""End-to-end IPC, protocol, nonce, replay, permission, UID, timeout, and PAM tests."""

import hashlib
import os
import pwd
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUTH_DIR = ROOT / "auth"

FL_PROTOCOL_MAGIC = 0x464C4B31
FL_PROTOCOL_VERSION = 1
FL_MSG_AUTH_REQUEST = 1
FL_MSG_AUTH_RESPONSE = 2

FL_RESULT_DENY = 0
FL_RESULT_ALLOW = 1

FL_PAD_NONE = 0
FL_PAD_FAIL = 1
FL_PAD_UNAVAILABLE = 2
FL_PAD_PASS = 3

FL_REASON_OK = 0
FL_REASON_DISABLED = 1
FL_REASON_BAD_REQUEST = 2
FL_REASON_UNAUTHORIZED_PEER = 3
FL_REASON_REPLAY = 4
FL_REASON_RATE_LIMITED = 5
FL_REASON_UID_INVALID = 6
FL_REASON_TEMPLATE_INVALID = 7
FL_REASON_MODEL_INVALID = 8
FL_REASON_PAD_UNAVAILABLE = 13
FL_REASON_TIMEOUT = 14

REQ_FMT = "<IIIIIIQ32s16s"
RES_FMT = "<IIIIIIQ32s"


def pack_request(uid, nonce, magic=FL_PROTOCOL_MAGIC, version=FL_PROTOCOL_VERSION,
                 msg_type=FL_MSG_AUTH_REQUEST, flags=0, timeout_ms=2000,
                 ts_ns=None, service=b"hyprlock"):
    if ts_ns is None:
        ts_ns = time.monotonic_ns()
    svc = service[:15].ljust(16, b"\x00")
    return struct.pack(REQ_FMT, magic, version, msg_type, uid, flags, timeout_ms, ts_ns, nonce, svc)


def unpack_response(raw):
    return struct.unpack(RES_FMT, raw)


class AuthArchitectureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        res = subprocess.run(
            ["make", "-C", str(AUTH_DIR), "all"],
            capture_output=True, text=True, timeout=30,
        )
        if res.returncode != 0:
            raise RuntimeError(f"make -C auth all failed:\n{res.stdout}\n{res.stderr}")
        cls.pw = pwd.getpwuid(os.getuid())
        cls.uid = cls.pw.pw_uid
        cls.user = cls.pw.pw_name
        cls.min_uid = 1000 if cls.uid >= 1000 else max(1, cls.uid)

    def _setup_sandbox(self, tmp, enabled=True, require_pad=True, timeout_ms=1500,
                       rate_limit_max=20, verifier_script="#!/bin/sh\necho 'DENY PAD_UNAVAILABLE'\nexit 0\n"):
        root = Path(tmp)
        root.chmod(0o755)
        tpl_dir = root / "templates"
        model_dir = root / "models"
        tpl_dir.mkdir()
        model_dir.mkdir()
        tpl_dir.chmod(0o755)
        model_dir.chmod(0o755)

        tpl = tpl_dir / f"{self.uid}.npz"
        tpl.write_bytes(b"template-stub")
        tpl.chmod(0o600)

        m1 = model_dir / "face_detection_yunet_2023mar.onnx"
        m2 = model_dir / "face_recognition_sface_2021dec.onnx"
        m1.write_bytes(b"model1")
        m2.write_bytes(b"model2")
        m1.chmod(0o644)
        m2.chmod(0o644)

        manifest = root / "models.sha256"
        h1 = hashlib.sha256(b"model1").hexdigest()
        h2 = hashlib.sha256(b"model2").hexdigest()
        manifest.write_text(f"{h1}  face_detection_yunet_2023mar.onnx\n{h2}  face_recognition_sface_2021dec.onnx\n")
        manifest.chmod(0o644)

        verifier = root / "verifier.sh"
        verifier.write_text(verifier_script)
        verifier.chmod(0o700)

        sock = root / "auth.sock"
        conf = root / "auth.conf"
        conf.write_text(
            f"enabled = {'true' if enabled else 'false'}\n"
            f"require_pad = {'true' if require_pad else 'false'}\n"
            f"log_reason = false\n"
            f"timeout_ms = {timeout_ms}\n"
            f"min_uid = {self.min_uid}\n"
            f"rate_limit_max = {rate_limit_max}\n"
            f"rate_limit_window_s = 60\n"
            f"socket_path = {sock}\n"
            f"template_dir = {tpl_dir}\n"
            f"model_dir = {model_dir}\n"
            f"manifest_path = {manifest}\n"
            f"camera_device = /dev/null\n"
            f"verifier_exec = {verifier}\n"
        )
        conf.chmod(0o600)
        return root, conf, sock, tpl, m1, manifest, verifier

    def _start_daemon(self, conf, sock):
        proc = subprocess.Popen(
            [str(AUTH_DIR / "facelock-authd"), "--config", str(conf)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        for _ in range(50):
            if sock.exists():
                return proc
            if proc.poll() is not None:
                out, err = proc.communicate()
                raise RuntimeError(f"daemon exited early: {out} {err}")
            time.sleep(0.05)
        proc.kill()
        raise RuntimeError("socket did not appear")

    def _send_req(self, sock, payload):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5.0)
            s.connect(str(sock))
            s.sendall(payload)
            buf = b""
            while len(buf) < struct.calcsize(RES_FMT):
                chunk = s.recv(struct.calcsize(RES_FMT) - len(buf))
                if not chunk:
                    break
                buf += chunk
            return buf

    def test_c_protocol_unit_binary(self):
        res = subprocess.run([str(AUTH_DIR / "test_protocol")], capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_disabled_config_ignores_in_pam_and_denies_on_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, conf, sock, *_ = self._setup_sandbox(tmp, enabled=False)
            pam = subprocess.run(
                [str(AUTH_DIR / "test_pam_harness"), str(conf), self.user, "hyprlock"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(pam.stdout.strip(), "PAM_IGNORE")

            proc = self._start_daemon(conf, sock)
            try:
                nonce = os.urandom(32)
                raw = self._send_req(sock, pack_request(self.uid, nonce))
                magic, ver, mtype, result, reason, pad_st, _, rnonce = unpack_response(raw)
                self.assertEqual(result, FL_RESULT_DENY)
                self.assertEqual(reason, FL_REASON_DISABLED)
                self.assertEqual(rnonce, nonce)
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_enabled_missing_socket_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, conf, sock, *_ = self._setup_sandbox(tmp, enabled=True)
            self.assertFalse(sock.exists())
            pam = subprocess.run(
                [str(AUTH_DIR / "test_pam_harness"), str(conf), self.user, "hyprlock"],
                capture_output=True, text=True, timeout=10,
            )
            # Enabled but helper absent must not abstain: PAM_IGNORE could let
            # an all-ignored authentication stack succeed.
            self.assertEqual(pam.stdout.strip(), "PAM_AUTH_ERR")

    def test_disabled_missing_socket_returns_pam_ignore(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, conf, sock, *_ = self._setup_sandbox(tmp, enabled=False)
            self.assertFalse(sock.exists())
            pam = subprocess.run(
                [str(AUTH_DIR / "test_pam_harness"), str(conf), self.user, "hyprlock"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(pam.stdout.strip(), "PAM_IGNORE")

    def test_replay_invalid_messages_uid_and_rate_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, conf, sock, *_ = self._setup_sandbox(tmp, enabled=True, rate_limit_max=3)
            proc = self._start_daemon(conf, sock)
            try:
                # 1. Valid request -> denied by verifier PAD_UNAVAILABLE
                n1 = os.urandom(32)
                _, _, _, result, reason, pad_st, _, rnonce = unpack_response(
                    self._send_req(sock, pack_request(self.uid, n1))
                )
                self.assertEqual(result, FL_RESULT_DENY)
                self.assertEqual(reason, FL_REASON_PAD_UNAVAILABLE)
                self.assertEqual(pad_st, FL_PAD_UNAVAILABLE)
                self.assertEqual(rnonce, n1)

                # 2. Replay same nonce -> FL_REASON_REPLAY
                _, _, _, result, reason, *_ = unpack_response(
                    self._send_req(sock, pack_request(self.uid, n1))
                )
                self.assertEqual(result, FL_RESULT_DENY)
                self.assertEqual(reason, FL_REASON_REPLAY)

                # 3. Bad magic, bad flags, UID 0, UID < min_uid
                for bad_payload in (
                    pack_request(self.uid, os.urandom(32), magic=0xDEADBEEF),
                    pack_request(self.uid, os.urandom(32), flags=1),
                    pack_request(0, os.urandom(32)),
                    pack_request(self.min_uid - 1, os.urandom(32)) if self.min_uid > 1 else pack_request(0, os.urandom(32)),
                ):
                    _, _, _, result, reason, *_ = unpack_response(self._send_req(sock, bad_payload))
                    self.assertEqual(result, FL_RESULT_DENY)
                    self.assertEqual(reason, FL_REASON_BAD_REQUEST)

                # 4. Nonexistent UID
                _, _, _, result, reason, *_ = unpack_response(
                    self._send_req(sock, pack_request(999999, os.urandom(32)))
                )
                self.assertEqual(result, FL_RESULT_DENY)
                self.assertEqual(reason, FL_REASON_UID_INVALID)

                # 5. Rate limit exceeded (rate_limit_max=3, already 1 valid + 1 nonexistent = 2, 1 more ok, 4th limited)
                # Note rate_limit counts per UID; send 3 more for self.uid (1 already counted)
                self._send_req(sock, pack_request(self.uid, os.urandom(32)))
                self._send_req(sock, pack_request(self.uid, os.urandom(32)))
                _, _, _, result, reason, *_ = unpack_response(
                    self._send_req(sock, pack_request(self.uid, os.urandom(32)))
                )
                self.assertEqual(result, FL_RESULT_DENY)
                self.assertEqual(reason, FL_REASON_RATE_LIMITED)
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_permissions_and_model_tamper_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, conf, sock, tpl, m1, _, _ = self._setup_sandbox(tmp, enabled=True)
            # World-writable config fails PAM and daemon startup
            conf.chmod(0o666)
            pam = subprocess.run(
                [str(AUTH_DIR / "test_pam_harness"), str(conf), self.user, "hyprlock"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(pam.stdout.strip(), "PAM_AUTH_ERR")
            daemon_bad = subprocess.run(
                [str(AUTH_DIR / "facelock-authd"), "--config", str(conf)],
                capture_output=True, text=True, timeout=10,
            )
            self.assertNotEqual(daemon_bad.returncode, 0)
            conf.chmod(0o600)

            proc = self._start_daemon(conf, sock)
            try:
                # Group-readable template rejected
                tpl.chmod(0o644)
                _, _, _, result, reason, *_ = unpack_response(
                    self._send_req(sock, pack_request(self.uid, os.urandom(32)))
                )
                self.assertEqual(result, FL_RESULT_DENY)
                self.assertEqual(reason, FL_REASON_TEMPLATE_INVALID)
                tpl.chmod(0o600)

                # Tampered model rejected by SHA-256 manifest
                m1.chmod(0o644)
                m1.write_bytes(b"tampered-weights")
                m1.chmod(0o444)
                _, _, _, result, reason, *_ = unpack_response(
                    self._send_req(sock, pack_request(self.uid, os.urandom(32)))
                )
                self.assertEqual(result, FL_RESULT_DENY)
                self.assertEqual(reason, FL_REASON_MODEL_INVALID)
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_timeout_and_pam_return_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Slow verifier exceeds 250ms timeout -> TIMEOUT -> PAM_AUTH_ERR
            _, conf, sock, *_ = self._setup_sandbox(
                tmp, enabled=True, timeout_ms=250,
                verifier_script="#!/bin/sh\nsleep 2\necho 'ALLOW PAD_PASS'\n",
            )
            proc = self._start_daemon(conf, sock)
            try:
                t0 = time.monotonic()
                pam = subprocess.run(
                    [str(AUTH_DIR / "test_pam_harness"), str(conf), self.user, "hyprlock"],
                    capture_output=True, text=True, timeout=10,
                )
                elapsed = time.monotonic() - t0
                self.assertEqual(pam.stdout.strip(), "PAM_AUTH_ERR")
                self.assertLess(elapsed, 1.5)
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_allow_claims_never_authorize(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Verifier claiming ALLOW without PAD_PASS must still be denied
            _, conf, sock, _, _, _, verifier = self._setup_sandbox(
                tmp, enabled=True,
                verifier_script="#!/bin/sh\necho 'ALLOW NO_PAD'\n",
            )
            proc = self._start_daemon(conf, sock)
            try:
                pam = subprocess.run(
                    [str(AUTH_DIR / "test_pam_harness"), str(conf), self.user, "hyprlock"],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(pam.stdout.strip(), "PAM_AUTH_ERR")

                # Fail closed: a plain-text ALLOW PAD_PASS token is not authenticated
                # hardware PAD evidence and must NEVER authorize authentication.
                verifier.write_text("#!/bin/sh\necho 'ALLOW PAD_PASS'\n")
                verifier.chmod(0o700)
                pam_fake_allow = subprocess.run(
                    [str(AUTH_DIR / "test_pam_harness"), str(conf), self.user, "hyprlock"],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(pam_fake_allow.stdout.strip(), "PAM_AUTH_ERR")

                # Root or unknown user in PAM must be denied even if verifier output is spoofed
                pam_root = subprocess.run(
                    [str(AUTH_DIR / "test_pam_harness"), str(conf), "root", "hyprlock"],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(pam_root.stdout.strip(), "PAM_AUTH_ERR")
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_forged_response_nonce_rejected_by_pam(self):
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            _, conf, sock, *_ = self._setup_sandbox(tmp, enabled=True)
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock))
            srv.listen(1)

            def fake_server():
                conn, _ = srv.accept()
                conn.recv(128)
                bad_res = struct.pack(
                    RES_FMT, FL_PROTOCOL_MAGIC, FL_PROTOCOL_VERSION, FL_MSG_AUTH_RESPONSE,
                    FL_RESULT_ALLOW, FL_REASON_OK, FL_PAD_PASS, 1234, b"\xaa" * 32,
                )
                conn.sendall(bad_res)
                conn.close()

            t = threading.Thread(target=fake_server, daemon=True)
            t.start()
            try:
                pam = subprocess.run(
                    [str(AUTH_DIR / "test_pam_harness"), str(conf), self.user, "hyprlock"],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(pam.stdout.strip(), "PAM_AUTH_ERR")
            finally:
                t.join(timeout=2)
                srv.close()

    def test_verify_worker_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpl = Path(tmp) / "tpl.npz"
            tpl.write_bytes(b"unused")
            res = subprocess.run(
                [
                    sys.executable, str(AUTH_DIR / "facelock_verify_worker.py"),
                    "--uid", str(self.uid),
                    "--template", str(tpl),
                    "--model-dir", str(ROOT / "models"),
                    "--camera", "/dev/nonexistent-facelock-cam",
                    "--timeout-ms", "500",
                    "--require-pad",
                ],
                capture_output=True, text=True, timeout=10,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertTrue(res.stdout.strip().startswith("DENY "))


if __name__ == "__main__":
    unittest.main()
