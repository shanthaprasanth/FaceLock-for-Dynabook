"""Command line entry point: `facelock <subcommand>`."""

import argparse
import json
import os
import subprocess
import sys
import time

from . import APP_NAME, PROJECT_NAME, VERSION
from . import PREFIX
from .paths import BIN_DIR


def build_parser():
    parser = argparse.ArgumentParser(
        prog=PREFIX,
        description=f"{APP_NAME} — local face recognition status (not authentication)",
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    engine = sub.add_parser("engine", help="run the IR recognition engine")
    engine.add_argument("--camera", type=int, default=None, help="camera index override")
    engine.add_argument("--no-compat", action="store_true", help="do not write legacy status path")
    engine.add_argument("--frames", type=int, default=None, help="stop after N frames (testing)")

    enroll = sub.add_parser("enroll", help="capture a new IR embedding")
    enroll.add_argument("--camera", type=int, default=None)
    enroll.add_argument("--samples", type=int, default=15)
    enroll.add_argument("--force", action="store_true", help="overwrite existing enrollment")
    enroll.add_argument("--headless", action="store_true", help="auto-capture without GUI window")

    status = sub.add_parser("status", help="show recognition status text")
    status.add_argument("--watch", action="store_true")
    status.add_argument("--interval", type=float, default=0.5)
    status.add_argument("--json", action="store_true", help="print raw status JSON")

    cam_txt = sub.add_parser("camera-check", help="list cameras and IR candidates")
    cam_txt.add_argument("--max-index", type=int, default=8)
    cam = sub.add_parser("camera-check-json", help="machine-readable camera list")
    cam.add_argument("--max-index", type=int, default=8)

    info = sub.add_parser("camera-info", help="show V4L2/USB metadata for one camera device")
    info.add_argument("--device", default="/dev/video2", help="V4L2 device path (default: /dev/video2)")
    info.add_argument("--json", action="store_true", help="machine-readable camera metadata")

    cam_test = sub.add_parser("camera-test", help="bounded read test of one camera (no face detection)")
    cam_test.add_argument("--device", default="/dev/video2", help="V4L2 device path (default: /dev/video2)")
    cam_test.add_argument("--frames", type=int, default=8, help="maximum frames to read (default: 8)")
    cam_test.add_argument("--seconds", type=float, default=2.0, help="maximum capture seconds (default: 2.0)")
    cam_test.add_argument("--json", action="store_true", help="machine-readable capture report")

    verify = sub.add_parser(
        "verify",
        help="bounded visual-only recognition check (never unlocks or authenticates)",
    )
    verify.add_argument("--camera", type=int, default=None, help="camera index override")
    verify.add_argument("--frames", type=int, default=8, help="frames to process (default: 8)")
    verify.add_argument("--json", action="store_true", help="print the last visual status as JSON")

    service = sub.add_parser("service-status", help="report user service state without changing it")
    service.add_argument("--json", action="store_true", help="machine-readable service state")

    config = sub.add_parser("config-check", help="validate local configuration and data paths (read-only)")
    config.add_argument("--json", action="store_true", help="machine-readable configuration report")

    pad_cmd = sub.add_parser("pad-check", help="probe PAD provider capabilities for a device")
    pad_cmd.add_argument("--device", default="/dev/video2", help="V4L2 device path (default: /dev/video2)")
    pad_cmd.add_argument("--json", action="store_true", help="machine-readable PAD capability report")
    pad_cmd.add_argument("--experimental", action="store_true", help="include experimental 2D-IR PAD diagnostics (non-authenticating)")

    eval_cmd = sub.add_parser("pad-evaluate", help="run experimental/synthetic PAD evaluation (non-authenticating)")
    eval_cmd.add_argument("--json", action="store_true", help="machine-readable report")
    eval_cmd.add_argument("--benchmark", action="store_true", help="include synthetic performance benchmark")
    eval_cmd.add_argument("--camera", action="store_true", help="capture real IR camera observations (experimental, non-authenticating)")
    eval_cmd.add_argument("--device", default="/dev/video2", help="camera device path for --camera (default: /dev/video2)")
    eval_cmd.add_argument("--frames", type=int, default=12, help="max frames to capture for --camera (default: 12)")
    eval_cmd.add_argument("--seconds", type=float, default=3.0, help="max capture seconds for --camera (default: 3.0)")

    sub.add_parser("diag", aliases=["diagnostics"], help="run local diagnostics (non-destructive)")
    sub.add_parser("migrate", help="copy legacy enrollment into FaceLock data dir")
    lock = sub.add_parser("lock", help="run lock command with FaceLock camera lifecycle")
    lock.add_argument("lock_args", nargs=argparse.REMAINDER, help="lock command (default: hyprlock)")
    return parser


def _emit(payload, as_json, text_lines):
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for line in text_lines(payload):
            print(line)


def _resolve_device(device_path):
    from .camera import device_to_index

    try:
        return device_to_index(device_path), None
    except ValueError as exc:
        return None, str(exc)


def _run_camera_info(args):
    from .camera import _usb_identity, _v4l2_info

    index, error = _resolve_device(args.device)
    if error:
        print(f"{APP_NAME} camera-info: {error}", file=sys.stderr)
        return 2
    vinfo = _v4l2_info(index)
    ident = _usb_identity(index)
    fmt = (vinfo.get("pixel_format") or "").upper()
    name = f"{vinfo.get('card') or ''} {args.device}".lower()
    ir_likely = any(token in fmt for token in ("GREY", "Y8", "Y10", "Y16")) or any(
        token in name for token in ("ir", "authentic", "face", "infrared")
    )
    payload = {
        "device": args.device,
        "index": index,
        "exists": os.path.exists(args.device),
        "card": vinfo.get("card") or "",
        "pixel_format": vinfo.get("pixel_format") or "",
        "bus_info": vinfo.get("bus_info") or "",
        "is_video_capture": bool(vinfo.get("is_video_capture")),
        "vendor_id": ident.get("vendor_id") or "",
        "product_id": ident.get("product_id") or "",
        "serial": ident.get("serial") or "",
        "interface": ident.get("interface") or "",
        "ir_likely": bool(ir_likely),
        "hardware_hint": "2D_IR_LIKELY" if ir_likely else "UNCLASSIFIED",
        "security_note": "Device metadata only; not hardware attestation or liveness proof.",
    }

    def lines(p):
        return [
            f"{APP_NAME} camera-info: {p['device']} (index={p['index']}, present={p['exists']})",
            f"  card={p['card'] or '-'} format={p['pixel_format'] or '-'} capture={p['is_video_capture']}",
            f"  usb={p['vendor_id'] or '-'}:{p['product_id'] or '-'} serial={p['serial'] or '-'} interface={p['interface'] or '-'}",
            f"  ir_likely={p['ir_likely']} hardware_hint={p['hardware_hint']}",
            "  NOTE: metadata is not hardware-backed liveness evidence",
        ]

    _emit(payload, args.json, lines)
    return 0 if payload["exists"] else 1


def _run_camera_test(args):
    from .camera import CameraBusy, CameraManager, _v4l2_info

    index, error = _resolve_device(args.device)
    if error:
        print(f"{APP_NAME} camera-test: {error}", file=sys.stderr)
        return 2

    max_frames = max(1, min(int(args.frames), 60))
    max_seconds = max(0.1, min(float(args.seconds), 8.0))
    info = _v4l2_info(index)
    payload = {
        "ok": False,
        "reason": "NOT_RUN",
        "device": args.device,
        "index": index,
        "pixel_format": info.get("pixel_format") or "",
        "frames_requested": max_frames,
        "seconds_limit": max_seconds,
        "frames_read": 0,
        "camera_init_ms": None,
        "read_wait_ms_total": None,
        "read_wait_ms_per_frame": None,
        "observed_fps": None,
        "last_frame_mean": None,
        "last_frame_std": None,
        "errors": [],
    }
    if not os.path.exists(args.device):
        payload["reason"] = "DEVICE_MISSING"
        _emit(payload, args.json, lambda p: [f"{APP_NAME} camera-test: {p['device']} -> {p['reason']}"])
        return 1

    read_wait_total = 0.0
    try:
        started = time.perf_counter()
        with CameraManager(index) as camera:
            payload["camera_init_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
            capture_start = time.monotonic()
            while payload["frames_read"] < max_frames and (time.monotonic() - capture_start) < max_seconds:
                read_start = time.perf_counter()
                try:
                    frame = camera.read()
                finally:
                    read_wait_total += (time.perf_counter() - read_start) * 1000.0
                if frame is None or not hasattr(frame, "shape"):
                    payload["errors"].append("EMPTY_FRAME")
                    break
                gray = frame[:, :, 0] if len(frame.shape) == 3 else frame
                payload["last_frame_mean"] = round(float(gray.mean()), 2)
                payload["last_frame_std"] = round(float(gray.std()), 2)
                payload["frames_read"] += 1
            elapsed = time.monotonic() - capture_start
        payload["ok"] = payload["frames_read"] > 0
        payload["reason"] = "OK" if payload["ok"] else "NO_FRAMES"
        payload["elapsed_seconds"] = round(elapsed, 3)
        if elapsed > 0:
            payload["observed_fps"] = round(payload["frames_read"] / elapsed, 2)
    except CameraBusy as exc:
        payload["reason"] = "CAMERA_BUSY"
        payload["errors"].append(str(exc))
    except Exception as exc:
        payload["reason"] = f"CAMERA_ERROR:{type(exc).__name__}"
        payload["errors"].append(str(exc))
    payload["read_wait_ms_total"] = round(read_wait_total, 3)
    payload["read_wait_ms_per_frame"] = (
        round(read_wait_total / payload["frames_read"], 3) if payload["frames_read"] else None
    )
    payload["errors"] = payload["errors"][:10]

    def lines(p):
        return [
            f"{APP_NAME} camera-test: {p['device']} -> {p['reason']} (ok={p['ok']})",
            f"  frames={p['frames_read']}/{p['frames_requested']} fps={p['observed_fps']} elapsed={p.get('elapsed_seconds')}s",
            f"  init={p['camera_init_ms']}ms read_wait={p['read_wait_ms_per_frame']}ms/frame",
            f"  last_frame_mean={p['last_frame_mean']} std={p['last_frame_std']} errors={p['errors']}",
        ]

    _emit(payload, args.json, lines)
    return 0 if payload["ok"] else 1


def _systemctl_status(unit):
    props = "LoadState,ActiveState,SubState,UnitFileState,Description"
    try:
        result = subprocess.run(
            ["systemctl", "--user", "show", unit, f"--property={props}"],
            capture_output=True, text=True, timeout=3,
        )
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    if result.returncode != 0:
        return {"available": True, "error": (result.stderr or "systemctl show failed").strip()}
    data = {"available": True}
    for line in result.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            data[key] = value
    active = data.get("ActiveState", "")
    enabled = data.get("UnitFileState", "")
    data["active"] = active == "active"
    data["enabled"] = enabled == "enabled"
    return data


def _run_service_status(args):
    unit = "facelock-ir.service"
    state = _systemctl_status(unit)
    payload = {"unit": unit, **state}
    if not state.get("available"):
        payload["note"] = "systemctl is unavailable; no service state was changed"

    def lines(p):
        return [
            f"{APP_NAME} service-status: {p['unit']}",
            f"  available={p.get('available')} load={p.get('LoadState', '-')} active={p.get('ActiveState', '-')} sub={p.get('SubState', '-')}",
            f"  unit_file_state={p.get('UnitFileState', '-')} active_bool={p.get('active', False)} enabled_bool={p.get('enabled', False)}",
            "  This command never starts, stops, enables or disables the service.",
        ]

    _emit(payload, args.json, lines)
    return 0


def _run_config_check(args):
    import stat

    from . import paths
    from .camera import read_camera_config

    config = read_camera_config()
    fatal = []
    warnings = []
    config_path = paths.CONFIG_FILE
    if config_path.exists():
        if config_path.is_symlink():
            warnings.append("config path is a symlink")
        mode = stat.S_IMODE(config_path.stat().st_mode)
        if mode & 0o002:
            warnings.append("config file is world-writable")
    else:
        warnings.append("config file absent; safe defaults apply")

    index = config.get("index")
    if index is not None and int(index) < 0:
        fatal.append("camera index must be non-negative")

    models = {
        "detector": str(paths.DETECTOR_MODEL),
        "recognizer": str(paths.RECOGNIZER_MODEL),
    }
    for name, path in models.items():
        if not os.path.isfile(path):
            fatal.append(f"{name} model missing: {path}")

    enrollment = str(paths.ENROLLMENT)
    enrollment_exists = os.path.isfile(enrollment)
    if not enrollment_exists:
        warnings.append("enrollment missing; run 'facelock enroll' if visual recognition is needed")
    else:
        if os.path.islink(enrollment):
            warnings.append("enrollment path is a symlink")
        mode = stat.S_IMODE(os.stat(enrollment).st_mode)
        if mode & 0o077:
            warnings.append("enrollment template is group/world accessible")

    payload = {
        "ok": not fatal,
        "config_file": str(config_path),
        "config": config,
        "models": models,
        "enrollment": enrollment,
        "enrollment_exists": enrollment_exists,
        "status_file": str(paths.STATUS),
        "fatal": fatal,
        "warnings": warnings,
        "security_note": "Status file is display-only and is never authentication evidence.",
    }

    def lines(p):
        out = [
            f"{APP_NAME} config-check: {'OK' if p['ok'] else 'INVALID'}",
            f"  config={p['config_file']} camera_index={p['config'].get('index')} prefer_ir={p['config'].get('prefer_ir')}",
            f"  enrollment={p['enrollment']} exists={p['enrollment_exists']}",
            f"  models_detector={os.path.isfile(p['models']['detector'])} recognizer={os.path.isfile(p['models']['recognizer'])}",
        ]
        for issue in p["fatal"]:
            out.append(f"  FATAL: {issue}")
        for issue in p["warnings"]:
            out.append(f"  WARN: {issue}")
        out.append("  NOTE: visual status only; no authentication is enabled")
        return out

    _emit(payload, args.json, lines)
    return 0 if payload["ok"] else 1


def _run_verify(args):
    from .engine import run_engine
    from .state import display_status

    frames = max(1, min(int(args.frames), 60))
    try:
        last = run_engine(camera_index=args.camera, compat=False, max_frames=frames)
    except Exception as exc:
        payload = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "visual_only": True,
            "frames": frames,
        }
        print(payload["error"], file=sys.stderr)
        _emit(payload, args.json, lambda p: [f"{APP_NAME} verify: FAILED ({p['error']})"])
        return 1

    shown = display_status(last)
    payload = {
        "ok": True,
        "visual_only": True,
        "frames": frames,
        "last_visual_status": last,
        "display": shown,
        "security_note": "Visual recognition only; the session remains locked.",
    }

    def lines(p):
        return [
            f"{APP_NAME} verify: completed {p['frames']} frames (visual status only)",
            f"  {p['display']['label']} | {p['display']['detail']}",
            "  No authentication decision was made; the session remains locked.",
        ]

    _emit(payload, args.json, lines)
    return 0


def _run_diag():
    from . import paths
    from .camera import detect_cameras, read_camera_config
    from .security import FACE_AUTH_ENABLED

    report = {
        "app": APP_NAME,
        "version": VERSION,
        "face_auth_enabled": FACE_AUTH_ENABLED,
        "detector_model_exists": paths.DETECTOR_MODEL.is_file(),
        "recognizer_model_exists": paths.RECOGNIZER_MODEL.is_file(),
        "enrollment_exists": paths.ENROLLMENT.is_file(),
        "legacy_enrollment_exists": paths.LEGACY_ENROLLMENT.is_file(),
        "config": read_camera_config(),
    }
    try:
        report["cameras"] = detect_cameras(probe_frames=False)
    except Exception as exc:
        report["camera_error"] = f"{type(exc).__name__}: {exc}"
    try:
        from .pad import discover_pad_providers

        report["pad_providers"] = [cap.to_dict() for cap in discover_pad_providers("/dev/video2")]
    except Exception as exc:
        report["pad_error"] = f"{type(exc).__name__}: {exc}"
    try:
        from .experimental_pad import collect_experimental_diagnostics
        report["experimental_pad"] = collect_experimental_diagnostics("/dev/video2")
    except Exception as exc:
        report["experimental_pad_error"] = f"{type(exc).__name__}: {exc}"
    print(json.dumps(report, indent=2))
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)

    if args.command == "engine":
        from .engine import run_engine

        run_engine(camera_index=args.camera, compat=not args.no_compat, max_frames=args.frames)
    elif args.command == "enroll":
        from .enroll import run_enrollment

        run_enrollment(
            camera_index=args.camera,
            samples=args.samples,
            force=args.force,
            headless=args.headless,
        )
    elif args.command == "status":
        from .status import display_line, load_status

        if args.json:
            data = load_status()
            print(json.dumps(data if data is not None else {"status": "OFFLINE"}, sort_keys=True))
        else:
            print(display_line(), flush=True)
            if args.watch:
                interval = max(0.05, float(args.interval))
                while True:
                    time.sleep(interval)
                    print(display_line(), flush=True)
    elif args.command == "camera-info":
        return _run_camera_info(args)
    elif args.command == "camera-test":
        return _run_camera_test(args)
    elif args.command == "verify":
        return _run_verify(args)
    elif args.command == "service-status":
        return _run_service_status(args)
    elif args.command == "config-check":
        return _run_config_check(args)
    elif args.command in ("camera-check", "camera-check-json"):
        from .camera import detect_cameras

        cameras = detect_cameras(max_index=args.max_index)
        if args.command == "camera-check-json":
            print(json.dumps(cameras, indent=2))
        else:
            print(f"{APP_NAME} camera scan")
            for cam in cameras:
                flags = []
                if cam["ir_likely"]:
                    flags.append("IR?")
                if not cam["accessible"]:
                    flags.append("BUSY/UNAVAILABLE")
                usb = ""
                if cam.get("vendor_id") or cam.get("product_id"):
                    usb = f" [{cam.get('vendor_id', '')}:{cam.get('product_id', '')} if={cam.get('interface', '')}]"
                print(
                    f"  /dev/video{cam['index']}  {cam['card'] or '-'}  "
                    f"{cam['pixel_format'] or '-'} {cam['width']}x{cam['height']} "
                    f"score={cam['score']}{usb} {' '.join(flags)}"
                )
    elif args.command == "pad-check":
        from .pad import discover_pad_providers, evaluate_pad

        caps = [c.to_dict() for c in discover_pad_providers(args.device)]
        eval_res = evaluate_pad(args.device).to_dict()
        payload = {"device": args.device, "providers": caps, "evaluation": eval_res}
        if getattr(args, "experimental", False):
            try:
                from .experimental_pad import collect_experimental_diagnostics
                payload["experimental"] = collect_experimental_diagnostics(args.device)
            except Exception as exc:
                payload["experimental_error"] = f"{type(exc).__name__}: {exc}"
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"{APP_NAME} PAD probe on {args.device}")
            for c in caps:
                print(
                    f"  provider={c['provider_name']} supported={c['hardware_supported']} "
                    f"validated={c['validated']} reason={c['reason']}"
                )
            print(f"  decision={eval_res['decision']} reason={eval_res['reason']}")
            if "experimental" in payload:
                ex = payload["experimental"]
                sc = ex.get("synthetic_self_check", {})
                print(f"  experimental_2d_ir={ex.get('is_2d_grey_ir')} self_check={sc.get('decision')} (non-authenticating)")
    elif args.command == "pad-evaluate":
        from .experimental_pad.evaluator import run_synthetic_evaluation
        from .experimental_pad.metrics import benchmark_synthetic
        report = run_synthetic_evaluation()
        if getattr(args, "benchmark", False):
            report["benchmark"] = benchmark_synthetic()
        if getattr(args, "camera", False):
            from .experimental_pad.capture import capture_observations
            from .experimental_pad.fusion import evaluate_experimental_pad
            cap = capture_observations(
                camera_index=None,
                device_path=args.device,
                max_frames=args.frames,
                max_seconds=args.seconds,
            )
            observations = cap.pop("observations", [])
            report["camera"] = cap
            if cap.get("ok") and observations:
                res = evaluate_experimental_pad(observations, now_ns=observations[-1].timestamp_ns + 1_000_000)
                report["camera"]["experimental_decision"] = res.to_dict()
            else:
                report["camera"]["experimental_decision"] = {
                    "decision": "PAD_UNAVAILABLE",
                    "reason": cap.get("reason", "NO_VALID_OBSERVATIONS"),
                    "authenticates": False,
                }
        report["security_note"] = "Experimental 2D-IR PAD only. No real-world FAR/FRR. Does not authorize authentication."
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(f"{APP_NAME} experimental PAD evaluation")
            print(f"  dataset={report['dataset']} measured={report['measured']} physical_far_frr={report['physical_far_frr']}")
            for c in report["cases"]:
                print(f"  - {c['name']}: {c['decision']} ({c['reason']}) conf={c['confidence']}")
            if "camera" in report:
                cam = report["camera"]
                dev = cam.get("device", {})
                print(f"  camera_ok={cam.get('ok')} device={dev.get('device_path')} fmt={dev.get('pixel_format')} res={dev.get('resolution')}")
                print(f"  camera valid={cam.get('valid_observations')} invalid={cam.get('invalid_observations')} faces={cam.get('faces_detected')} drops={cam.get('frame_drops')} errors={cam.get('capture_errors')} elapsed={cam.get('elapsed_seconds')}s")
                print(f"  timing init={cam.get('camera_init_ms')}ms read_wait={cam.get('read_wait_ms_per_frame')}ms/frame processing={cam.get('processing_ms_per_frame')}ms/frame")
                dec = cam.get("experimental_decision", {})
                print(f"  camera experimental_decision={dec.get('decision')} ({dec.get('reason')}) authenticates=False")
            if "benchmark" in report:
                b = report["benchmark"]
                print(f"  benchmark avg_ms={b['avg_ms']:.3f} p95_ms={b['p95_ms']:.3f} frames={b['frames_per_eval']} size={b['frame_size']}")
            print("  NOTE: non-authenticating; not hardware-backed PAD")
    elif args.command in ("diag", "diagnostics"):
        return _run_diag()
    elif args.command == "migrate":
        from .paths import migrate_legacy_data

        print(json.dumps(migrate_legacy_data(), indent=2))
    elif args.command == "lock":
        script = BIN_DIR / "facelock-lock"
        cmd = args.lock_args or ["hyprlock"]
        os.execv(str(script), [str(script)] + cmd)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main() or 0)
    except KeyboardInterrupt:
        pass
