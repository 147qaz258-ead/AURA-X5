"""FaceDetector: real face boxes from a JPEG frame.

Prefers OpenCV YuNet (cv2.FaceDetectorYN) when the ONNX model is present,
falls back to Haar cascades shipped with OpenCV. Both run on real frames only.
"""

from __future__ import annotations

import math
import os
import threading
from pathlib import Path
from typing import List, Optional

import cv2
import numpy as np

from .types import Face

DEFAULT_YUNET_PATHS = (
    "/opt/aura_x5/models/face_detection_yunet_2023mar.onnx",
    str(Path(__file__).resolve().parents[1] / "models" / "face_detection_yunet_2023mar.onnx"),
)


class FaceDetector:
    # Two-threshold design for a 4.67 fps UART camera: acquire a target at the
    # stricter lock threshold, keep tracking it at the looser keep threshold.
    # On soft 240x320 JPEG frames YuNet scores oscillate around 0.4-0.8 while
    # the user is clearly present; a single 0.5 cut both misses acquisitions
    # and drops valid tracks, which shows up as locked<->lost flapping.
    LOCK_THRESHOLD = 0.45
    KEEP_THRESHOLD = 0.35

    def __init__(self, yunet_path: Optional[str] = None, score_threshold: float = 0.5) -> None:
        self.backend = "none"
        self.score_threshold = score_threshold
        self.keep_threshold = max(0.1, min(self.LOCK_THRESHOLD - 0.1, score_threshold - 0.1))
        self._yunet = None
        self._haar = None
        self._input_size = (320, 240)
        self._model_path = ""
        self._lock = threading.Lock()

        path = yunet_path or os.environ.get("AURA_YUNET")
        if not path:
            for candidate in DEFAULT_YUNET_PATHS:
                if Path(candidate).exists():
                    path = candidate
                    break
        if path and Path(path).exists():
            try:
                self._yunet = cv2.FaceDetectorYN.create(
                    path, "", (320, 240), score_threshold, 0.3, 50
                )
                self.backend = "yunet"
                self._model_path = path
            except Exception as exc:
                print(f"[FaceDetector] YuNet load failed ({exc}); falling back to Haar", flush=True)
                self._yunet = None

        if self._yunet is None:
            cascade = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
            if cascade.exists():
                self._haar = cv2.CascadeClassifier(str(cascade))
                if not self._haar.empty():
                    self.backend = "haar"
                    self._model_path = str(cascade)

    @property
    def available(self) -> bool:
        return self.backend != "none"

    def detect(self, jpeg: bytes) -> List[Face]:
        if not jpeg or not self.available:
            return []
        arr = np.frombuffer(jpeg, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            return []
        return self.detect_bgr(img)

    def detect_bgr(self, img: np.ndarray, tracking: bool = False) -> List[Face]:
        if not self.available:
            return []
        h, w = img.shape[:2]
        threshold = self.keep_threshold if tracking else self.score_threshold
        with self._lock:
            if self._yunet is not None:
                if (w, h) != self._input_size:
                    self._yunet.setInputSize((w, h))
                    self._input_size = (w, h)
                _, faces = self._yunet.detect(img)
                out: List[Face] = []
                if faces is not None:
                    for f in faces:
                        fx, fy, fw, fh = f[:4]
                        score = float(f[-1])
                        if score < threshold:
                            continue
                        x0 = max(0, int(fx))
                        y0 = max(0, int(fy))
                        x1 = min(w, int(fx + fw))
                        y1 = min(h, int(fy + fh))
                        if x1 - x0 < 8 or y1 - y0 < 8:
                            continue
                        roll_deg = None
                        if len(f) >= 8:
                            ex1, ey1, ex2, ey2 = float(f[4]), float(f[5]), float(f[6]), float(f[7])
                            if ex1 <= ex2:
                                dx, dy = ex2 - ex1, ey2 - ey1
                            else:
                                dx, dy = ex1 - ex2, ey1 - ey2
                            if dx >= 4.0:
                                roll_deg = math.degrees(math.atan2(dy, dx))
                        out.append(Face(x0, y0, x1 - x0, y1 - y0, score, roll_deg=roll_deg))
                return out

            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            gray = cv2.equalizeHist(gray)
            rects = self._haar.detectMultiScale(
                gray, scaleFactor=1.15, minNeighbors=5, minSize=(28, 28)
            )
            return [Face(int(x), int(y), int(w), int(h), 0.9) for (x, y, w, h) in rects]

    def info(self) -> dict:
        return {
            "backend": self.backend,
            "model": self._model_path,
            "score_threshold": self.score_threshold,
        }
