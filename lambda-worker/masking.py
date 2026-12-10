"""탐지 구간(문자 `[start, end)`)을 마스킹 다각형으로 바꾸고 단어 단위 `text_boxes`를 만든다.

입력은 줄(`TextLine`) 목록이다. 줄마다 문자 위치별 글자 박스(공백·누락은 None)를 가진다.
이미지 OCR(RapidOCR CTC 글자 박스)과 전자 PDF(rawdict 글자 박스)가 같은 경로를 쓴다.

1. 구간이 걸친 줄마다 구간 안 글자 박스를 모은다.
2. `cv2.minAreaRect`로 기울어진 최소 외접 사각형을 만들고 여백을 준다.
   여백은 이미지는 단변의 12%, 전자 PDF는 1pt다(docs/04 5.2).
3. 4점 다각형(좌상단부터 시계 방향)을 `{type, source, score, polygon}`으로 반환한다.

개인정보 보호: 이미지는 읽기만 하고 수정하지 않는다. 텍스트는 `text_boxes`에 넣지 않으며 로그를 남기지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import cv2
import numpy as np
from code_detector import order_clockwise
from pii_detector import Span, TextBox

Polygon = list[list[float]]

IMAGE_MARGIN_RATIO = 0.12  # 단변 대비 여백(변마다)
PDF_MARGIN_PT = 1.0  # 전자 PDF는 글자 좌표가 정확해 좌우·상하 1pt


@dataclass(frozen=True)
class Margin:
    """사각형 네 변에 주는 여백. `ratio`는 최소 외접 사각형 단변 대비, `absolute`는 좌표 단위."""

    ratio: float = 0.0
    absolute: float = 0.0


IMAGE_MARGIN = Margin(ratio=IMAGE_MARGIN_RATIO)
PDF_MARGIN = Margin(absolute=PDF_MARGIN_PT)


@dataclass(frozen=True)
class TextLine:
    """한 줄 텍스트. `chars[i]`는 `text[i]`의 4점 글자 박스이고 공백·누락은 None."""

    text: str
    chars: list[Polygon | None]
    polygon: Polygon | None = None  # 줄 전체 박스. 없으면 글자 박스에서 계산


def _rect_polygon(
    polygons: list[Polygon], margin: Margin, bounds: tuple[float, float] | None
) -> Polygon:
    """글자 박스들의 `minAreaRect`에 여백을 준 4점 다각형(좌상단부터 시계 방향)."""
    pts = np.asarray([p for poly in polygons for p in poly], dtype=np.float32)
    (cx, cy), (w, h), angle = cv2.minAreaRect(pts)
    # 글자 하나뿐이면 단변이 글자 너비(숫자 등)일 수 있어 큰 변을 기준으로 삼는다.
    base = max(w, h) if len(polygons) == 1 else min(w, h)
    pad = margin.ratio * base + margin.absolute
    box = cv2.boxPoints(((cx, cy), (w + 2 * pad, h + 2 * pad), angle))
    box = order_clockwise(box)
    if bounds is not None:
        box[:, 0] = np.clip(box[:, 0], 0, bounds[0])
        box[:, 1] = np.clip(box[:, 1], 0, bounds[1])
    return [[round(float(x), 2), round(float(y), 2)] for x, y in box]


def document_from_lines(lines: list[TextLine]) -> tuple[str, list[TextBox]]:
    """줄을 `\\n`으로 이어 문서 텍스트와 2단계(앵커)용 박스 목록을 만든다."""
    boxes: list[TextBox] = []
    pos = 0
    for line in lines:
        poly = line.polygon
        if poly is None:
            found = [c for c in line.chars if c is not None]
            poly = _rect_polygon(found, Margin(), None) if found else [[0, 0]] * 4
        boxes.append(TextBox(line.text, poly, pos))
        pos += len(line.text) + 1
    return "\n".join(line.text for line in lines), boxes


def compute_regions(
    lines: list[TextLine],
    spans: list[Span],
    margin: Margin,
    bounds: tuple[float, float] | None = None,
) -> list[dict]:
    """탐지 구간마다 마스킹 다각형을 계산한다.

    구간이 여러 줄에 걸치면 줄마다 탐지 하나를 만든다. 글자 박스를 찾지 못한 구간은 건너뛴다.
    `parts`(예: RRN 뒷자리)는 같은 줄 안에 있을 때 다각형으로 변환해 `parts`에 넣는다.
    """
    offsets: list[int] = []
    pos = 0
    for line in lines:
        offsets.append(pos)
        pos += len(line.text) + 1

    results: list[dict] = []
    for span in spans:
        for line, off in zip(lines, offsets):
            start, end = max(span.start, off), min(span.end, off + len(line.text))
            if start >= end:
                continue
            polys = [c for c in line.chars[start - off : end - off] if c is not None]
            if not polys:
                continue
            det: dict = {
                "type": span.type,
                "source": span.source,
                "score": span.confidence,
                "polygon": _rect_polygon(polys, margin, bounds),
            }
            parts = {}
            for name, (ps, pe) in span.parts.items():
                if start <= ps and pe <= end:
                    part_polys = [c for c in line.chars[ps - off : pe - off] if c is not None]
                    if part_polys:
                        parts[name] = _rect_polygon(part_polys, margin, bounds)
            if parts:
                det["parts"] = parts
            results.append(det)
    return results


_WORD = re.compile(r"\S+")


def word_boxes(lines: list[TextLine], bounds: tuple[float, float] | None = None) -> list[Polygon]:
    """공백으로 나눈 단어마다 글자 박스를 묶은 4점 다각형. 텍스트 내용은 반환하지 않는다."""
    boxes: list[Polygon] = []
    for line in lines:
        for m in _WORD.finditer(line.text):
            polys = [c for c in line.chars[m.start() : m.end()] if c is not None]
            if polys:
                boxes.append(_rect_polygon(polys, Margin(), bounds))
    return boxes
