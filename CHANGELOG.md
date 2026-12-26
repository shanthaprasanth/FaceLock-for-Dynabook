# Changelog

All notable changes to **FaceLock-for-Dynabook** will be documented in this file.

## [0.1.0] - 2026-12-26

### Added
- Initial release of **FaceLock-for-Dynabook** for Dynabook Portégé X40-J (`PPH13G`, Chicony USB `04f2:b6f0`).
- OS detection (`scripts/detect-os.sh`) supporting CachyOS, Arch Linux, Fedora, openSUSE, Debian, and Ubuntu.
- Hardware & dynamic IR camera detection (`scripts/detect-hardware.sh`).
- Display manager detection (`scripts/detect-display-manager.sh`) for `greetd` (including Noctalia Greeter), `GDM`, and `SDDM`.
- Idempotent PAM parser and manager (`facelock/pam_manager.py`) with backup/restore (`scripts/backup.sh`, `scripts/restore.sh`) and SHA-256 external-edit protection.
- Main installer (`install.sh`) with compatibility report, `--dry-run`, `--check`, and automatic rollback on failure.
- Safe uninstaller (`uninstall.sh`) with `--dry-run` and `--force`.
- Mocked automated test suite (`tests/run_tests.py`).
