import cv2
import numpy as np
import os
import time
BASE = os.path.expanduser("~/FaceLock-for-Dynabook")
DATA = os.path.expanduser("~/.local/share/aegis-face/face.npz")
THRESHOLD = 0.363
MAX_ATTEMPTS = 3
COOLDOWN = 30
CHALLENGE_TIMEOUT = 12
detector = cv2.FaceDetectorYN.create(BASE + "/models/face_detection_yunet_2023mar.onnx", "", (640,480), 0.8, 0.3, 5000)
recognizer = cv2.FaceRecognizerSF.create(BASE + "/models/face_recognition_sface_2021dec.onnx", "")
stored = np.load(DATA)["embedding"].astype(np.float32)
camera = cv2.VideoCapture(0)
if not camera.isOpened():
    print("ERROR: Webcam unavailable")
    raise SystemExit(1)
print("FACELOCK - PROTECTED TEST MODE")
print("Turn LEFT, then RIGHT. Press Q to exit.")
stage = "TURN LEFT"
challenge_start = time.time()
left_seen = False
verified = False
attempts = 0
cooldown_until = 0
try:
    while True:
        ok, frame = camera.read()
        if not ok: break
        now = time.time()
        detector.setInputSize((frame.shape[1], frame.shape[0]))
        _, faces = detector.detect(frame)
        label = "NO FACE DETECTED"
        color = (180,180,180)
        if now < cooldown_until:
            label = "COOLDOWN - WAIT"
            color = (0,0,255)
        elif faces is not None and len(faces) == 1:
            face = faces[0]
            x,y,w,h = face[:4].astype(int)
            points = face[4:14].reshape(5,2)
            offset = (points[2][0] - (x + w/2)) / max(w,1)
            aligned = recognizer.alignCrop(frame, face)
            feature = recognizer.feature(aligned).flatten()
            feature /= max(float(np.linalg.norm(feature)), 1e-12)
            score = float(np.dot(stored, feature))
            if score < THRESHOLD:
                label = "UNKNOWN FACE"
                color = (0,0,255)
                stage = "TURN LEFT"
                left_seen = False
                verified = False
                attempts += 1
                challenge_start = now
                if attempts >= MAX_ATTEMPTS:
                    cooldown_until = now + COOLDOWN
                    attempts = 0
            elif verified:
                label = "IDENTITY VERIFIED - MOTION CHECK PASSED"
                color = (0,255,0)
            else:
                if now - challenge_start > CHALLENGE_TIMEOUT:
                    attempts += 1
                    stage = "TURN LEFT"
                    left_seen = False
                    challenge_start = now
                    if attempts >= MAX_ATTEMPTS:
                        cooldown_until = now + COOLDOWN
                        attempts = 0
                if stage == "TURN LEFT" and offset < -0.10:
                    left_seen = True
                    stage = "TURN RIGHT"
                elif stage == "TURN RIGHT" and left_seen and offset > 0.10:
                    verified = True
                    attempts = 0
                label = "IDENTITY MATCH - " + ("MOTION CHECK PASSED" if verified else stage)
                color = (0,255,0) if verified else (0,255,255)
            cv2.rectangle(frame,(x,y),(x+w,y+h),color,2)
            cv2.circle(frame,tuple(points[2].astype(int)),4,(255,0,255),-1)
            cv2.putText(frame,f"{label} ({score:.3f})",(15,35),cv2.FONT_HERSHEY_SIMPLEX,0.5,color,2)
        else:
            cv2.putText(frame,label,(15,35),cv2.FONT_HERSHEY_SIMPLEX,0.7,color,2)
        cv2.putText(frame,f"Failed attempts: {attempts}/{MAX_ATTEMPTS}",(15,65),cv2.FONT_HERSHEY_SIMPLEX,0.5,(255,255,255),1)
        cv2.imshow("FaceLock - Protected Test",frame)
        if cv2.waitKey(1) & 0xFF == ord("q"): break
finally:
    camera.release()
    cv2.destroyAllWindows()
