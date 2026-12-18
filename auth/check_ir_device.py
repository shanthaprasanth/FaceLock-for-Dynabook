#!/usr/bin/env python3
import pathlib
import subprocess
import sys

def main():
    dev = pathlib.Path("/dev/v4l/by-path/pci-0000:00:14.0-usb-0:6:1.2-video-index0")
    if not dev.exists():
        print("DENY: expected IR camera path missing")
        return 1
    node = str(dev.resolve())
    props = subprocess.run(["udevadm", "info", "--query=property", "--name", node], capture_output=True, text=True, timeout=2, check=True).stdout
    required = ["ID_VENDOR_ID=04f2", "ID_MODEL_ID=b6f0", "ID_SERIAL_SHORT=0001", "ID_USB_INTERFACE_NUM=02"]
    if any(item not in props.splitlines() for item in required):
        print("DENY: USB identity mismatch")
        return 1
    info = subprocess.run(["v4l2-ctl", "--device", node, "--list-formats-ext"], capture_output=True, text=True, timeout=2, check=True).stdout
    if "GREY" not in info or "640x360" not in info:
        print("DENY: IR format mismatch")
        return 1
    print("DEVICE IDENTITY MATCHED (not authentication)")
    print(node)
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"DENY: {exc}")
        sys.exit(1)
