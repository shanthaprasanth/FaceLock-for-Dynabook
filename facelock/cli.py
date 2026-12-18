"""Command line entry point: `facelock <subcommand>`."""

import argparse
import json
import os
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

    sub.add_parser("diag", help="run local diagnostics (non-destructive)")
    sub.add_parser("migrate", help="copy legacy enrollment into FaceLock data dir")
    lock = sub.add_parser("lock", help="run lock command with FaceLock camera lifecycle")
    lock.add_argument("lock_args", nargs=argparse.REMAINDER, help="lock command (default: hyprlock)")
    return parser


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
    print(json.dumps(report, indent=2))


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
    elif args.command == "diag":
        _run_diag()
    elif args.command == "migrate":
        from .paths import migrate_legacy_data

        print(json.dumps(migrate_legacy_data(), indent=2))
    elif args.command == "lock":
        script = BIN_DIR / "facelock-lock"
        cmd = args.lock_args or ["hyprlock"]
        os.execv(str(script), [str(script)] + cmd)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
