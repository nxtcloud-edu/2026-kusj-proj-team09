"""PDF 하이브리드 라우터. 페이지마다 전자/스캔을 가려 각자 방법으로 탐지하고 회전 반영 pt 좌표로 통일한다.

- 전자 페이지(텍스트 20자 이상): `rawdict` 글자 좌표로 1~3단계 탐지. 여백 1pt.
  페이지에 이미지가 있으면 얼굴과 QR·바코드만 200 DPI 래스터에서 찾는다(OCR 없음).
- 스캔 페이지: 200 DPI로 래스터 → 이미지 탐지 → 픽셀을 pt로 변환(`× 72 / 200`).
- 모든 좌표는 회전이 적용된 화면 기준, 좌상단 원점, PDF 포인트다.

개인정보 보호: 파일 바이트, 래스터 이미지, 글자·OCR 결과는 지역 변수로만 두고 페이지마다 `del`한다.
오류는 코드(`PdfError.code`)만 담고 파일 내용은 예외 메시지에 넣지 않는다.
"""

from __future__ import annotations

import cv2
import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from code_detector import detect_codes
from document_fields import recommend
from face_detector import detect_faces
from image_detector import detect_image
from masking import PDF_MARGIN, compute_regions, document_from_lines, word_boxes
from pdf_coords import (
    extract_page_lines,
    has_images,
    is_electronic_page,
    page_size,
    pipeline_mode,
)
from pii_detector import detect_text

MAX_PAGES = 10
RASTER_DPI = 200
PT_PER_PX = 72 / RASTER_DPI


class PdfError(Exception):
    """`docs/06` 3장의 오류 코드를 가진 예외. 메시지는 코드만 담는다."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def open_pdf(data: bytes) -> pdfium.PdfDocument:
    """PDF를 열고 암호·쪽수를 검사한다. 오류 코드: `CORRUPTED_FILE`, `ENCRYPTED_PDF`, `TOO_MANY_PAGES`.

    사용자 암호가 걸린 PDF는 pdfium이 `FPDF_ERR_PASSWORD`로 열기를 거부한다.
    소유자 암호만 있는(빈 사용자 암호) PDF는 누구나 열 수 있으므로 정상 처리한다.
    """
    try:
        doc = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        if getattr(exc, "err_code", None) == pdfium_c.FPDF_ERR_PASSWORD:
            raise PdfError("ENCRYPTED_PDF") from exc
        raise PdfError("CORRUPTED_FILE") from exc
    except Exception as exc:
        raise PdfError("CORRUPTED_FILE") from exc
    try:
        count = len(doc)
        if count > MAX_PAGES:
            raise PdfError("TOO_MANY_PAGES")
        if count == 0:
            raise PdfError("CORRUPTED_FILE")
    except PdfError:
        doc.close()
        raise
    return doc


def render_page(page: pdfium.PdfPage, dpi: int = RASTER_DPI) -> np.ndarray:
    """페이지를 회전·CropBox가 반영된 BGR 이미지로 래스터한다(PDF.js 화면과 같은 방향)."""
    bitmap = page.render(scale=dpi / 72, may_draw_forms=True)
    try:
        img = bitmap.to_numpy()  # pdfium 기본 형식은 BGR(x)
        if img.ndim == 2:
            return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        if img.shape[2] == 4:
            return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
        return np.ascontiguousarray(img)
    finally:
        bitmap.close()


def _scale_polygon(polygon: list[list[float]], sx: float, sy: float) -> list[list[float]]:
    return [[round(x * sx, 2), round(y * sy, 2)] for x, y in polygon]


def _to_pt(items: list[dict], sx: float, sy: float) -> list[dict]:
    """래스터 픽셀 좌표의 탐지 결과를 pt로 바꾼다."""
    for d in items:
        d["polygon"] = _scale_polygon(d["polygon"], sx, sy)
        if "parts" in d:
            d["parts"] = {k: _scale_polygon(v, sx, sy) for k, v in d["parts"].items()}
    return items


def _electronic_page(page: pdfium.PdfPage, width: float, height: float) -> tuple[list[dict], list, object, str | None]:
    lines, clamp = extract_page_lines(page)
    text, boxes = document_from_lines(lines)
    preset = recommend(text)
    spans = detect_text(text, boxes)
    detections = compute_regions(lines, spans, PDF_MARGIN, (width, height))
    text_boxes = word_boxes(lines, (width, height))
    del lines, text, boxes, spans
    if has_images(page):  # 사진·QR 등 이미지가 있는 전자 페이지는 얼굴과 코드만 추가로 찾는다
        raster = render_page(page)
        try:
            sx, sy = width / raster.shape[1], height / raster.shape[0]
            extra = detect_faces(raster) + [
                {"type": c.type, "kind": c.kind, "source": "CODE", "score": c.confidence, "polygon": c.polygon}
                for c in detect_codes(raster)
            ]
            detections += _to_pt(extra, sx, sy)
        finally:
            del raster
    return detections, text_boxes, clamp, preset


def _scanned_page(page: pdfium.PdfPage, width: float, height: float) -> tuple[list[dict], list, str | None]:
    raster = render_page(page)
    try:
        # 래스터 크기 반올림 오차를 줄이려고 실제 비율을 쓴다. 200 DPI에서는 ≈ 72/200이다.
        sx, sy = width / raster.shape[1], height / raster.shape[0]
        result = detect_image(raster)
        return _to_pt(result["detections"], sx, sy), [_scale_polygon(b, sx, sy) for b in result["text_boxes"]], result.get("preset")
    finally:
        del raster


def detect_pdf(data: bytes) -> dict:
    """PDF 전체를 탐지한다.

    반환: `pipeline_mode`, `page_count`, `pages[{page, mode, width, height}]`,
    `detections`(각각 `page` 포함), `text_boxes`(`{page, polygon}`), `clamp`(경계로 자른 글자 보고).
    """
    doc = open_pdf(data)
    try:
        pages, detections, text_boxes = [], [], []
        clamped_chars, max_overflow, clamped_pages = 0, 0.0, []
        for number in range(1, len(doc) + 1):
            page = doc[number - 1]
            try:
                width, height = page_size(page)
                electronic = is_electronic_page(page)
                if electronic:
                    dets, boxes, clamp, preset = _electronic_page(page, width, height)
                    if clamp.chars:
                        clamped_chars += clamp.chars
                        max_overflow = max(max_overflow, clamp.max_overflow_pt)
                        clamped_pages.append(number)
                else:
                    dets, boxes, preset = _scanned_page(page, width, height)
            finally:
                page.close()
            pages.append(
                {
                    "page": number,
                    "mode": "ELECTRONIC" if electronic else "SCANNED",
                    "width": round(width, 2),
                    "height": round(height, 2),
                    **({"preset": preset} if preset else {}),
                }
            )
            detections += [{"page": number, **d} for d in dets]
            text_boxes += [{"page": number, "polygon": b} for b in boxes]
            del dets, boxes
        return {
            "pipeline_mode": pipeline_mode([p["mode"] for p in pages]),
            "page_count": len(pages),
            "pages": pages,
            "detections": detections,
            "text_boxes": text_boxes,
            "clamp": {"chars": clamped_chars, "max_overflow_pt": max_overflow, "pages": clamped_pages},
        }
    finally:
        doc.close()
