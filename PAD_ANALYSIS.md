# Presentation-Attack Detection (PAD) & Hardware Liveness Analysis

Date: 2026-12-18
Host: Toshiba Dynabook Portégé X40-J (CachyOS / Arch Linux, kernel `7.3.8-1-cachyos`)
Internal Camera: Chicony Electronics Co., Ltd Web Camera - HD (`04f2:b6f0`, serial `0001`, bcdDevice `4.03`)

---

## 1. Exhaustive Hardware Investigation

Direct inspection via `lsusb -v -d 04f2:b6f0`, `v4l2-ctl --all --list-formats-ext --list-ctrls-menus`, `media-ctl -p`, `udevadm`, `lsmod`, and `/sys/bus/iio/devices/`:

- **USB Topology (`04f2:b6f0`, USB 2.01 High Speed):**
  - **Interface 0/1 (`/dev/video0`, `/dev/video1`, `/dev/media0`):** RGB webcam (`Web Camera - HD: Web Camera - H`), `YUYV` / `MJPG` up to `1280x720` @ 30 FPS, `UVCH` metadata on `/dev/video1`.
  - **Interface 2/3 (`/dev/video2`, `/dev/video3`, `/dev/media1`):** IR camera (`Web Camera - HD: Face Authentic`), UVC `1.50`, single uncompressed format `GREY` (`{00000032-0002-0010-8000-00aa00389b71}`, 8-bit greyscale, `640x360` @ 15.000 FPS, `230400` bytes/frame), `UVCH` metadata on `/dev/video3`.
  - **Interface 4:** DFU (`Device Firmware Update`).
- **V4L2 Controls on `/dev/video2`:** Only `region_of_interest_rectangle` and `region_of_interest_auto_ctrls`. No depth controls, no exposure/emitter calibration API.
- **UVC Extension Units on Interface 2:**
  - `bUnitID 11` (`{45b5da73-23c1-4a3d-a368-610f078c4397}`, `bNumControls=0`)
  - `bUnitID 10` (`{1229a78c-47b4-4094-b0ce-db07386fb938}`, `bNumControls=2`)
  - `bUnitID 14` (`{0f3f95dc-2632-4c4e-92c9-a04782f43bc8}`, `bNumControls=2`)
- **Media Controller (`/dev/media1`):** Single sensor `Camera 9` -> `Extension 11` -> `Extension 10` -> `Extension 14` -> `/dev/video2`.
- **IIO / Depth / ToF / Stereo Check:** `/sys/bus/iio/devices/` is empty; no `librealsense`, `Z16`/`D16` depth nodes, stereo IR pair, structured-light point cloud, or hardware-signed liveness attestation exist.
- **IR Illumination Behavior:** Live capture confirmed alternating pulsed IR LED (`~17.1` dark / `~35.0–39.4` bright frame means). Pulsed IR illuminates printed paper, silicone masks, and external objects identically to skin and does **not** prove liveness.

**Hardware Verdict:** The internal `04f2:b6f0` camera is a **single 2D 8-bit greyscale IR sensor**. It cannot physically measure 3D depth or provide hardware-backed liveness attestation.

---

## 2. PAD Approaches Evaluation

