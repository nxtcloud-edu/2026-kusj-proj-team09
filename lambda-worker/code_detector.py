"""QR코드·바코드 영역 탐지(`CODE` 유형).

OpenCV `QRCodeDetector`와 `barcode_BarcodeDetector`의 `detect` 계열(영역 탐지)만 호출하고
`decode*` 계열은 호출하지 않는다. 따라서 코드가 담은 내용(URL, 송장번호 등)은 읽지 않으며
반환값, 로그, 예외 어디에도 남지 않는다.

반환 좌표는 입력 이미지 픽셀 기준 4점 다각형 `[[x, y] x 4]`이고 시계 방향(화면 기준)이며
좌상단 점부터 시작한다. 탐지 박스는 중심 기준 10% 넓혀서 반환한다(이미지 경계로 자른다).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

CODE_TYPE = "CODE"
EXPAND_RATIO = 0.10
# 탐지기가 점수를 주지 않아 종류별 고정값을 쓴다.
_CONFIDENCE = {"QR": 0.9, "BARCODE": 0.8}
_DUPLICATE_IOU = 0.5

Polygon = list[list[float]]


@dataclass(frozen=True)
class CodeDetection:
    type: str  # 항상 "CODE"
    kind: str  # "QR" | "BARCODE"
    confidence: float
    polygon: Polygon


def barcode_detector_available() -> bool:
    """이 OpenCV 빌드에서 `barcode_BarcodeDetector`를 쓸 수 있는지."""
    return hasattr(cv2, "barcode_BarcodeDetector")


def order_clockwise(points: np.ndarray) -> np.ndarray:
    """4점을 좌상단에서 시작하는 시계 방향(화면 기준, y축 아래)으로 정렬한다."""
    pts = np.asarray(points, dtype=np.float32).reshape(4, 2)
    center = pts.mean(axis=0)
    angles = np.arctan2(
        pts[:, 1] - center[1], pts[:, 0] - center[0]
    )  # y 아래 좌표계에서 시계 방향 증가
    pts = pts[np.argsort(angles)]
    start = int(np.argmin(pts.sum(axis=1)))
    return np.roll(pts, -start, axis=0)


def expand_polygon(
    points: np.ndarray, ratio: float, width: int, height: int
) -> np.ndarray:
    """중심 기준으로 `ratio`만큼 넓히고 이미지 경계 안으로 자른다."""
    pts = np.asarray(points, dtype=np.float32)
    center = pts.mean(axis=0)
    out = center + (pts - center) * (1.0 + ratio)
    out[:, 0] = np.clip(out[:, 0], 0, width)
    out[:, 1] = np.clip(out[:, 1], 0, height)
    return out


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    ra = cv2.boundingRect(a.astype(np.float32))
    rb = cv2.boundingRect(b.astype(np.float32))
    ax0, ay0, ax1, ay1 = ra[0], ra[1], ra[0] + ra[2], ra[1] + ra[3]
    bx0, by0, bx1, by1 = rb[0], rb[1], rb[0] + rb[2], rb[1] + rb[3]
    iw, ih = min(ax1, bx1) - max(ax0, bx0), min(ay1, by1) - max(ay0, by0)
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / union if union else 0.0


def _unique(boxes: list[np.ndarray]) -> list[np.ndarray]:
    kept: list[np.ndarray] = []
    for box in boxes:
        if all(_iou(box, k) < _DUPLICATE_IOU for k in kept):
            kept.append(box)
    return kept


def _qr_boxes(gray: np.ndarray) -> list[np.ndarray]:
    """QR 영역. `detect`(1개)와 `detectMulti`(여러 개) 결과를 합쳐 중복을 제거한다."""
    detector = cv2.QRCodeDetector()
    boxes: list[np.ndarray] = []
    ok, pts = detector.detectMulti(gray)
    if ok and pts is not None:
        boxes += [p.reshape(4, 2) for p in pts]
    ok, pts = detector.detect(gray)
    if ok and pts is not None:
        boxes.append(pts.reshape(4, 2))
    return _unique(boxes)


def _merge_fragments(boxes: list[np.ndarray]) -> list[np.ndarray]:
    """한 바코드가 가로로 둘로 쪼개져 나오는 경우를 합친다.

    외접 사각형이 서로 겹치고 겹친 세로 길이가 더 작은 쪽 높이의 70% 이상이면 한 박스로 합친다.
    """
    boxes = list(boxes)
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                ax, ay, aw, ah = cv2.boundingRect(boxes[i].astype(np.float32))
                bx, by, bw, bh = cv2.boundingRect(boxes[j].astype(np.float32))
                overlap_w = min(ax + aw, bx + bw) - max(ax, bx)
                overlap_h = min(ay + ah, by + bh) - max(ay, by)
                if overlap_w >= 0 and overlap_h >= 0.7 * min(ah, bh):
                    union = np.vstack([boxes[i], boxes[j]]).astype(np.float32)
                    boxes[i] = cv2.boxPoints(cv2.minAreaRect(union))
                    del boxes[j]
                    merged = True
                    break
            if merged:
                break
    return boxes


def _barcode_boxes(gray: np.ndarray) -> list[np.ndarray]:
    ok, pts = cv2.barcode_BarcodeDetector().detectMulti(gray)
    if not ok or pts is None:
        return []
    return _merge_fragments([p.reshape(4, 2) for p in pts])


def detect_codes(image_bgr: np.ndarray) -> list[CodeDetection]:
    """이미지에서 QR·바코드 영역을 찾는다. 내용은 읽지 않는다.

    `barcode_BarcodeDetector`가 없는 OpenCV 빌드에서는 `RuntimeError`(코드 `BARCODE_UNAVAILABLE`)를 낸다.
    """
    if not barcode_detector_available():
        raise RuntimeError("BARCODE_UNAVAILABLE")
    height, width = image_bgr.shape[:2]
    gray = np.ascontiguousarray(
        cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
        if image_bgr.ndim == 3
        else image_bgr
    )

    qr = _qr_boxes(gray)
    # 바코드 탐지기가 QR을 바코드로 잡는 경우를 걸러낸다.
    barcodes = [
        b for b in _barcode_boxes(gray) if all(_iou(b, q) < _DUPLICATE_IOU for q in qr)
    ]

    results = []
    for kind, boxes in (("QR", qr), ("BARCODE", barcodes)):
        for box in boxes:
            poly = expand_polygon(order_clockwise(box), EXPAND_RATIO, width, height)
            results.append(
                CodeDetection(
                    CODE_TYPE,
                    kind,
                    _CONFIDENCE[kind],
                    [[float(x), float(y)] for x, y in poly],
                )
            )
    return results
