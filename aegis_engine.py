import cv2
import numpy as np
import os
import time
import json

BASE = os.path.expanduser("~/FaceLock-for-Dynabook")
DATA = os.path.expanduser("~/.local/share/aegis-face/face.npz")
STATUS = os.path.expanduser("~/.local/share/aegis-face/status.json")
THRESHOLD = 0.363

detector = cv2.FaceDetectorYN.create(BASE + "/models/face_detection_yunet_2023mar.onnx", "", (640, 480), 0.5, 0.3, 5000)
recognizer = cv2.FaceRecognizerSF.create(BASE + "/models/face_recognition_sface_2021dec.onnx", "")
stored = np.load(DATA)["embedding"].astype(np.float32)

camera = cv2.VideoCapture(0)
if not camera.isOpened():
    raise SystemExit("ERROR: Webcam unavailable")

print("FaceLock background scanner started")
try:
    while True:
        ok, frame = camera.read()
        score = None
        face_count = 0
        if not ok:
            result = "CAMERA_ERROR"
        else:
            detector.setInputSize((frame.shape[1], frame.shape[0]))
            _, faces = detector.detect(frame)
            face_count = 0 if faces is None else len(faces)
            result = "NO_FACE" if face_count == 0 else "MULTIPLE_FACES" if face_count != 1 else "UNKNOWN_FACE"
            if face_count == 1:
                aligned = recognizer.alignCrop(frame, faces[0])
                feature = recognizer.feature(aligned).flatten()
                feature /= max(float(np.linalg.norm(feature)), 1e-12)
                score = round(float(np.dot(stored, feature)), 4)
                if score >= THRESHOLD:
                    result = "IDENTITY_MATCH_ONLY"
        with open(STATUS, "w") as f:
            json.dump({"status": result, "score": score, "faces": face_count, "time": time.time()}, f)
        time.sleep(0.15)
except KeyboardInterrupt:
    pass
finally:
    camera.release()
    with open(STATUS, "w") as f:
        json.dump({"status": "STOPPED", "score": None, "faces": 0, "time": time.time()}, f)