| Approach | Attacks Detected | Attacks Not Reliably Detected | Supporting Evidence / Basis | Hardware Requirements | Linux Compatibility | Known Weaknesses |
|---|---|---|---|---|---|---|
| **1. Passive IR-based PAD** | Unlit/dim backlit LCD/OLED phone & monitor screens (minimal IR emission). | Printed photos (reflect 850/940nm IR), 3D masks, externally IR-lit screens. | Live capture & `PAD_ANALYSIS` tests on `/dev/video2`: paper & masks reflect the laptop's IR LED. | Single 2D IR camera (`04f2:b6f0`). | Native (`uvcvideo` / V4L2 `GREY`). | Easily bypassed by printed photo or external IR light; `MIN_FRAME_MEAN` is not a security boundary. |
| **2. Texture & Reflection Analysis** (e.g., MiniFASNet / Fourier spectrum) | Low-res printed paper moiré/halftone, low-DPI screen pixel grids in RGB. | High-DPI 4K screens, realistic 3D silicone/resin masks, 8-bit 640x360 IR prints. | Literature & Silent-Face-Anti-Spoofing evaluations show 2D CNNs fail on unseen materials & 3D masks. | High-res RGB or multi-spectral camera. | Python/ONNX (`onnxruntime` / OpenCV DNN). | Domain shift under lighting/angle changes; ineffective on 640x360 8-bit IR; not security-grade alone. |
| **3. Temporal Consistency** | Static single-frame injection or frozen camera feed. | Recorded video replay, animated deepfakes, held-up photos with natural hand tremor. | Multi-frame matching (`N=5`) only measures embedding stability over time. | Any video stream. | Native. | Cannot distinguish a replayed video or moving printed photo from a live face. |
| **4. Motion-based Checks** (blink / head nod) | Completely static printed photo without cutouts. | Recorded video replay on phone/monitor, cut-out eye/mouth photo masks, 3D masks. | Standard biometric PAD literature (ISO/IEC 30107-3). | Any 2D camera. | Native. | Trivially defeated by video replay; high user friction and FRR. |
| **5. Depth-based PAD (Stereo IR)** | Printed photos, phone/tablet/monitor replay, flat video replay. | High-fidelity 3D silicone/resin masks unless paired with active IR texture/reflectance. | Active stereo disparity measures 3D nose/cheek relief (>18mm span vs flat <5mm plane). | Dual IR sensors + IR projector (e.g., Intel RealSense D435). | `librealsense2` / V4L2 `Z16`. | Vulnerable to 3D-printed/silicone masks without additional material/subsurface checks; needs calibration. |
| **6. Structured-Light PAD** | Printed photos, screen replays, low-detail masks. | High-detail 3D masks matching facial geometry (unless paired with IR skin reflectance). | Dot-pattern deformation yields dense 3D geometry (used in Apple Face ID / Orbbec Astra). | IR dot projector + calibrated IR camera. | Orbbec SDK / OpenNI2 / V4L2. | Ambient sunlight interference outdoors; requires per-device factory calibration. |
| **7. Time-of-Flight (ToF) PAD** | Printed photos, screen replays, flat cut-outs. | Precision 3D silicone/resin masks without spectral/albedo verification. | Direct phase-shift / pulse-time distance per pixel (mm accuracy). | Modulated IR emitter + ToF sensor (e.g., Orbbec Femto Bolt). | Orbbec SDK v2 / Linux USB3. | Multi-path interference, higher cost/power, 3D mask risk without multi-modal fusion. |
| **8. Hardware-Backed Liveness Attestation** | Photos, screen/video replays, 3D masks (when certified to ISO 30107-3 Level 2). | Supply-chain / physical device tampering if host USB bus is untrusted without crypto pairing. | Dedicated on-device ASIC/RTOS + active IR stereo + NN (e.g., Intel RealSense ID F455). | Self-contained biometric module with onboard secure enclave. | `RealSenseID` C++ SDK on Linux. | Closed firmware/enclave; requires explicit host-device pairing/key verification. |

---

## 3. PAD Provider Architecture (`facelock/pad.py`)

FaceLock implements a fail-closed PAD subsystem integrated with `auth/facelock_verify_worker.py`, `facelock/security.py`, and `facelock/cli.py`:

- **Provider Discovery & Capabilities (`discover_pad_providers`, `PadCapabilities`):** Probes hardware and reports `hardware_supported`, `validated`, modalities, and blocker reason.
- **Evidence Validation (`validate_evidence`):** Rejects missing, empty, stale (`> 5s`), future-skewed (`> 500ms`), non-finite (`NaN`/`Inf`), or all-zero frames.
- **Result Validation (`validate_pad_result`):** Enforces fail-closed invariant — any `PASS` from an unverified provider (`validated=False`) is coerced to `DENY` (`UNVERIFIED_PROVIDER`).
- **Timeout & Failure Handling (`evaluate_pad`):** Bounds `timeout_ms` (`100..10000` ms), catches `TimeoutError` and driver/provider exceptions, and emits structured `facelock.pad` audit logs without logging raw biometric data.
- **CLI Inspection:** `facelock pad-check --json` and `facelock diag` report live provider capabilities and PAD decision.

---

## 4. Compatible External Linux PAD Hardware Research

