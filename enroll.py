import cv2
import numpy as np
import os

MODEL = os.path.expanduser("~/FaceLock-for-Dynabook/models/face_detection_yunet_2023mar.onnx")
RECOGNIZER = os.path.expanduser("~/FaceLock-for-Dynabook/models/face_recognition_sface_2021dec.onnx")
OUTPUT = os.path.expanduser("~/.local/share/aegis-face/face.npz")

detector = cv2.FaceDetectorYN.create(MODEL, "", (640, 480), 0.8, 0.3, 5000)
recognizer = cv2.FaceRecognizerSF.create(RECOGNIZER, "")
camera = cv2.VideoCapture(0)
samples = []
TARGET = 10

if not camera.isOpened():
    print("ERROR: Webcam unavailable")
    raise SystemExit(1)

print("FACELOCK - ENROLLMENT")
print("Press SPACE to capture each sample.")
print("Press Q to cancel.")

while True:
    ok, frame = camera.read()
    if not ok:
        print("Camera error")
        break

    detector.setInputSize((frame.shape[1], frame.shape[0]))
    _, faces = detector.detect(frame)

    if faces is not None:
        for face in faces:
            x, y, w, h = face[:4].astype(int)
            cv2.rectangle(frame, (x,y), (x+w,y+h), (0,255,0), 2)

    cv2.putText(frame, f"Samples: {len(samples)}/{TARGET}", (15,30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0,255,0), 2)
    cv2.putText(frame, "SPACE: Capture | Q: Quit", (15,60), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255,255,255), 2)
    cv2.imshow("FaceLock - Enrollment", frame)

    key = cv2.waitKey(1) & 0xFF

    if key == ord("q"):
        break

    if key == 32:
        if faces is None or len(faces) != 1:
            print("Please ensure exactly one face is visible.")
            continue
        aligned = recognizer.alignCrop(frame, faces[0])
        feature = recognizer.feature(aligned).flatten()
        feature = feature / np.linalg.norm(feature)
        samples.append(feature)
        print(f"Captured sample {len(samples)}/{TARGET}")

        if len(samples) >= TARGET:
            average = np.mean(samples, axis=0)
            average = average / np.linalg.norm(average)
            np.savez_compressed(OUTPUT, embedding=average)
            print("ENROLLMENT SUCCESSFUL!")
            print("Saved facial embedding:", OUTPUT)
            break

camera.release()
cv2.destroyAllWindows()
