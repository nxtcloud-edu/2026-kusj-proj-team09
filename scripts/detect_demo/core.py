"""데모 서버의 순수 함수: 파일 형식 판별, 분석용 사본, PDF 쪽 렌더링, 좌표 변환, 오류 설명.

모든 함수는 메모리 버퍼(`bytes`, `io.BytesIO`)만 쓰고 디스크에 파일을 만들지 않는다.
"""

from __future__ import annotations

import base64
import io

UPLOAD_LIMIT = 10 * 1024 * 1024  # 업로드 한도(원본 이미지 10MB, NFR-5)
ANALYSIS_LIMIT = 4 * 1024 * 1024  # 분석용 사본·PDF 한도(4MB, docs/05·06)
MAX_LONG_SIDE = 2400  # 4MB를 넘는 이미지는 장변 2,400px 이하로 줄인다(docs/08 3.2)
JPEG_QUALITY = 90  # 브라우저 `toBlob(..., 0.9)`에 대응
MAX_PDF_PAGES = 10
PDF_DISPLAY_WIDTH = 1000  # 화면 표시용 PDF 렌더링 폭(px). scale = 이 값 / 쪽 너비(pt)

ERROR_MESSAGES = {
    "CORRUPTED_FILE": "파일이 손상됐거나 읽을 수 없습니다.",
    "ENCRYPTED_PDF": "암호가 걸린 PDF입니다. 암호를 푼 뒤 다시 올려 주세요.",
    "TOO_MANY_PAGES": "PDF가 10쪽을 넘습니다.",
    "WORKER_ERROR": "탐지 워커에서 예상하지 못한 오류가 났습니다.",
    "WORKER_TIMEOUT": "탐지 워커 응답 시간이 초과됐습니다.",
    "UNSUPPORTED_FILE_TYPE": "PNG, JPEG, PDF만 올릴 수 있습니다.",
    "FILE_TOO_LARGE": "파일이 너무 큽니다(이미지 10MB, PDF 4MB까지).",
    "LAMBDA_UNAVAILABLE": "Lambda를 호출할 수 없습니다(자격 증명이나 권한을 확인하세요).",
}


class DemoError(Exception):
    """사용자에게 보여 줄 오류 코드. 메시지는 코드만 담는다(파일 내용 금지)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def error_message(code: str | None) -> str:
    """오류 코드를 사람이 읽는 설명으로 바꾼다. 모르는 코드는 일반 문구."""
    return ERROR_MESSAGES.get(code or "", "알 수 없는 오류입니다.")


def sniff(data: bytes) -> str:
    """매직 바이트로 `PNG`, `JPEG`, `PDF`를 판별한다. 그 밖에는 `UNSUPPORTED_FILE_TYPE`."""
    if data.startswith(b"\x89PNG"):
        return "PNG"
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if data.startswith(b"%PDF-"):
        return "PDF"
    raise DemoError("UNSUPPORTED_FILE_TYPE")


def _encode(image, fmt: str) -> bytes:
    buf = io.BytesIO()
    if fmt == "PNG":
        image.save(buf, "PNG", optimize=False)
    else:
        image.convert("RGB").save(buf, "JPEG", quality=JPEG_QUALITY)
    return buf.getvalue()


def make_analysis_copy(data: bytes) -> dict:
    """이미지 분석용 사본을 만든다(docs/08 3.2).

    EXIF 회전을 반영해 다시 인코딩하고(EXIF는 빠진다), 원본 형식 결과가 4MB를 넘으면
    장변 2,400px 이하 JPEG(품질 90)로 바꾼다. 반환: `bytes`, `mime`, `width`, `height`,
    `resized`(축소 여부), `original_size`(EXIF 회전 반영 후 원본 픽셀 크기).
    """
    from PIL import Image, ImageOps, UnidentifiedImageError

    fmt = sniff(data)
    if fmt == "PDF":
        raise ValueError("PDF는 사본을 만들지 않는다")
    try:
        with Image.open(io.BytesIO(data)) as opened:
            image = ImageOps.exif_transpose(opened)
            image.load()
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise DemoError("CORRUPTED_FILE") from exc
    try:
        original_size = image.size
        if fmt == "PNG" and image.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            image = image.convert("RGBA")
        out = _encode(image, fmt)
        resized = False
        if len(out) > ANALYSIS_LIMIT:
            resized = True
            fmt = "JPEG"
            image = image.convert("RGB")
            w, h = image.size
            ratio = min(1.0, MAX_LONG_SIDE / max(w, h))
            if ratio < 1.0:
                image = image.resize((max(1, round(w * ratio)), max(1, round(h * ratio))), Image.LANCZOS)
            out = _encode(image, fmt)
            if len(out) > ANALYSIS_LIMIT:
                raise DemoError("FILE_TOO_LARGE")
        return {
            "bytes": out,
            "mime": "image/png" if fmt == "PNG" else "image/jpeg",
            "width": image.size[0],
            "height": image.size[1],
            "resized": resized,
            "original_size": list(original_size),
        }
    finally:
        del image


def render_pdf_pages(data: bytes, display_width: int = PDF_DISPLAY_WIDTH) -> list[dict]:
    """PDF 쪽을 화면 표시용 PNG로 렌더링한다(최대 10쪽, 회전·CropBox 반영).

    `scale`은 `표시 폭(px) / 쪽 너비(pt)`이고, 탐지 좌표(pt) × scale = 표시 이미지 픽셀이다(docs/05 1.3).
    열 수 없는 PDF(암호, 손상)는 빈 목록을 반환한다(오류는 탐지 응답이 알려 준다).
    """
    import pypdfium2 as pdfium

    try:
        doc = pdfium.PdfDocument(data)
    except Exception:  # noqa: BLE001  암호·손상 PDF
        return []
    pages: list[dict] = []
    try:
        for index in range(min(len(doc), MAX_PDF_PAGES)):
            page = doc[index]
            try:
                width_pt, _height_pt = page.get_size()
                scale = display_width / width_pt if width_pt else 1.0
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil()
                    buf = io.BytesIO()
                    image.save(buf, "PNG")
                    pages.append(
                        {
                            "page": index + 1,
                            "scale": scale,
                            "width": image.size[0],
                            "height": image.size[1],
                            "image": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(),
                        }
                    )
                    del image, buf
                finally:
                    bitmap.close()
            finally:
                page.close()
    finally:
        doc.close()
    return pages


def display_scale(file_type: str, page_meta: dict, display: dict) -> float:
    """탐지 좌표를 표시 이미지 픽셀로 바꾸는 배율(docs/05 1.3).

    - 이미지: 좌표는 분석용 사본 픽셀. 배율 = 표시 이미지 너비 / `pages[0].width`.
    - PDF: 좌표는 회전 반영 pt. 배율 = 렌더링 `scale`(= 렌더링 DPI / 72).
    """
    if file_type == "IMAGE":
        return display["width"] / page_meta["width"] if page_meta.get("width") else 1.0
    return float(display["scale"])


def to_display(polygon: list[list[float]], scale: float) -> list[list[float]]:
    """4점 다각형을 표시 이미지 픽셀로 바꾼다."""
    return [[x * scale, y * scale] for x, y in polygon]
