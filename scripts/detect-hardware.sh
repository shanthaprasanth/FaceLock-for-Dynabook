#!/usr/bin/env bash
# Detect Dynabook Portégé X40-J hardware, Chicony 04f2:b6f0 camera, and IR video node

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../facelock/common.sh
source "${SCRIPT_DIR}/../facelock/common.sh"

OUTPUT_FORMAT="text"
for arg in "$@"; do
    case "$arg" in
        --env) OUTPUT_FORMAT="env" ;;
        --json) OUTPUT_FORMAT="json" ;;
        --text) OUTPUT_FORMAT="text" ;;
        -h|--help)
            echo "Usage: $0 [--text|--env|--json]"
            exit 0
            ;;
        *)
            log_err "Unknown argument: $arg"
            exit 2
            ;;
    esac
done

read_sysfs() {
    local path="$1"
    if [[ -r "$path" ]]; then
        tr -d '\0\n' < "$path"
    fi
}

SYS_VENDOR="$(read_sysfs "$(root_path "/sys/class/dmi/id/sys_vendor")")"
PRODUCT_NAME="$(read_sysfs "$(root_path "/sys/class/dmi/id/product_name")")"
PRODUCT_SKU="$(read_sysfs "$(root_path "/sys/class/dmi/id/product_sku")")"

DMI_MATCH="false"
if [[ "${SYS_VENDOR,,}" == *"dynabook"* ]] && [[ "${PRODUCT_NAME,,}" == *"portege x40-j"* ]]; then
    DMI_MATCH="true"
fi

# Check Chicony USB camera 04f2:b6f0
CAMERA_USB_ID="04f2:b6f0"
CAMERA_USB_FOUND="false"

if [[ -n "${FACELOCK_MOCK_LSUSB:-}" && -r "${FACELOCK_MOCK_LSUSB}" ]]; then
    if grep -qi "$CAMERA_USB_ID" "${FACELOCK_MOCK_LSUSB}"; then
        CAMERA_USB_FOUND="true"
    fi
elif command -v lsusb >/dev/null 2>&1; then
    if lsusb 2>/dev/null | grep -qi "$CAMERA_USB_ID"; then
        CAMERA_USB_FOUND="true"
    fi
fi

