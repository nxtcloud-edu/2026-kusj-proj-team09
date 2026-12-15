"""이미지 한 장의 탐지. OCR → 3단계 텍스트 탐지 → 마스킹 다각형, 얼굴, QR·바코드.

PDF 스캔 페이지도 200 DPI로 래스터한 이미지를 이 함수에 넣는다(좌표 변환은 호출자가 한다).
이미지는 읽기만 하고 수정하거나 저장하지 않는다. 결과의 좌표는 입력 이미지 픽셀, 좌상단 원점이다.
"""

from __future__ import annotations

import numpy as np
from certificate import certificate_regions
from code_detector import detect_codes
from document_fields import recommend, shipping_regions
from face_detector import detect_faces
from masking import (
    IMAGE_MARGIN,
    Polygon,
    TextLine,
    compute_regions,
    document_from_lines,
    word_boxes,
)
from ocr_chars import OcrWord, map_chars_to_text, run_ocr
from pii_detector import detect_text


def lines_from_ocr(words: list[OcrWord]) -> list[TextLine]:
    """OCR 결과를 문자 위치별 글자 박스가 붙은 줄로 바꾼다."""
    lines = []
    for w in words:
        mapped = map_chars_to_text(w.text, w.chars)
        lines.append(TextLine(w.text, [m.polygon if m else None for m in mapped], w.polygon))
    return lines


def detect_image(image_bgr: np.ndarray, engine=None, face_detector=None) -> dict:
    """이미지에서 모든 유형을 탐지한다.

    반환: `{"width", "height", "detections": [{type, source, score, polygon, parts?}], "text_boxes": [polygon]}`.
    `text_boxes`에는 텍스트 내용이 없다. 원문과 OCR 결과는 이 함수 안의 지역 변수로만 두고 반환하지 않는다.
    """
    height, width = image_bgr.shape[:2]
    bounds = (float(width), float(height))

    words = run_ocr(image_bgr, engine)
    lines = lines_from_ocr(words)
    try:
        text, boxes = document_from_lines(lines)
        preset = recommend(text)
        spans = detect_text(text, boxes)
        detections = compute_regions(lines, spans, IMAGE_MARGIN, bounds)
        detections = certificate_regions(boxes, detections, bounds, lines)
        if preset == "SHIPPING":
            detections = shipping_regions(boxes, detections)
        text_boxes: list[Polygon] = word_boxes(lines, bounds)
    finally:
        del words, lines
    detections += detect_faces(image_bgr, face_detector)
    detections += [
        {"type": c.type, "kind": c.kind, "source": "CODE", "score": c.confidence, "polygon": c.polygon}
        for c in detect_codes(image_bgr)
    ]
    return {"preset": preset, "width": width, "height": height, "detections": detections, "text_boxes": text_boxes}
