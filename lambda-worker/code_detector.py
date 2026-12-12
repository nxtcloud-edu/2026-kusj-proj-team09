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


def _finder_template(size: int) -> np.ndarray:
    # QR 모서리의 검정-흰색-검정 동심 사각형. 데이터 모듈은 읽지 않는다.
    pattern = np.zeros((7, 7), np.uint8)
    pattern[1:6, 1:6] = 255
    pattern[2:5, 2:5] = 0
    return cv2.resize(pattern, (size, size), interpolation=cv2.INTER_AREA)


def _valid_qr(gray: np.ndarray, box: np.ndarray) -> bool:
    """원근 보정 후 세 모서리의 위치 패턴이 같은 크기인지 검사한다."""
    points = order_clockwise(box)
    if not cv2.isContourConvex(points) or cv2.contourArea(points) < 100:
        return False
    target = np.float32([[0, 0], [167, 0], [167, 167], [0, 167]])
    transform = cv2.getPerspectiveTransform(points, target)
    patch = cv2.warpPerspective(gray, transform, (168, 168))
    corners = [patch, patch[:, ::-1], patch[::-1, :], patch[::-1, ::-1]]
    # 버전 1은 한 변에 21모듈, 버전마다 4모듈씩 증가. 위치 패턴은 7모듈.
    sizes = {round(168 * 7 / modules) for modules in range(21, 178, 4)}
    for size in sorted(sizes, reverse=True):
        template = _finder_template(size)
        hits = 0
        for corner in corners:
            region = corner[: size + 6, : size + 6]
            scores = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
            hits += int(scores.max() >= 0.55)
        if hits >= 3:
            return True
    return False


def _small_qr_tile(gray: np.ndarray) -> list[np.ndarray]:
    """저해상도 송장에서는 작은 위치 패턴 세 개로 정방형 후보를 복원한다."""
    boxes = []
    for size in (9, 11, 14):
        if min(gray.shape) < size * 3:
            continue
        scores = cv2.matchTemplate(gray, _finder_template(size), cv2.TM_CCOEFF_NORMED)
        peaks = (scores >= 0.70) & (scores == cv2.dilate(scores, np.ones((5, 5), np.uint8)))
        ys, xs = np.nonzero(peaks)
        # 반복 무늬 문서에서 조합 수를 제한한다.
        best = np.argsort(scores[ys, xs])[-64:]
        centers = np.column_stack((xs[best], ys[best])).astype(np.float32) + size / 2
        for origin in centers:
            vectors = centers - origin
            lengths = np.linalg.norm(vectors, axis=1)
            nearby = vectors[(lengths >= 1.8 * size) & (lengths <= 5 * size)]
            for u in nearby:
                # 같은 길이의 직교하는 두 변을 찾는다.
                expected = np.array([-u[1], u[0]])
                for v in nearby[np.linalg.norm(nearby - expected, axis=1) < size * 0.35]:
                    margin = size / (2 * np.linalg.norm(u))
                    start = origin - (u + v) * margin
                    end = origin + (u + v) * (1 + margin)
                    scale = 1 + 2 * margin
                    boxes.append(np.float32([start, start + u * scale, end, start + v * scale]))
    return boxes


def _small_qr_boxes(gray: np.ndarray) -> list[np.ndarray]:
    # 큰 스캔에서도 템플릿 점수 배열 크기를 제한한다. 경계에 걸친 QR은
    # 최대 후보 폭(14px 패턴 + 5배 간격)보다 넓은 중첩 영역에서 찾는다.
    boxes = []
    for y in range(0, gray.shape[0], 1024):
        for x in range(0, gray.shape[1], 1024):
            tile = gray[y : y + 1120, x : x + 1120]
            offset = np.float32([x, y])
            boxes.extend(box + offset for box in _small_qr_tile(tile))
    return boxes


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
    valid = [box for box in boxes if _valid_qr(gray, box)]
    return _unique(valid + _small_qr_boxes(gray))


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


def _extend_bars(gray: np.ndarray, box: np.ndarray) -> np.ndarray:
    """막대에 수직인 명암 패턴이 이어지는 동안 양쪽 끝을 늘린다."""
    center, (width, height), angle = cv2.minAreaRect(box)
    if width < height:
        width, height = height, width
        angle += 90
    if width < 12 or height < 2:
        return box
    w, h = round(width), round(height)
    padding = min(2 * h, w)
    matrix = cv2.getRotationMatrix2D(center, angle % 180, 1)
    matrix[:, 2] += np.array([w / 2, h / 2 + padding]) - center
    strip = cv2.warpAffine(gray, matrix, (w, h + 2 * padding), borderValue=255)
    # 한 줄씩 평균을 빼고 정규화해 밝기 변화가 있어도 같은 막대를 추적한다.
    rows = strip.astype(np.float32)
    rows -= rows.mean(axis=1, keepdims=True)
    profile = rows[padding + h // 4:padding + h - h // 4].mean(axis=0)
    norm = np.linalg.norm(profile)
    if norm < 1:
        return box
    similarity = (rows * profile).sum(axis=1) / (np.maximum(np.linalg.norm(rows, axis=1), 1) * norm)
    top, bottom = padding, padding + h
    while top and similarity[top - 1] > 0.55:
        top -= 1
    while bottom < len(rows) and similarity[bottom] > 0.55:
        bottom += 1
    # 끝 막대가 검출 경계에서 잘리는 경우를 위해 양 끝에 여백을 둔다.
    edges = np.float32([[-3, top], [w + 3, top], [w + 3, bottom], [-3, bottom]])
    return cv2.transform(edges[None], cv2.invertAffineTransform(matrix))[0]


def _barcode_boxes(gray: np.ndarray) -> list[np.ndarray]:
    ok, pts = cv2.barcode_BarcodeDetector().detectMulti(gray)
    if not ok or pts is None:
        return []
    boxes = _merge_fragments([p.reshape(4, 2) for p in pts])
    return [_extend_bars(gray, box) for box in boxes]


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
