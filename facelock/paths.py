"""Path resolution and non-destructive legacy data migration."""

import os
from pathlib import Path

from . import APP_NAME, PREFIX

_HOME = Path.home()

# Project directory is intentionally NOT renamed during phase 1.
PROJECT_DIR = Path(os.environ.get("FACELOCK_HOME", str(_HOME / "FaceLock-for-Dynabook")))

DATA_DIR = Path(os.environ.get("FACELOCK_DATA_DIR", str(_HOME / ".local/share" / PREFIX)))
CONFIG_DIR = Path(os.environ.get("FACELOCK_CONFIG_DIR", str(_HOME / ".config" / PREFIX)))
LEGACY_DATA_DIR = _HOME / ".local/share" / "aegis-face"

MODELS_DIR = PROJECT_DIR / "models"
DETECTOR_MODEL = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
RECOGNIZER_MODEL = MODELS_DIR / "face_recognition_sface_2021dec.onnx"

ENROLLMENT = DATA_DIR / "face-ir.npz"
LEGACY_ENROLLMENT = LEGACY_DATA_DIR / "face-ir.npz"

STATUS = DATA_DIR / "status-ir.json"
LEGACY_STATUS = LEGACY_DATA_DIR / "status-ir.json"
LEGACY_RGB_STATUS = LEGACY_DATA_DIR / "status.json"

CONFIG_FILE = CONFIG_DIR / "config.toml"
CAMERA_LEASE = DATA_DIR / "camera.lock"
MIGRATION_MARKER = DATA_DIR / ".migrated-from-aegis-face"

VENV_DIR = DATA_DIR / "venv"
BIN_DIR = PROJECT_DIR / "bin"
SERVICE_UNIT = CONFIG_DIR / f"{PREFIX}-ir.service"
SYSTEMD_USER_DIR = Path(os.environ.get("XDG_CONFIG_HOME", str(_HOME / ".config"))) / "systemd" / "user"


def ensure_dirs(include_bin=True, include_config=True):
    targets = [DATA_DIR]
    if include_config:
        targets.append(CONFIG_DIR)
    if include_bin:
        targets.append(BIN_DIR)
    for path in targets:
        path.mkdir(parents=True, exist_ok=True)


def migrate_legacy_data(copy_status=False):
    """Copy legacy enrollment into the FaceLock data directory.

    Never moves or deletes legacy files. Safe to call repeatedly.
    Returns a dict describing what happened.
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    result = {"enrollment": "unchanged", "status": "unchanged", "marker": "unchanged"}

    if ENROLLMENT.exists():
        result["enrollment"] = "already-present"
    elif LEGACY_ENROLLMENT.exists():
        ENROLLMENT.parent.mkdir(parents=True, exist_ok=True)
        ENROLLMENT.write_bytes(LEGACY_ENROLLMENT.read_bytes())
        result["enrollment"] = "copied"

    if not MIGRATION_MARKER.exists():
        MIGRATION_MARKER.parent.mkdir(parents=True, exist_ok=True)
        MIGRATION_MARKER.write_text(
            f"# {APP_NAME} migration marker\n"
            "# Legacy Aegis Face data was copied, never moved or deleted.\n"
        )
        result["marker"] = "created"

    if copy_status and LEGACY_STATUS.exists() and not STATUS.exists():
        STATUS.parent.mkdir(parents=True, exist_ok=True)
        STATUS.write_bytes(LEGACY_STATUS.read_bytes())
        result["status"] = "copied"

    return result
