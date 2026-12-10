"""전자 PDF 글자 좌표 추출과 전자/스캔 페이지 판별.

반환 좌표는 회전이 적용된 화면 기준, 좌상단 원점, PDF 포인트(pt)이다.
PyMuPDF `get_text("rawdict")`의 글자 좌표는 회전 전 페이지 기준이므로
`page.rotation_matrix`로 변환한다.

개인정보 보호: 글자 정보는 호출자의 지역 변수로만 다루며 로그를 남기지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf
from masking import TextLine

TEXT_THRESHOLD = 20  # 페이지 텍스트(strip) 길이가 이 값 이상이면 전자 페이지

Polygon = list[list[float]]  # [[x, y] x 4], 시계 방향(화면 기준), 좌상단 원점


@dataclass(frozen=True)
class PdfChar:
    char: str
    polygon: Polygon  # 글자 bbox를 회전 반영해 변환한 4점 (좌상 → 우상 → 우하 → 좌하)
    origin: tuple[float, float]  # 베이스라인 시작점(화면 기준)


def is_electronic_page(page: pymupdf.Page, threshold: int = TEXT_THRESHOLD) -> bool:
    """`get_text("text").strip()` 길이가 threshold 이상이면 전자 페이지."""
    return len(page.get_text("text").strip()) >= threshold


def classify_pages(doc: pymupdf.Document) -> list[str]:
    """페이지별 `ELECTRONIC`/`SCANNED` 목록."""
    return ["ELECTRONIC" if is_electronic_page(p) else "SCANNED" for p in doc]


def pipeline_mode(modes: list[str]) -> str:
    """페이지 모드 목록에서 `pipeline_mode`(PDF)를 계산한다."""
    kinds = set(modes)
    if kinds == {"ELECTRONIC"}:
        return "ELECTRONIC_PDF"
    if kinds == {"SCANNED"}:
        return "SCANNED_PDF"
    return "HYBRID_PDF"


def page_size(page: pymupdf.Page) -> tuple[float, float]:
    """회전이 적용된 화면 기준 페이지 크기(pt)."""
    return float(page.rect.width), float(page.rect.height)


def extract_page_chars(page: pymupdf.Page) -> list[PdfChar]:
    """글자별 좌표(회전 반영, 좌상단 원점, pt)를 읽기 순서대로 반환한다."""
    matrix = page.rotation_matrix
    raw = page.get_text("rawdict")
    chars: list[PdfChar] = []
    for block in raw["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                for ch in span["chars"]:
                    rect = pymupdf.Rect(ch["bbox"]) * matrix
                    rect.normalize()
                    origin = pymupdf.Point(ch["origin"]) * matrix
                    chars.append(
                        PdfChar(
                            char=ch["c"],
                            polygon=[
                                [rect.x0, rect.y0],
                                [rect.x1, rect.y0],
                                [rect.x1, rect.y1],
                                [rect.x0, rect.y1],
                            ],
                            origin=(float(origin.x), float(origin.y)),
                        )
                    )
    return chars


@dataclass(frozen=True)
class ClampReport:
    """페이지 경계 밖으로 나간 글자 좌표를 경계로 자른 기록. 텍스트는 담지 않는다."""

    chars: int = 0  # 잘린 글자 수
    max_overflow_pt: float = 0.0  # 가장 많이 벗어난 길이(pt)


def extract_page_lines(page: pymupdf.Page) -> tuple[list[TextLine], ClampReport]:
    """`rawdict` 줄 단위로 글자 좌표(회전 반영, 좌상단 원점, pt)를 반환한다.

    CropBox 경계에 걸친 글자는 좌표가 페이지 밖으로 조금 나갈 수 있다(1단계에서 약 3.33pt 확인).
    이런 글자는 좌표를 페이지 경계 `[0, w] x [0, h]`로 자르고 `ClampReport`로 알린다.
    공백 글자는 박스를 None으로 둔다.
    """
    matrix = page.rotation_matrix
    width, height = page_size(page)
    raw = page.get_text("rawdict")
    lines: list[TextLine] = []
    clamped = 0
    overflow = 0.0
    for block in raw["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            text: list[str] = []
            boxes: list[Polygon | None] = []
            for span in line["spans"]:
                for ch in span["chars"]:
                    c = ch["c"]
                    rect = pymupdf.Rect(ch["bbox"]) * matrix
                    rect.normalize()
                    x0, x1 = min(max(rect.x0, 0.0), width), min(max(rect.x1, 0.0), width)
                    y0, y1 = min(max(rect.y0, 0.0), height), min(max(rect.y1, 0.0), height)
                    out = max(-rect.x0, rect.x1 - width, -rect.y0, rect.y1 - height, 0.0)
                    if out > 1e-6:
                        clamped += 1
                        overflow = max(overflow, out)
                    for k in c:  # 한 글자가 여러 문자일 수 있어 같은 박스를 반복해 길이를 맞춘다
                        text.append(k)
                        boxes.append(
                            None
                            if k.isspace() or x1 <= x0 or y1 <= y0
                            else [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
                        )
            if "".join(text).strip():
                lines.append(TextLine("".join(text), boxes))
    return lines, ClampReport(clamped, round(overflow, 2))
