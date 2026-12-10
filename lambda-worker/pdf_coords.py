"""전자 PDF 글자 좌표 추출과 전자/스캔 페이지 판별(pypdfium2).

반환 좌표는 회전이 적용된 화면 기준, 좌상단 원점, PDF 포인트(pt)이다. PDF.js `page.getViewport({scale: 1})`과
같은 규칙을 따른다.

- 보이는 영역(view)은 CropBox와 MediaBox의 교집합이다(PDF.js와 같다).
- pdfium의 글자 좌표는 회전 전 PDF 사용자 공간(좌하단 원점)이라 `PageTransform`으로 화면 좌표로 바꾼다.
- 페이지 밖으로 일부 나간 글자는 좌표를 페이지 경계로 자르고(`ClampReport`로 보고), 완전히 밖에 있는 글자는 버린다.

개인정보 보호: 글자 정보는 호출자의 지역 변수로만 다루며 로그를 남기지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from masking import TextLine

TEXT_THRESHOLD = 20  # 페이지 텍스트(strip) 길이가 이 값 이상이면 전자 페이지

Polygon = list[list[float]]  # [[x, y] x 4], 시계 방향(화면 기준), 좌상단 원점
_LINE_BREAKS = {"\r", "\n"}


@dataclass(frozen=True)
class PageTransform:
    """PDF 사용자 공간 좌표 → 회전 반영 화면 좌표(좌상단 원점, pt)."""

    x0: float
    y0: float
    x1: float
    y1: float
    rotation: int  # 0, 90, 180, 270 (시계 방향)

    @classmethod
    def of(cls, page: pdfium.PdfPage) -> PageTransform:
        cx0, cy0, cx1, cy1 = page.get_cropbox()
        mx0, my0, mx1, my1 = page.get_mediabox()
        # 상자 좌표가 뒤집혀 있어도 정규화한 뒤 교집합을 쓴다.
        cx0, cx1 = sorted((cx0, cx1))
        cy0, cy1 = sorted((cy0, cy1))
        mx0, mx1 = sorted((mx0, mx1))
        my0, my1 = sorted((my0, my1))
        x0, y0, x1, y1 = max(cx0, mx0), max(cy0, my0), min(cx1, mx1), min(cy1, my1)
        if x1 <= x0 or y1 <= y0:  # 교집합이 없으면 PDF.js처럼 MediaBox를 쓴다
            x0, y0, x1, y1 = mx0, my0, mx1, my1
        return cls(x0, y0, x1, y1, page.get_rotation() % 360)

    @property
    def size(self) -> tuple[float, float]:
        w, h = self.x1 - self.x0, self.y1 - self.y0
        return (h, w) if self.rotation in (90, 270) else (w, h)

    def point(self, x: float, y: float) -> tuple[float, float]:
        ux, uy = x - self.x0, self.y1 - y  # 회전 전, 좌상단 원점
        w, h = self.x1 - self.x0, self.y1 - self.y0
        if self.rotation == 90:
            return h - uy, ux
        if self.rotation == 180:
            return w - ux, h - uy
        if self.rotation == 270:
            return uy, w - ux
        return ux, uy

    def rect(self, left: float, bottom: float, right: float, top: float) -> tuple[float, float, float, float]:
        """사용자 공간 사각형 → 화면 사각형 (x0, y0, x1, y1)."""
        pts = [self.point(left, bottom), self.point(right, top)]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return min(xs), min(ys), max(xs), max(ys)


@dataclass(frozen=True)
class PdfChar:
    char: str
    polygon: Polygon  # 글자 박스(회전 반영, 좌상 → 우상 → 우하 → 좌하). 자르기 전 값
    origin: tuple[float, float]  # 베이스라인 시작점(화면 기준)
    generated: bool = False  # pdfium이 끼워 넣은 공백·줄바꿈
    clamped: Polygon | None = None  # 페이지 경계로 자른 박스(마스킹·텍스트 박스에 씀)


@dataclass(frozen=True)
class ClampReport:
    """페이지 경계 밖으로 나간 글자 좌표를 경계로 자른 기록. 텍스트는 담지 않는다."""

    chars: int = 0  # 잘린 글자 수
    max_overflow_pt: float = 0.0  # 가장 많이 벗어난 길이(pt)


def page_size(page: pdfium.PdfPage) -> tuple[float, float]:
    """회전이 적용된 화면 기준 페이지 크기(pt)."""
    w, h = PageTransform.of(page).size
    return float(w), float(h)


def _page_chars(page: pdfium.PdfPage) -> tuple[list[PdfChar], ClampReport]:
    """글자별 화면 좌표. 페이지 밖에 완전히 있는 글자는 버리고, 걸친 글자는 경계로 자른다."""
    transform = PageTransform.of(page)
    width, height = transform.size
    textpage = page.get_textpage()
    chars: list[PdfChar] = []
    clamped, overflow = 0, 0.0
    if width <= 0 or height <= 0:
        textpage.close()
        return chars, ClampReport()
    try:
        x = pdfium_c.ctypes.c_double()
        y = pdfium_c.ctypes.c_double()
        for i in range(textpage.count_chars()):
            code = pdfium_c.FPDFText_GetUnicode(textpage.raw, i)
            c = chr(code) if code else ""
            if not c:
                continue
            generated = bool(pdfium_c.FPDFText_IsGenerated(textpage.raw, i))
            if c in _LINE_BREAKS or (generated and c.isspace()):
                chars.append(PdfChar(c, [], (0.0, 0.0), generated))
                continue
            left, bottom, right, top = textpage.get_charbox(i, loose=True)
            rx0, ry0, rx1, ry1 = transform.rect(left, bottom, right, top)
            if rx1 <= 0 or ry1 <= 0 or rx0 >= width or ry0 >= height:
                continue  # 보이는 영역 밖(PDF.js 화면에도 없음)
            out = max(-rx0, rx1 - width, -ry0, ry1 - height, 0.0)
            if out > 1e-6:
                clamped += 1
                overflow = max(overflow, out)
            x0, x1 = min(max(rx0, 0.0), width), min(max(rx1, 0.0), width)
            y0, y1 = min(max(ry0, 0.0), height), min(max(ry1, 0.0), height)
            pdfium_c.FPDFText_GetCharOrigin(textpage.raw, i, x, y)
            chars.append(
                PdfChar(
                    c,
                    [[rx0, ry0], [rx1, ry0], [rx1, ry1], [rx0, ry1]],
                    transform.point(x.value, y.value),
                    generated,
                    [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
                )
            )
    finally:
        textpage.close()
    return chars, ClampReport(clamped, round(overflow, 2))


def extract_page_chars(page: pdfium.PdfPage) -> list[PdfChar]:
    """보이는 글자(문서에 있는 공백 포함, pdfium이 끼워 넣은 공백·줄바꿈 제외)를 읽기 순서대로 반환한다."""
    chars, _ = _page_chars(page)
    return [c for c in chars if c.polygon]


def page_text(page: pdfium.PdfPage) -> str:
    """보이는 영역의 페이지 텍스트. 줄바꿈은 `\\n` 하나로 바꾼다."""
    chars, _ = _page_chars(page)
    return "".join(c.char for c in chars).replace("\r\n", "\n").replace("\r", "\n")


def is_electronic_page(page: pdfium.PdfPage, threshold: int = TEXT_THRESHOLD) -> bool:
    """페이지 텍스트(strip) 길이가 threshold 이상이면 전자 페이지."""
    return len(page_text(page).strip()) >= threshold


def classify_pages(doc: pdfium.PdfDocument) -> list[str]:
    """페이지별 `ELECTRONIC`/`SCANNED` 목록."""
    modes = []
    for i in range(len(doc)):
        page = doc[i]
        try:
            modes.append("ELECTRONIC" if is_electronic_page(page) else "SCANNED")
        finally:
            page.close()
    return modes


def pipeline_mode(modes: list[str]) -> str:
    """페이지 모드 목록에서 `pipeline_mode`(PDF)를 계산한다."""
    kinds = set(modes)
    if kinds == {"ELECTRONIC"}:
        return "ELECTRONIC_PDF"
    if kinds == {"SCANNED"}:
        return "SCANNED_PDF"
    return "HYBRID_PDF"


def extract_page_lines(page: pdfium.PdfPage) -> tuple[list[TextLine], ClampReport]:
    """줄 단위 글자 좌표(회전 반영, 좌상단 원점, pt)와 클램프 보고를 반환한다.

    pdfium 텍스트의 줄바꿈(`\\r\\n`)으로 줄을 나눈다. 공백 글자는 박스를 None으로 둔다.
    """
    chars, clamp = _page_chars(page)
    lines: list[TextLine] = []
    text: list[str] = []
    boxes: list[Polygon | None] = []

    def flush() -> None:
        if "".join(text).strip():
            lines.append(TextLine("".join(text), list(boxes)))
        text.clear()
        boxes.clear()

    for c in chars:
        if c.char in _LINE_BREAKS:
            flush()
            continue
        text.append(c.char)
        boxes.append(None if c.char.isspace() or not c.clamped else c.clamped)
    flush()
    return lines, clamp


def has_images(page: pdfium.PdfPage) -> bool:
    """페이지(폼 XObject 포함)에 이미지 객체가 있는지."""
    for _ in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=4):
        return True
    return False
