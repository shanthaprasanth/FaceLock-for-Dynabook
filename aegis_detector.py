import cv2

model = "/home/shan/FaceLock-for-Dynabook/models/face_detection_yunet_2023mar.onnx"
detector = cv2.FaceDetectorYN.create(model, "", (640, 480), 0.8, 0.3, 5000)
camera = cv2.VideoCapture(0)

if not camera.isOpened():
    print("ERROR: Webcam unavailable")
    raise SystemExit(1)

print("FACELOCK - YUNET DETECTION ACTIVE")
print("Press Q to exit")

while True:
    success, frame = camera.read()
    if not success:
        print("Camera frame error")
        break
    detector.setInputSize((frame.shape[1], frame.shape[0]))
    result, faces = detector.detect(frame)
    if faces is not None:
        for face in faces:
            x, y, w, h = face[:4].astype(int)
            cv2.rectangle(frame, (x, y), (x+w, y+h), (0, 255, 0), 2)
            cv2.putText(frame, "FACE DETECTED", (x, max(y-10, 20)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
    cv2.imshow("FACELOCK - Face Detection", frame)
    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

camera.release()
cv2.destroyAllWindows()