| Hardware Model | Linux Driver & SDK Support | Linux API Compatibility | PAD Capabilities | Independent Evidence | Known Spoofing Limitations | Approx. Indian Availability & Price |
|---|---|---|---|---|---|---|
| **Intel RealSense ID F455** *(Recommended for auth)* | `uvcvideo` / USB CDC + open-source `RealSenseID` C++ SDK (Linux x86_64/ARM) | C++ SDK (`RealSenseID::FaceAuthenticator`), host pairing | Built-in active IR stereo + onboard NN PAD inside RTOS enclave | Designed for **iBeta ISO/IEC 30107-3 Level 2** PAD compliance | Closed firmware; host-to-device pairing required to prevent USB substitution | ~₹12,400 – ₹23,500 INR (IndiaMART / robotics importers; stock fluctuates) |
| **Intel RealSense D435 / D435i** | Kernel `uvcvideo` + `librealsense2` (Arch/Ubuntu packages) | C++ / Python (`pyrealsense2`), V4L2 `Z16` | Raw active IR stereo depth + RGB (no built-in PAD) | Raw depth only; **not** independently PAD-certified out-of-the-box | Vulnerable to realistic 3D masks unless paired with custom anti-spoofing NN | ~₹35,000 – ₹53,000 INR (Robu.in, Robocraze, MG Super Labs) |
| **Intel RealSense D415** | Kernel `uvcvideo` + `librealsense2` | C++ / Python (`pyrealsense2`), V4L2 `Z16` | Raw active IR stereo depth (rolling shutter, higher close-range precision) | Raw depth only; **not** PAD-certified | Same as D435; slower rolling shutter under motion | ~₹31,000 – ₹33,000 INR (Robu.in, MG Super Labs, Fab.to.Lab) |
| **Orbbec Astra 2 / Femto Bolt** | `OrbbecSDK` v2 (native Linux x86_64/ARM, ROS2) | C++ / Python (`pyorbbecsdk`), UVC | Astra 2: structured light; Femto Bolt: iToF depth + RGB (no built-in PAD) | Raw depth/IR only; requires third-party or custom PAD | 3D masks without IR reflectance/NN fusion | Astra+: ~₹20,000–₹30,000; Astra 2: ~₹49,000–₹60,000; Femto Bolt: ~₹66,000–₹72,000 INR (Robu.in, DigiKey India, IndiaMART) |
| **Luxonis OAK-D / OAK-D Pro** | `libusb` + `DepthAI` SDK (native Linux C++/Python) | Python/C++ `depthai` | Stereo depth + onboard VPU (Myriad X) for custom PAD models (Pro adds IR dot projector) | Raw depth + VPU; **not** PAD-certified out-of-the-box | Depends entirely on user-deployed PAD model | OAK-D Lite: ~₹18,000–₹25,000; OAK-D Pro: ~₹36,000–₹63,000 INR (Robu.in, IndiaMART) |

*Note: No hardware was purchased. Prices are approximate Indian distributor ranges subject to stock, GST, and import duties.*

---

## 5. PAD Attack Evaluation Framework (`facelock/pad_eval.py`)

`facelock/pad_eval.py` provides a reproducible evaluation harness that strictly separates **synthetic** (`DatasetOrigin.SYNTHETIC`) from **physical** (`DatasetOrigin.PHYSICAL`) datasets and never fabricates metrics:

### Measured Synthetic Evaluation Results (`tests/test_pad.py`)

| Provider Under Test | Dataset Origin | Cases | Printed Photo | Phone Replay | Monitor Replay | Video Replay | Stale / Forged Evidence | Measured FAR | Measured FRR |
|---|---|---|---|---|---|---|---|---|---|
| `Dynabook2DIRProvider` (`/dev/video2`) | `synthetic` (7 cases) | 7 | `UNAVAILABLE` (DENY) | `UNAVAILABLE` (DENY) | `UNAVAILABLE` (DENY) | `UNAVAILABLE` (DENY) | `FAIL` (DENY) | **0.0** (0/6) | **1.0** (1/1, fail-closed) |
| `DepthGeometryPadProvider(validated_sensor=True)` (simulated depth) | `synthetic` (7 cases) | 7 | `PAD_FAILED` (DENY) | `PAD_FAILED` (DENY) | `PAD_FAILED` (DENY) | `PAD_FAILED` (DENY) | `FAIL` (DENY) | **0.0** (0/6) | **0.0** (0/1) |
| **Physical Attack Dataset** | `physical` | 0 | `NOT_MEASURED` | `NOT_MEASURED` | `NOT_MEASURED` | `NOT_MEASURED` | `NOT_MEASURED` | `NOT_MEASURED` | `NOT_MEASURED` |

