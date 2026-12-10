"""좌표 검증용 합성 PDF를 코드로 만든다. 텍스트는 모두 가상 문구이며 파일은 커밋하지 않는다."""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf
from PIL import Image

KOREAN_FONT = Path(r"C:\Windows\Fonts\malgun.ttf")

LINES = [
    ((72, 100), 14, "Sample Document Line One"),
    ((300, 400), 11, "Second block 010-0000-0000 fake"),
    ((72, 700), 18, "Bottom Left Heading Text"),
    ((250, 160), 9, "tiny text sample 1234567890"),
]


def _text_page(doc: pymupdf.Document, korean: bool = False) -> pymupdf.Page:
    page = doc.new_page(width=595, height=842)
    for point, size, text in LINES:
        page.insert_text(point, text, fontsize=size, fontname="helv")
    if korean and KOREAN_FONT.exists():
        page.insert_font(fontname="kr", fontfile=str(KOREAN_FONT))
        page.insert_text((120, 300), "가상 문서 예시 문장입니다 홍길동", fontsize=13, fontname="kr")
    return page


def _set_boxes(doc: pymupdf.Document, page: pymupdf.Page, media: str | None, crop: str | None) -> None:
    """MediaBox/CropBox를 PDF 사용자 공간 좌표 문자열 `[x0 y0 x1 y1]`로 직접 지정한다."""
    if media:
        doc.xref_set_key(page.xref, "MediaBox", media)
    if crop:
        doc.xref_set_key(page.xref, "CropBox", crop)


def _scan_page(doc: pymupdf.Document) -> None:
    """텍스트가 없는 이미지 전용(스캔) 페이지."""
    page = doc.new_page(width=595, height=842)
    buf = io.BytesIO()
    Image.new("RGB", (200, 280), (235, 235, 235)).save(buf, "PNG")
    page.insert_image(page.rect, stream=buf.getvalue())


def build_cases() -> dict[str, bytes]:
    """이름 -> PDF 바이트."""
    cases: dict[str, bytes] = {}

    def save(name: str, doc: pymupdf.Document) -> None:
        cases[name] = doc.tobytes()
        doc.close()

    for rot in (0, 90, 180, 270):
        doc = pymupdf.open()
        page = _text_page(doc, korean=True)
        page.set_rotation(rot)
        save(f"rotate_{rot}", doc)

    for rot in (0, 90):
        doc = pymupdf.open()
        page = _text_page(doc)
        _set_boxes(doc, page, None, "[50 100 500 700]")  # MediaBox 595x842 안쪽
        page.set_rotation(rot)
        save(f"cropbox_rot{rot}", doc)

    for rot in (0, 270):
        doc = pymupdf.open()
        page = _text_page(doc)
        _set_boxes(doc, page, "[-100 -50 495 792]", None)  # 원점이 (0,0)이 아님
        page.set_rotation(rot)
        save(f"origin_offset_rot{rot}", doc)

    doc = pymupdf.open()
    page = _text_page(doc)
    _set_boxes(doc, page, "[-100 -50 495 792]", "[-50 0 400 600]")
    page.set_rotation(180)
    save("origin_offset_cropbox_rot180", doc)

    doc = pymupdf.open()
    _text_page(doc)
    _scan_page(doc)
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "x" * 19, fontsize=12, fontname="helv")  # 19자: 스캔 취급
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "x" * 20, fontsize=12, fontname="helv")  # 20자: 전자 취급
    page.set_rotation(90)
    save("hybrid", doc)
    return cases
