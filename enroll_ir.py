import cv2
import numpy as np
import os
import time

BASE = os.path.expanduser("~/FaceLock-for-Dynabook")
MODEL = BASE + "/models/face_detection_yunet_2023mar.onnx"
RECOGNIZER = BASE + "/models/face_recognition_sface_2021dec.onnx"
OUTPUT = os.path.expanduser("~/.local/share/aegis-face/face-ir.npz")

CAMERA_INDEX = 2
TARGET = 15
MIN_FRAME_MEAN = 28.0
DETECTOR_INPUT = (640, 360)

os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)

detector = cv2.FaceDetectorYN.create(MODEL, "", DETECTOR_INPUT, 0.6, 0.3, 5000)
recognizer = cv2.FaceRecognizerSF.create(RECOGNIZER, "")
camera = cv2.VideoCapture(CAMERA_INDEX)
camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)
camera.set(cv2.CAP_PROP_FPS, 15)

samples = []

if not camera.isOpened():
    raise SystemExit("ERROR: IR camera unavailable")

print("FACELOCK - IR ENROLLMENT")
print("Look directly at the IR camera. Press SPACE to capture a sample.")
print("Press Q to cancel.")
print("Note: Dark pulsed IR frames are ignored automatically.")

try:
    while True:
        ok, frame = camera.read()
        if not ok or frame is None:
            time.sleep(0.05)
            continue

        gray = frame[:, :, 0] if len(frame.shape) == 3 else frame
        frame_mean = float(gray.mean())
        bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        detector.setInputSize((bgr.shape[1], bgr.shape[0]))
        _, faces = detector.detect(bgr)

        display = bgr.copy()
        face_count = 0 if faces is None else len(faces)
        status = "READY" if frame_mean >= MIN_FRAME_MEAN else "WAIT (IR pulse/frame dark)"

        if faces is not None:
            for face in faces:
                x, y, w, h = face[:4].astype(int)
                cv2.rectangle(display, (x, y), (x + w, y + h), (0, 255, 0), 2)

        cv2.putText(display, f"IR Samples: {len(samples)}/{TARGET}", (15, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
        cv2.putText(display, f"Faces: {face_count}  Mean: {frame_mean:.1f}", (15, 58), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
        cv2.putText(display, status, (15, 84), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
        cv2.putText(display, "SPACE: Capture | Q: Quit", (15, 112), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
        cv2.imshow("FaceLock - IR Enrollment", display)

        key = cv2.waitKey(1) & 0xFF
        if key == ord("q"):
            break
        if key == 32:
            if frame_mean < MIN_FRAME_MEAN:
                print("Skipped: frame is a dark IR pulse. Wait for a bright frame.")
                continue
            if faces is None or len(faces) != 1:
                print("Please ensure exactly one face is visible.")
                continue
            aligned = recognizer.alignCrop(bgr, faces[0])
            feature = recognizer.feature(aligned).flatten().astype(np.float32)
            norm = float(np.linalg.norm(feature))
            if norm < 1e-9:
                print("Skipped: invalid embedding.")
                continue
            feature /= norm
            samples.append(feature)
            print(f"Captured IR sample {len(samples)}/{TARGET}")
            if len(samples) >= TARGET:
                average = np.mean(samples, axis=0).astype(np.float32)
                avg_norm = float(np.linalg.norm(average))
                if avg_norm < 1e-9:
                    raise SystemExit("ERROR: Averaged embedding is invalid")
                average /= avg_norm
                np.savez_compressed(OUTPUT, embedding=average)
                print("IR ENROLLMENT SUCCESSFUL:", OUTPUT)
                break
finally:
    camera.release()
    cv2.destroyAllWindows()