---


## 5b. Experimental 2D-IR Software PAD (2026-12-20, non-authenticating)

Implemented as **EXPERIMENTAL** (`facelock/experimental_pad/`): randomized challenge planning, temporal frozen/repeated-frame detection, 5-point landmark motion/blink/pose proxies, optical-flow consistency (when OpenCV available), IR intensity/pulse-aware stats, texture/frequency heuristics, and conservative fusion.

- **What it can do:** provide weak spoof-suspicion/quality signals and detect obvious static/frozen synthetic cases; report diagnostics/benchmark via CLI.
- **What it cannot do:** prove liveness on 2D IR; defeat adaptive video replay, 3D masks, or real-time deepfake injection; replace hardware PAD.
- **Security boundary:** output is non-authenticating (`authenticates=False`), never accepted by PAM/C daemon, and cannot enable face login.
- **Measured:** synthetic evaluator + local in-memory benchmark only. **Physical FAR/FRR = NOT MEASURED**.
- **Real-camera adapter (2026-12-21):** `facelock/experimental_pad/capture.py`
  converts genuine `/dev/video2` GREY 640x360 frames into `FrameObservation`
  objects with monotonic timestamps/indices and YuNet 5-point landmarks. A short
  live run captured 10 valid observations (5 face detections, no drops/errors)
  and returned `EXPERIMENTAL_PAD_PASS` with `authenticates=false`. A final
  2026-12-21 bounded run captured 8/8 valid observations (4 face detections),
  with camera init `169.410 ms`, read-wait `71.575 ms/frame`, and
  frame-processing `23.193 ms/frame`; the decision was again `EXPERIMENTAL_PAD_PASS
  / EXPERIMENTAL_SIGNALS_CONSISTENT` with `authenticates=false`. This only
  confirms the engineering pipeline works; pulsed IR and 2D texture variation
  are NOT liveness proof. Physical FAR/FRR remain NOT MEASURED.

## 6. Final PAD Acceptance Criteria & Hardware Blocker

| Criterion | Status | Notes |
|---|---|---|
| 1. PAD architecture implemented | **COMPLETE** | `facelock/pad.py`, `facelock/pad_eval.py`, CLI `pad-check`, `diag` integration |
| 2. Genuine hardware-backed / validated PAD provider | **BLOCKED BY HARDWARE** | Internal `04f2:b6f0` is 2D `GREY` IR only; requires external hardware (e.g., Intel RealSense ID F455) |
| 3. Evidence validated before authentication | **COMPLETE** | `validate_evidence()` + `auth/facelock_verify_worker.py` |
| 4. Unsupported hardware fails closed | **COMPLETE** | `Dynabook2DIRProvider` & `facelock_verify_worker.py --require-pad` return `DENY PAD_UNAVAILABLE` |
| 5. PAD attack tests documented | **COMPLETE** | `facelock/pad_eval.py` + `tests/test_pad.py` |
| 6. Security tests pass | **COMPLETE** | `./tests/run_all.sh` passes (112 unit/integration + 12 legacy + C `test_protocol`) |
| 7. Limitations documented | **COMPLETE** | Documented in Sections 1, 2, 4, and 5 |
| 8. No face login without validated PAD | **COMPLETE** | `FACE_AUTH_ENABLED = False`, deny-only C protocol (no ALLOW result), `auth.conf.example` has `enabled = false`, `require_pad = true` |

**Exact Hardware Blocker:** Toshiba Dynabook Portégé X40-J internal IR camera (`04f2:b6f0` interface `02`) lacks 3D depth, stereo IR, Time-of-Flight, structured light, and hardware liveness attestation.
**Recommended Hardware Acquisition:** **Intel RealSense ID F455** (standalone USB peripheral with onboard active IR stereo + RTOS PAD enclave, Linux `RealSenseID` C++ SDK support).
