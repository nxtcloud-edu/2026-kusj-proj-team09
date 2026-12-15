"""YuNet(OpenCV `FaceDetectorYN`) 얼굴 탐지. `FACE` 유형 다각형만 반환한다.

모델 `face_detection_yunet_2023mar.onnx`(약 230KB)는 커밋하지 않는다. 경로는 `MODEL_DIR/face/`이고
내려받는 방법은 lambda-worker/README.md를 본다. 모델이 없으면 `FileNotFoundError`를 낸다.

탐지 박스는 중심 기준 10% 넓혀 이미지 경계 안으로 자른다. 큰 이미지는 변 길이 1280px로 줄여서 탐지한 뒤
원래 좌표로 되돌린다. 이미지는 읽기만 하고 수정하지 않는다.
"""

from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np

FACE_TYPE = "FACE"
SOURCE_FACE = "FACE"
EXPAND_RATIO = 0.10
SCORE_THRESHOLD = 0.7
MAX_SIDE = 1280
MODEL_NAME = "face_detection_yunet_2023mar.onnx"

_DETECTOR = None  # YuNet ONNX 모델만 캐싱한다. 입력 이미지는 담지 않는다.


def model_path() -> Path:
    return Path(os.environ.get("MODEL_DIR", "lambda-worker/models")) / "face" / MODEL_NAME


def get_detector():
    """`FaceDetectorYN`을 만든다(최초 1회)."""
    global _DETECTOR
    if _DETECTOR is None:
        path = model_path()
        if not path.is_file():
            raise FileNotFoundError("FACE_MODEL_MISSING")
        _DETECTOR = cv2.FaceDetectorYN.create(
            str(path), "", (320, 320), SCORE_THRESHOLD, 0.3, 5000
        )
    return _DETECTOR


def expand_box(
    x: float, y: float, w: float, h: float, ratio: float, width: int, height: int
) -> list[list[float]]:
    """중심 기준으로 `ratio`만큼 넓힌 사각형(좌상단부터 시계 방향)을 이미지 경계 안으로 자른다."""
    cx, cy = x + w / 2, y + h / 2
    hw, hh = w * (1 + ratio) / 2, h * (1 + ratio) / 2
    x0, x1 = max(0.0, cx - hw), min(float(width), cx + hw)
    y0, y1 = max(0.0, cy - hh), min(float(height), cy + hh)
    return [[round(x0, 2), round(y0, 2)], [round(x1, 2), round(y0, 2)],
            [round(x1, 2), round(y1, 2)], [round(x0, 2), round(y1, 2)]]


def detect_faces(image_bgr: np.ndarray, detector=None) -> list[dict]:
    """얼굴 영역을 `{type, source, score, polygon}`으로 반환한다. 좌표는 입력 이미지 픽셀 기준."""
    detector = detector or get_detector()
    height, width = image_bgr.shape[:2]
    scale = min(1.0, MAX_SIDE / max(width, height))
    small = image_bgr
    if scale < 1.0:
        small = cv2.resize(
            image_bgr, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_AREA
        )
    detector.setInputSize((small.shape[1], small.shape[0]))
    _, faces = detector.detect(small)
    results: list[dict] = []
    if faces is None:
        return results
    for face in faces:
        x, y, w, h = (float(v) / scale for v in face[:4])
        results.append(
            {
                "type": FACE_TYPE,
                "source": SOURCE_FACE,
                "score": round(float(face[-1]), 4),
                "polygon": expand_box(x, y, w, h, EXPAND_RATIO, width, height),
            }
        )
    return results
