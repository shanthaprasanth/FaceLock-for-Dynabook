# Hardware limitations

## Tested device

Toshiba Dynabook Portégé X40-J / CachyOS (Arch Linux):

- USB camera: Chicony Electronics `04f2:b6f0`, serial `0001`, bcdDevice `4.03`
- IR capture node: `/dev/video2`, `Web Camera - HD: Face Authentic`, USB interface `02`
- V4L2 pixel format: `GREY` (8-bit greyscale, Y8-style), `640x360`, ~15 FPS
- RGB node: `/dev/video0`, `MJPG`, `640x480`, ~30 FPS, USB interface `00`
- Pulsed IR illumination is visible as alternating dark/bright frame means

Hardware facts were verified with `v4l2-ctl`, `lsusb -v`, `udevadm`, sysfs, and
bounded live captures. Camera metadata is not hardware attestation.

## What this camera can support

- Local grayscale IR frame capture
- YuNet face detection and SFace embedding extraction
- Visual identity status with temporal confirmation in the unprivileged engine
- Weak 2D-IR research signals in the experimental PAD module

## What this camera cannot establish

- No depth stream, stereo pair, structured-light pattern, or ToF data
- No independently validated hardware liveness/PAD attestation
- No secure binding between a frame and a PAM conversation
- No proof that an observed face is physically present rather than a photo,
  replay, mask, or lookalike
- No calibrated false-accept or false-reject rate for physical attacks

Therefore:

- `Dynabook2DIRProvider` reports `UNAVAILABLE / PAD_UNAVAILABLE`.
- `TRUSTED_PAD_HARDWARE` is intentionally empty.
- The privileged worker hard-denies with `PAD_UNAVAILABLE`, even after a visual
  SFace match.
- The daemon denies any plain-text `ALLOW PAD_PASS` verifier output.
- Real-world FAR/FRR are **NOT MEASURED**.

## Future hardware requirements before face authentication could be considered

1. A depth or hardware-attested PAD channel with independently verified
   calibration and replay protection.
2. Root-owned capture/decision components with a protected evidence channel;
   software heuristics on user-captured frames are insufficient.
3. Physical attack testing (print, phone/monitor replay, masks, lookalikes)
   with measured FAR/FRR and documented sign-off.
4. Explicit opt-in and full PAM/fallback testing in a controlled environment.

Until those conditions are met, the correct result is `DENY` or `UNAVAILABLE`,
not a convenient `PASS`.
