"""
file_validator.py
- 이슈 #30(업로드 파일 검증: 매직 바이트, 크기) 및 02-privacy-compliance.md 3.3절 준수 모듈
- multipart 요청 본문 크기를 제한해 디스크 임시 파일 없이 RAM에서만 읽습니다.
- 업로드 파일명(UploadFile.filename)은 절대 읽거나 로그에 남기지 않습니다.
"""

from dataclasses import dataclass
import re
import struct
from fastapi import Request
from starlette.datastructures import FormData, UploadFile
from python_multipart.exceptions import MultipartParseError
from starlette.formparsers import FormParser, MultiPartException, MultiPartParser, parse_options_header

# 최대 허용 분석용 파일 크기: 4MB (이미지 분석용 사본 및 PDF 공통)
MAX_UPLOAD_BYTES = 4 * 1024 * 1024

# multipart 경계 및 필드에 64 KiB 추가 허용
MAX_BODY_BYTES = MAX_UPLOAD_BYTES + 64 * 1024

# PDF 최대 허용 페이지 수 (05-api.md 1.2절)
MAX_PDF_PAGES = 10

# 허용 매직 바이트 시그니처 (05-api.md 3.3절)
MAGIC_PDF = b"%PDF-"
MAGIC_PNG = b"\x89PNG"
MAGIC_PNG_FULL = b"\x89PNG\r\n\x1a\n"
MAGIC_JPEG = b"\xff\xd8\xff"


class FileValidationError(Exception):
    """파일 검증 실패 시 표준 오류 코드와 HTTP 상태 코드를 전달하는 예외"""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass
class ValidatedUpload:
    """메모리 검증을 통과한 파일 데이터와 메타 정보"""

    file_bytes: bytes
    file_type: str      # "IMAGE" 또는 "PDF"
    width: int          # 이미지 픽셀 너비 또는 PDF 포인트 너비
    height: int         # 이미지 픽셀 높이 또는 PDF 포인트 높이
    page_count: int     # 이미지=1, PDF=파싱된 페이지 수(1~10)


def _parse_png_dimensions(data: bytes) -> tuple[int, int]:
    """PNG IHDR 청크에서 이미지 너비/높이를 추출하고 기본 무결성을 확인합니다."""
    if not data.startswith(MAGIC_PNG_FULL) or len(data) < 24:
        raise FileValidationError(422, "CORRUPTED_FILE", "손상된 PNG 파일입니다.")
    if data[12:16] != b"IHDR":
        raise FileValidationError(422, "CORRUPTED_FILE", "유효한 PNG 헤더(IHDR)를 찾을 수 없습니다.")
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        raise FileValidationError(422, "CORRUPTED_FILE", "PNG 이미지 해상도 정보가 올바르지 않습니다.")
    return int(width), int(height)


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int]:
    """JPEG 마커를 순회하여 SOF 프레임의 너비/높이를 추출합니다."""
    if len(data) < 4:
        raise FileValidationError(422, "CORRUPTED_FILE", "손상된 JPEG 파일입니다.")

    idx = 2  # SOI(\xff\xd8) 이후부터 탐색
    length = len(data)
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3,
        0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB,
        0xCD, 0xCE, 0xCF,
    }

    while idx + 1 < length:
        if data[idx] != 0xFF:
            break
        while idx < length and data[idx] == 0xFF:
            idx += 1
        if idx >= length:
            break

        marker = data[idx]
        idx += 1

        # 파라미터가 없는 독립 마커(SOI, EOI, RST0~7)
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
            continue

        if idx + 2 > length:
            raise FileValidationError(422, "CORRUPTED_FILE", "손상된 JPEG 세그먼트입니다.")
        seg_len = struct.unpack(">H", data[idx:idx + 2])[0]
        if seg_len < 2 or idx + seg_len > length:
            raise FileValidationError(422, "CORRUPTED_FILE", "JPEG 세그먼트 길이가 손상되었습니다.")

        if marker in sof_markers:
            if seg_len < 7:
                raise FileValidationError(422, "CORRUPTED_FILE", "JPEG 프레임 헤더가 손상되었습니다.")
            height, width = struct.unpack(">HH", data[idx + 3:idx + 7])
            if width <= 0 or height <= 0:
                raise FileValidationError(422, "CORRUPTED_FILE", "JPEG 해상도 정보가 올바르지 않습니다.")
            return int(width), int(height)

        idx += seg_len

    raise FileValidationError(422, "CORRUPTED_FILE", "JPEG 프레임 헤더가 누락되었습니다.")


