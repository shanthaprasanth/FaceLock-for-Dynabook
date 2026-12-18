# Presentation-Attack Detection (PAD) & Hardware Liveness Analysis

Date: 2026-12-18
Hardware: Toshiba Dynabook Portégé X40-J — Chicony IR Camera (`04f2:b6f0`, serial `0001`, USB interface `02`, `/dev/video2`)

---

## 1. Hardware Capability Investigation

Direct V4L2 and sysfs inspection of `/dev/video2` and `/dev/video3`:

- `/dev/video2`: `uvcvideo` capture device (`Web Camera - HD: Face Authentic`), `640x360`, pixel format `'GREY'` (8-bit Greyscale), 15.000 FPS, controls `region_of_interest_rectangle` and `region_of_interest_auto_ctrls` only. Live 10-frame capture confirmed alternating pulsed IR illumination (`~17.1` dark / `~35.0–39.4` bright frame means) and `auth/facelock_verify_worker.py --require-pad` returns `DENY PAD_UNAVAILABLE`.
- `/dev/video3`: `UVCH` (UVC Payload Header Metadata), standard kernel UVC metadata node.
- `/dev/video0`: `Web Camera - HD: Web Camera - H` (RGB webcam on interface `00`).

**Conclusion on hardware liveness:**
- The sensor produces a **single 2D 8-bit greyscale IR stream** with an alternating pulsed IR illuminator (bright ~35 mean / dark ~23 mean frames).
- There is **no depth stream**, **no stereo IR pair**, **no Time-of-Flight (ToF)** sensor, **no structured-light point cloud**, and **no cryptographic hardware liveness attestation** exposed via UVC/V4L2.

---

## 2. Attack Surface Evaluation

| Attack Vector | Vulnerability Assessment on 2D Pulsed IR | Mitigations Implemented | Residual Risk |
|---|---|---|---|
| **Printed-photo attacks** | High risk. Paper/matte prints reflect 850/940nm IR light under the laptop's pulsed IR emitter, producing bright 2D facial textures that YuNet/SFace can match. | None sufficient in software. (Brightness modulation from IR pulse also illuminates paper.) | **UNMITIGATED** without 3D depth or validated IR-albedo/active-challenge PAD. |
| **Phone-screen replay** | Moderate-to-high risk. Backlit LCD/OLED screens emit minimal IR, so an unlit screen often appears dark, *unless* illuminated externally or by the laptop's IR LED reflecting off glass/screen layers or using IR-capable displays. | `MIN_FRAME_MEAN = 28.0` rejects dark unlit frames, but is **not** a security boundary. | **HIGH RISK** under external IR illumination or reflective replay. |
| **Video replay** | High risk. Replayed video on an IR-illuminated or IR-emitting target defeats static-frame checks and blink/motion checks. | None sufficient in 2D IR. | **UNMITIGATED**. |
| **3D Mask attacks** | Critical risk. Realistic silicone/resin/3D-printed masks reflect pulsed IR similarly to skin and defeat blink/motion/2D-texture heuristics. | None on 2D IR hardware. | **UNMITIGATED**. |
| **Lookalike / twin attacks** | High risk. SFace cosine threshold `0.70` was tuned for visual continuity on one user, not calibrated for FAR/FRR against lookalikes or twins. | Strict `N=5` consecutive frames + threshold `0.70`, still uncalibrated for security FAR. | **UNMITIGATED** without FAR/FRR validation. |
| **Sensor injection** | Untrusted user could create `v4l2loopback` or swap `/dev/videoN` indices or forge `status-ir.json`. | Root helper ignores `status-ir.json`, reads `/dev/v4l/by-path/...`, verifies `udevadm` (`04f2:b6f0`, serial `0001`, interface `02`), verifies `GREY 640x360`, uses root `/run/facelock/camera.lock`. | Mitigated against unprivileged users; root/kernel compromise remains out of scope. |
| **Camera substitution** | Plugging in an RGB webcam or attacker-controlled USB device. | Root helper rejects non-`04f2:b6f0` / wrong-interface / non-`GREY` devices. | Programmable USB hardware spoofing descriptors could impersonate `04f2:b6f0` (no cryptographic device attestation). |

---

## 3. Why Heuristic "Liveness" Is Rejected

FaceLock **explicitly refuses** to treat any of the following as PAD:
- IR pulse brightness differences (`frame_mean` >= 28 vs < 28) — an IR LED illuminates paper/masks equally.
- Face detection or landmark presence — triggers on photos, screens, and masks.
- Eye blink detection or head-nod heuristics — trivially defeated by video replay or cut-out photo masks.
- Repeated SFace matches or EMA smoothing — measures similarity over time, not physical aliveness.

---

## 4. Security Decision & Policy

1. **Software-only PAD on this 2D IR camera is NOT reliable enough for unattended screen unlock.**
2. `auth.conf` defaults to `enabled = false` and `require_pad = true`.
3. `facelock-authd` and `facelock_verify_worker.py` **fail closed** (`DENY PAD_UNAVAILABLE` / `DENY DISABLED`) whenever `require_pad = true` because this hardware lacks validated PAD.
4. `facelock/security.py` keeps `FACE_AUTH_ENABLED = False` and always returns `DENY`.
5. Fingerprint (`pam_fprintd.so`) and password authentication remain the only active authentication mechanisms.
