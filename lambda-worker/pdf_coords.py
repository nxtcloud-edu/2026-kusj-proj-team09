"""전자 PDF 글자 좌표 추출과 전자/스캔 페이지 판별.

반환 좌표는 회전이 적용된 화면 기준, 좌상단 원점, PDF 포인트(pt)이다.
PyMuPDF `get_text("rawdict")`의 글자 좌표는 회전 전 페이지 기준이므로
`page.rotation_matrix`로 변환한다.

개인정보 보호: 글자 정보는 호출자의 지역 변수로만 다루며 로그를 남기지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf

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