def _inspect_pdf_bytes(data: bytes) -> int:
    """PDF 암호화 여부와 페이지 수(최대 10페이지)를 메모리에서 확인합니다."""
    if len(data) < 16 or b"obj" not in data:
        raise FileValidationError(422, "CORRUPTED_FILE", "손상되었거나 유효하지 않은 PDF 파일입니다.")

    if re.search(rb"/Encrypt\b", data):
        raise FileValidationError(
            422,
            "ENCRYPTED_PDF",
            "암호가 설정된 PDF는 처리할 수 없습니다. 암호를 해제한 뒤 다시 업로드해 주세요.",
        )

    # /Type /Pages(페이지 트리 노드)를 제외한 실제 /Type /Page 객체 수 계산
    page_matches = re.findall(rb"/Type\s*/Page(?!s)\b", data)
    page_count = len(page_matches) if page_matches else 1
    if page_count > MAX_PDF_PAGES:
        raise FileValidationError(
            422,
            "TOO_MANY_PAGES",
            f"PDF는 최대 {MAX_PDF_PAGES}페이지까지만 처리할 수 있습니다.",
        )
    return page_count


def _file_too_large() -> FileValidationError:
    return FileValidationError(413, "FILE_TOO_LARGE", "서버로 보내는 파일은 4MB까지 가능합니다.")


async def _bounded_body(request: Request):
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > MAX_BODY_BYTES:
            raise _file_too_large()
        yield chunk


async def _parse_upload_form(request: Request) -> FormData:
    media_type, _ = parse_options_header(request.headers.get("content-type", ""))
    if media_type == b"multipart/form-data":
        parser = MultiPartParser(request.headers, _bounded_body(request), max_files=1, max_fields=5)
        # No file can exceed the total number of bytes yielded to this parser.
        parser.spool_max_size = MAX_BODY_BYTES
    elif media_type == b"application/x-www-form-urlencoded":
        parser = FormParser(request.headers, _bounded_body(request), max_fields=5)
    else:
        return FormData()
    try:
        return await parser.parse()
    except (MultiPartException, MultipartParseError):
        raise FileValidationError(400, "CORRUPTED_FILE", "잘못된 업로드 요청입니다.") from None


async def read_and_validate_upload(request: Request) -> ValidatedUpload:
    """
    multipart/form-data의 'file' 필드를 디스크 스풀링 없이 RAM으로 읽어 검증합니다.
    검증 순서:
    1) Content-Length 사전 크기 확인
    2) 실제 본문 크기를 제한하며 메모리에서 multipart 파싱 (파일명 미조회)
    3) 4MB 초과 여부 확인 -> 413 FILE_TOO_LARGE
    4) 매직 바이트(%PDF-, \\x89PNG, \\xFF\\xD8\\xFF) 확인 -> 불일치 시 415 UNSUPPORTED_FILE_TYPE
    5) 기본 포맷 무결성/암호화/페이지 수 확인 -> 실패 시 422
    """
    content_length = request.headers.get("content-length")
    if content_length and content_length.isascii() and content_length.isdigit():
        length = content_length.lstrip("0")
        if len(length) > len(str(MAX_BODY_BYTES)) or int(length or "0") > MAX_BODY_BYTES:
            raise _file_too_large()

    form = await _parse_upload_form(request)
    try:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise FileValidationError(
                422,
                "CORRUPTED_FILE",
                "업로드할 file 필드가 누락되었습니다.",
            )

        # 최대 4MB + 1바이트까지만 읽어 초과 여부를 즉시 판별
        file_bytes = await upload.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await form.close()

    if len(file_bytes) == 0:
        raise FileValidationError(422, "CORRUPTED_FILE", "빈 파일은 분석할 수 없습니다.")

    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise _file_too_large()

    # 확장자나 Content-Type이 아닌 파일 선두 매직 바이트로만 형식 판별
    if file_bytes.startswith(MAGIC_PDF):
        page_count = _inspect_pdf_bytes(file_bytes)
        return ValidatedUpload(
            file_bytes=file_bytes,
            file_type="PDF",
            width=595,
            height=842,
            page_count=page_count,
        )

    if file_bytes.startswith(MAGIC_PNG):
        width, height = _parse_png_dimensions(file_bytes)
        return ValidatedUpload(
            file_bytes=file_bytes,
            file_type="IMAGE",
            width=width,
            height=height,
            page_count=1,
        )

    if file_bytes.startswith(MAGIC_JPEG):
        width, height = _parse_jpeg_dimensions(file_bytes)
        return ValidatedUpload(
            file_bytes=file_bytes,
            file_type="IMAGE",
            width=width,
            height=height,
            page_count=1,
        )

    raise FileValidationError(
        415,
        "UNSUPPORTED_FILE_TYPE",
        "지원하지 않는 파일 형식입니다. PNG, JPEG, PDF만 업로드할 수 있습니다.",
    )
