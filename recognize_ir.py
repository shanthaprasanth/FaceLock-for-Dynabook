import cv2
import numpy as np
import time
import os

BASE = "/home/shan/FaceLock-for-Dynabook"
MODEL = BASE + "/models"
DATA = "/home/shan/.local/share/aegis-face/face-ir.npz"

CAMERA_INDEX = 2
THRESHOLD = 0.70
VERIFY_WINDOW_SECONDS = 3.0
MIN_MATCHES_IN_WINDOW = 5
NO_FACE_GRACE_SECONDS = 1.0
MIN_FRAME_MEAN = 28.0
DETECTOR_INPUT = (640, 360)

detector = cv2.FaceDetectorYN.create(
    os.path.join(MODEL, "face_detection_yunet_2023mar.onnx"),
    "",
    DETECTOR_INPUT,
    0.6,
    0.3,
    5000,
)
recognizer = cv2.FaceRecognizerSF.create(
    os.path.join(MODEL, "face_recognition_sface_2021dec.onnx"),
    "",
)

stored = np.load(DATA)["embedding"].astype(np.float32)
stored /= max(float(np.linalg.norm(stored)), 1e-12)

camera = cv2.VideoCapture(CAMERA_INDEX)
camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)
camera.set(cv2.CAP_PROP_FPS, 15)
if not camera.isOpened():
    raise SystemExit("IR CAMERA FAILED")

print("FaceLock IR recognition test. Press ESC to exit.")
print("This is a local visual test only (not PAM authentication).")

match_times = []
last_good_face_time = 0.0
last_identity_time = 0.0
ema_score = None


def prune(now):
    cutoff = now - VERIFY_WINDOW_SECONDS
    while match_times and match_times[0] < cutoff:
        match_times.pop(0)


try:
    while True:
        ok, frame = camera.read()
        if not ok or frame is None:
            time.sleep(0.05)
            continue

        now = time.monotonic()
        gray = frame[:, :, 0] if len(frame.shape) == 3 else frame
        frame_mean = float(gray.mean())
        bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)

        label = "NO_FACE"
        color = (180, 180, 180)
        score = None

        if frame_mean < MIN_FRAME_MEAN:
            prune(now)
            if now - last_identity_time <= 1.5 and len(match_times) >= MIN_MATCHES_IN_WINDOW:
                label = "IDENTITY_MATCH (holding)"
                color = (0, 255, 0)
            elif now - last_good_face_time <= NO_FACE_GRACE_SECONDS and match_times:
                label = "VERIFYING (IR pulse skipped)"
                color = (0, 255, 255)
            else:
                label = "WAITING FOR IR FRAME"
                color = (180, 180, 180)
        else:
            detector.setInputSize((bgr.shape[1], bgr.shape[0]))
            _, faces = detector.detect(bgr)
            face_count = 0 if faces is None else len(faces)

            if face_count == 0:
                prune(now)
                if now - last_good_face_time <= NO_FACE_GRACE_SECONDS and match_times:
                    label = "VERIFYING"
                    color = (0, 255, 255)
                else:
                    match_times.clear()
                    ema_score = None
                    label = "NO_FACE"
                    color = (180, 180, 180)
            elif face_count > 1:
                match_times.clear()
                ema_score = None
                label = "MULTIPLE_FACES"
                color = (0, 0, 255)
            else:
                face = faces[0]
                x, y, w, h = face[:4].astype(int)
                cv2.rectangle(bgr, (x, y), (x + w, y + h), (0, 255, 255), 2)
                aligned = recognizer.alignCrop(bgr, face)
                feature = recognizer.feature(aligned).flatten().astype(np.float32)
                feature /= max(float(np.linalg.norm(feature)), 1e-12)
                score = float(np.dot(stored, feature))
                ema_score = score if ema_score is None else (0.25 * score + 0.75 * ema_score)
                last_good_face_time = now

                if score >= THRESHOLD:
                    match_times.append(now)
                    prune(now)
                    if len(match_times) >= MIN_MATCHES_IN_WINDOW:
                        last_identity_time = now
                        label = "IDENTITY_MATCH"
                        color = (0, 255, 0)
                    else:
                        label = "VERIFYING"
                        color = (0, 255, 255)
                else:
                    prune(now)
                    if now - last_identity_time <= 1.5 and len(match_times) >= MIN_MATCHES_IN_WINDOW:
                        label = "IDENTITY_MATCH (holding)"
                        color = (0, 255, 0)
                    elif match_times:
                        label = "VERIFYING"
                        color = (0, 255, 255)
                    else:
                        label = "UNKNOWN"
                        color = (0, 165, 255)

        cv2.putText(bgr, f"State: {label}", (15, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.65, color, 2)
        cv2.putText(bgr, f"score={score:.3f}" if score is not None else "score=-", (15, 58), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.putText(bgr, f"ema={ema_score:.3f}" if ema_score is not None else "ema=-", (15, 82), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.putText(bgr, f"matches={len(match_times)}/{MIN_MATCHES_IN_WINDOW} mean={frame_mean:.1f}", (15, 106), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
        cv2.putText(bgr, "Local test only - not PAM auth", (15, 132), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1)
        cv2.imshow("FaceLock - IR Recognition Test", bgr)
        if cv2.waitKey(1) & 0xFF == 27:
            break
finally:
    camera.release()
    cv2.destroyAllWindows()
