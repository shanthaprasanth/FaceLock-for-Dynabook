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

    status = sub.add_parser("status", help="show recognition status text")
    status.add_argument("--watch", action="store_true")
    status.add_argument("--interval", type=float, default=0.5)
    status.add_argument("--json", action="store_true", help="print raw status JSON")

    sub.add_parser("camera-check", help="list cameras and IR candidates")
    cam = sub.add_parser("camera-check-json", help="machine-readable camera list")
    cam.add_argument("--max-index", type=int, default=8)

    sub.add_parser("migrate", help="copy legacy enrollment into FaceLock data dir")
    lock = sub.add_parser("lock", help="run lock command with FaceLock camera lifecycle")
    lock.add_argument("lock_args", nargs=argparse.REMAINDER, help="lock command (default: hyprlock)")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)

    if args.command == "engine":
        from .engine import run_engine

        run_engine(camera_index=args.camera, compat=not args.no_compat, max_frames=args.frames)
    elif args.command == "enroll":
        from .enroll import run_enrollment

        run_enrollment(camera_index=args.camera, samples=args.samples, force=args.force)
    elif args.command == "status":
        from .status import display_line, load_status

        if args.json:
            data = load_status()
            print(json.dumps(data if data is not None else {"status": "OFFLINE"}, sort_keys=True))
        else:
            print(display_line(), flush=True)
            if args.watch:
                while True:
                    time.sleep(args.interval)
                    print(display_line(), flush=True)
    elif args.command in ("camera-check", "camera-check-json"):
        from .camera import detect_cameras

        cameras = detect_cameras()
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
                print(
                    f"  /dev/video{cam['index']}  {cam['card'] or '-'}  "
                    f"{cam['pixel_format'] or '-'} {cam['width']}x{cam['height']} "
                    f"score={cam['score']} {' '.join(flags)}"
                )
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