# Fallback: check sysfs USB devices if lsusb didn't find or isn't installed
if [[ "$CAMERA_USB_FOUND" == "false" ]]; then
    usb_base="$(root_path "/sys/bus/usb/devices")"
    if [[ -d "$usb_base" ]]; then
        for dev in "$usb_base"/*; do
            [[ -r "$dev/idVendor" && -r "$dev/idProduct" ]] || continue
            vid="$(read_sysfs "$dev/idVendor")"
            pid="$(read_sysfs "$dev/idProduct")"
            if [[ "${vid,,}:${pid,,}" == "$CAMERA_USB_ID" ]]; then
                CAMERA_USB_FOUND="true"
                break
            fi
        done
    fi
fi

# Detect IR video device dynamically
IR_DEVICE=""
IR_DEVICE_NAME=""
IR_DEVICE_READABLE="false"

v4l_base="$(root_path "/sys/class/video4linux")"
if [[ -d "$v4l_base" ]]; then
    for vnode in "$v4l_base"/video*; do
        [[ -e "$vnode" ]] || continue
        vname="$(read_sysfs "$vnode/name")"
        dev_name="/dev/$(basename "$vnode")"
        dev_path="$(root_path "$dev_name")"

        # Check if node name indicates Face Authentication / IR
        is_ir_name="false"
        if [[ "${vname,,}" == *"face authentic"* || "${vname,,}" == *"ir"* || "${vname,,}" == *"infrared"* ]]; then
            is_ir_name="true"
        fi

        # Verify capture capability (exclude metadata-only nodes like /dev/video3)
        is_capture="false"
        if [[ -n "${FACELOCK_MOCK_V4L2:-}" && -r "${FACELOCK_MOCK_V4L2}/$(basename "$vnode")" ]]; then
            if grep -qE "GREY|Y16|Video Capture" "${FACELOCK_MOCK_V4L2}/$(basename "$vnode")"; then
                is_capture="true"
            fi
        elif command -v v4l2-ctl >/dev/null 2>&1 && [[ -e "$dev_path" ]]; then
            if v4l2-ctl -d "$dev_path" --list-formats-ext 2>/dev/null | grep -qE "GREY|Y16"; then
                is_capture="true"
            fi
        elif [[ "$is_ir_name" == "true" ]]; then
            # Without v4l2-ctl, pick the lowest-numbered matching node
            is_capture="true"
        fi

        if [[ "$is_ir_name" == "true" && "$is_capture" == "true" ]]; then
            IR_DEVICE="$dev_name"
            IR_DEVICE_NAME="$vname"
            if [[ -r "$dev_path" && -w "$dev_path" ]]; then
                IR_DEVICE_READABLE="true"
            elif [[ -e "$dev_path" ]]; then
                IR_DEVICE_READABLE="exists_restricted"
            fi
            break
        fi
    done
fi

HW_SUPPORTED="false"
if [[ "$DMI_MATCH" == "true" && "$CAMERA_USB_FOUND" == "true" ]]; then
    HW_SUPPORTED="true"
fi

case "$OUTPUT_FORMAT" in
    env)
        printf 'SYS_VENDOR=%q\n' "$SYS_VENDOR"
        printf 'PRODUCT_NAME=%q\n' "$PRODUCT_NAME"
        printf 'PRODUCT_SKU=%q\n' "$PRODUCT_SKU"
        printf 'DMI_MATCH=%q\n' "$DMI_MATCH"
        printf 'CAMERA_USB_ID=%q\n' "$CAMERA_USB_ID"
        printf 'CAMERA_USB_FOUND=%q\n' "$CAMERA_USB_FOUND"
        printf 'IR_DEVICE=%q\n' "$IR_DEVICE"
        printf 'IR_DEVICE_NAME=%q\n' "$IR_DEVICE_NAME"
        printf 'IR_DEVICE_READABLE=%q\n' "$IR_DEVICE_READABLE"
        printf 'HW_SUPPORTED=%q\n' "$HW_SUPPORTED"
        ;;
    json)
        python3 - "$SYS_VENDOR" "$PRODUCT_NAME" "$PRODUCT_SKU" "$DMI_MATCH" "$CAMERA_USB_ID" "$CAMERA_USB_FOUND" "$IR_DEVICE" "$IR_DEVICE_NAME" "$IR_DEVICE_READABLE" "$HW_SUPPORTED" <<'PY'
import json, sys
print(json.dumps({
    "sys_vendor": sys.argv[1],
    "product_name": sys.argv[2],
    "product_sku": sys.argv[3],
    "dmi_match": sys.argv[4] == "true",
    "camera_usb_id": sys.argv[5],
    "camera_usb_found": sys.argv[6] == "true",
    "ir_device": sys.argv[7],
    "ir_device_name": sys.argv[8],
    "ir_device_access": sys.argv[9],
    "supported": sys.argv[10] == "true",
}, indent=2))
PY
        ;;
    text)
        echo "Vendor: ${SYS_VENDOR:-unknown}"
        echo "Product: ${PRODUCT_NAME:-unknown} (SKU: ${PRODUCT_SKU:-unknown})"
        echo "Dynabook Portégé X40-J Match: $DMI_MATCH"
        echo "Chicony Camera ($CAMERA_USB_ID): $CAMERA_USB_FOUND"
        echo "IR Video Device: ${IR_DEVICE:-not found} (${IR_DEVICE_NAME:-n/a}, access: $IR_DEVICE_READABLE)"
        echo "Hardware Supported: $HW_SUPPORTED"
        ;;
esac

[[ "$HW_SUPPORTED" == "true" ]]
