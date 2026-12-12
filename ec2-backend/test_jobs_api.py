"""
test_jobs_api.py
- 이슈 #30(매직 바이트·크기·메모리 읽기), #35(무민감 로깅), #32(GET /mask-types, POST /jobs) 검증 테스트
"""

import io
import logging
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

# 레포지토리 루트에서 pytest ec2-backend -q 실행 시에도 ec2-backend 모듈을 찾도록 경로 추가
BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import httpx
from fastapi.testclient import TestClient

from logging_config import AUDIT_LOGGER_NAME
import main


def _make_valid_png(width: int = 320, height: int = 240) -> bytes:
    """실제 유효한 PNG 매직 바이트와 IHDR 청크를 가진 최소 PNG 바이트를 생성합니다."""
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr_crc = zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF
    ihdr_chunk = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + struct.pack(">I", ihdr_crc)
    iend_crc = zlib.crc32(b"IEND") & 0xFFFFFFFF
    iend_chunk = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", iend_crc)
    return signature + ihdr_chunk + iend_chunk


def _make_valid_pdf(page_count: int = 2, encrypted: bool = False) -> bytes:
    """테스트용 최소 PDF 바이트를 생성합니다."""
    pages = b"\n".join(f"{i + 1} 0 obj << /Type /Page >> endobj".encode("ascii") for i in range(page_count))
    enc = b"\n/Encrypt << /V 2 >>" if encrypted else b""
    return b"%PDF-1.7\n" + pages + enc + b"\n%%EOF"


class ListLogHandler(logging.Handler):
    """감사 로그 출력 문자열을 메모리에 수집하는 테스트용 핸들러"""

    def __init__(self):
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(self.format(record))


class TestJobsAndSecurity(unittest.TestCase):
    VALID_CLIENT_ID = "11111111-2222-4333-8444-555555555555"

    def setUp(self):
        self.client = TestClient(main.app, raise_server_exceptions=False)
        self.audit_logger = logging.getLogger(AUDIT_LOGGER_NAME)
        self.log_handler = ListLogHandler()
        if self.audit_logger.handlers:
            self.log_handler.setFormatter(self.audit_logger.handlers[0].formatter)
        self.audit_logger.addHandler(self.log_handler)

    def tearDown(self):
        self.audit_logger.removeHandler(self.log_handler)

    def test_missing_or_invalid_client_id_returns_400(self):
        """X-Client-Id 누락 또는 잘못된 UUID 형식 시 400 INVALID_CLIENT_ID 반환 확인"""
        res_missing = self.client.get("/api/v1/mask-types")
        self.assertEqual(res_missing.status_code, 400)
        self.assertEqual(res_missing.json()["error"]["code"], "INVALID_CLIENT_ID")

        res_bad = self.client.get("/api/v1/mask-types", headers={"X-Client-Id": "not-a-uuid"})
        self.assertEqual(res_bad.status_code, 400)
        self.assertEqual(res_bad.json()["error"]["code"], "INVALID_CLIENT_ID")

    def test_get_mask_types_contract(self):
        """GET /api/v1/mask-types가 표준 유형 목록과 rrn_mode 옵션을 반환하는지 확인"""
        res = self.client.get("/api/v1/mask-types", headers={"X-Client-Id": self.VALID_CLIENT_ID})
        self.assertEqual(res.status_code, 200)
        body = res.json()
        codes = [item["code"] for item in body["mask_types"]]
        self.assertIn("RRN", codes)
        self.assertIn("PHONE", codes)
        self.assertEqual(body["options"]["rrn_mode"], ["FULL", "BACK_ONLY"])

    def test_spoofed_extension_rejected_with_415_and_no_temp_file(self):
        """위조 확장자(.png지만 실제 내용은 EXE) 업로드 시 415 반환 및 /tmp 미생성 확인 (#30)"""
        fake_png = b"MZ\x90\x00ThisIsExecutableNotPng"
        with patch.object(tempfile.SpooledTemporaryFile, "rollover", side_effect=AssertionError) as rollover:
            res = self.client.post(
                "/api/v1/jobs",
                headers={"X-Client-Id": self.VALID_CLIENT_ID},
                files={"file": ("secret_salary_list.png", io.BytesIO(fake_png), "image/png")},
            )
        rollover.assert_not_called()
        self.assertEqual(res.status_code, 415)
        self.assertEqual(res.json()["error"]["code"], "UNSUPPORTED_FILE_TYPE")

        # 무민감 로깅 확인: 원본 파일명과 X-Client-Id가 로그에 없어야 함 (#35)
        joined_logs = "\n".join(self.log_handler.messages)
        self.assertNotIn("secret_salary_list", joined_logs)
        self.assertNotIn(self.VALID_CLIENT_ID, joined_logs)
        self.assertIn("error_code=UNSUPPORTED_FILE_TYPE", joined_logs)

    def test_oversized_file_over_4mb_rejected_with_413(self):
        """4MB 초과 파일 업로드 시 413 FILE_TOO_LARGE 반환 확인 (#30)"""
        oversized_pdf = b"%PDF-1.7\n" + (b"0" * (4 * 1024 * 1024 + 100))
        res = self.client.post(
            "/api/v1/jobs",
            headers={"X-Client-Id": self.VALID_CLIENT_ID},
            files={"file": ("upload", io.BytesIO(oversized_pdf), "application/pdf")},
        )
        self.assertEqual(res.status_code, 413)
        self.assertEqual(res.json()["error"]["code"], "FILE_TOO_LARGE")

    def test_post_jobs_png_success_and_db_lifecycle(self):
        """유효 PNG 업로드 시 201 응답 및 RDS PROCESSING -> COMPLETED 갱신 흐름 확인 (#32)"""
        png_bytes = _make_valid_png(640, 480)
        recorded_calls: list[tuple] = []

        with (
            patch.object(main, "_try_db_create_job", side_effect=lambda **kw: recorded_calls.append(("create", kw))),
            patch.object(main, "_try_db_complete_job", side_effect=lambda **kw: recorded_calls.append(("complete", kw))),
        ):
            res = self.client.post(
                "/api/v1/jobs",
                headers={"X-Client-Id": self.VALID_CLIENT_ID},
                files={"file": ("upload", io.BytesIO(png_bytes), "image/png")},
            )

        self.assertEqual(res.status_code, 201)
        body = res.json()
        self.assertEqual(body["status"], "COMPLETED")
        self.assertEqual(body["file_type"], "IMAGE")
        self.assertEqual(body["pipeline_mode"], "IMAGE")
        self.assertEqual(body["pages"][0]["width"], 640.0)
        self.assertEqual(body["pages"][0]["height"], 480.0)
        self.assertGreater(body["summary"]["detected_count"], 0)
        self.assertTrue(body["expires_at"].endswith("Z"))

        # RRN 탐지 항목에 parts.back이 포함되어 있는지 확인
        rrn_items = [d for d in body["detections"] if d["type"] == "RRN"]
        self.assertEqual(len(rrn_items), 1)
        self.assertIn("back", rrn_items[0]["parts"])

        # RDS 상태 전이(create -> complete) 확인
        self.assertEqual(recorded_calls[0][0], "create")
        self.assertEqual(recorded_calls[1][0], "complete")
        self.assertEqual(recorded_calls[0][1]["job_id"], body["job_id"])

    def test_post_jobs_pdf_success(self):
        """유효 PDF 업로드 시 201 응답과 페이지별 좌표 반환 확인 (#32)"""
        pdf_bytes = _make_valid_pdf(page_count=2)
        res = self.client.post(
            "/api/v1/jobs",
            headers={"X-Client-Id": self.VALID_CLIENT_ID},
            files={"file": ("upload", io.BytesIO(pdf_bytes), "application/pdf")},
        )
        self.assertEqual(res.status_code, 201)
        body = res.json()
        self.assertEqual(body["file_type"], "PDF")
        self.assertEqual(body["pipeline_mode"], "HYBRID_PDF")
        self.assertEqual(body["page_count"], 2)
        self.assertEqual(len(body["pages"]), 2)

    def test_worker_failure_records_error_code_in_rds(self):
        """탐지 워커 실패 시 RDS에 FAILED와 error_code가 기록되고 502 반환 확인 (#32)"""
        png_bytes = _make_valid_png(300, 300)
        failed_calls: list[dict] = []

        with (
            patch.object(main, "_try_db_create_job"),
            patch.object(main, "_try_db_fail_job", side_effect=lambda **kw: failed_calls.append(kw)),
            patch.object(main, "invoke_detect_worker", side_effect=main.AppError(502, "WORKER_ERROR", "워커 오류")),
        ):
            res = self.client.post(
                "/api/v1/jobs",
                headers={"X-Client-Id": self.VALID_CLIENT_ID},
                files={"file": ("upload", io.BytesIO(png_bytes), "image/png")},
            )

        self.assertEqual(res.status_code, 502)
        self.assertEqual(res.json()["error"]["code"], "WORKER_ERROR")
        self.assertEqual(len(failed_calls), 1)
        self.assertEqual(failed_calls[0]["error_code"], "WORKER_ERROR")

    def test_unhandled_exception_logs_only_class_name_without_traceback(self):
        """전역 예외 핸들러가 스택 트레이스 없이 예외 클래스명만 기록하는지 확인 (#35)"""
        png_bytes = _make_valid_png(300, 300)

        with patch.object(
            main,
            "_try_db_create_job",
            side_effect=RuntimeError("SENSITIVE_OCR_TEXT_SHOULD_NOT_APPEAR"),
        ):
            res = self.client.post(
                "/api/v1/jobs",
                headers={"X-Client-Id": self.VALID_CLIENT_ID},
                files={"file": ("sensitive_doc.png", io.BytesIO(png_bytes), "image/png")},
            )

        self.assertEqual(res.status_code, 500)
        joined_logs = "\n".join(self.log_handler.messages)
        self.assertIn("exc_type=RuntimeError", joined_logs)
        self.assertNotIn("Traceback", joined_logs)
        self.assertNotIn("SENSITIVE_OCR_TEXT_SHOULD_NOT_APPEAR", joined_logs)
        self.assertNotIn("sensitive_doc.png", joined_logs)


class TestMultipartStream(unittest.IsolatedAsyncioTestCase):
    async def test_upload_limits_without_disk_rollover(self):
        mib = 1024 * 1024
        filename = "private-document.png"
        marker = b"PRIVATE_CONTENT_MARKER"
        header = (
            f'--test\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n\r\n'
        ).encode()
        cases = [
            # File size, declared length, expected status, should read closing boundary
            (2 * mib, None, 201, True),
            (4 * mib, "1", 201, True),
            (4 * mib + 1, None, 413, True),
            (5 * mib, None, 413, False),
            (5 * mib, "1", 413, False),
        ]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            for size, declared_length, status, should_finish in cases:
                with self.subTest(size=size, declared_length=declared_length):
                    read_boundary = False
                    payload = (_make_valid_png() + marker).ljust(size, b"x")

                    async def stream():
                        nonlocal read_boundary
                        yield header
                        for offset in range(0, size, mib):
                            yield payload[offset:offset + mib]
                        read_boundary = True
                        yield b"\r\n--test--\r\n"

                    headers = {
                        "X-Client-Id": TestJobsAndSecurity.VALID_CLIENT_ID,
                        "Content-Type": "multipart/form-data; boundary=test",
                    }
                    if declared_length is not None:
                        headers["Content-Length"] = declared_length
                    with (
                        patch.object(tempfile.SpooledTemporaryFile, "rollover", side_effect=AssertionError) as rollover,
                        patch.object(main, "_try_db_create_job"),
                        patch.object(main, "_try_db_complete_job"),
                        self.assertLogs(AUDIT_LOGGER_NAME) as audit,
                    ):
                        response = await client.post("/api/v1/jobs", headers=headers, content=stream())

                    rollover.assert_not_called()
                    self.assertEqual(response.status_code, status)
                    self.assertEqual(read_boundary, should_finish)
                    if status == 413:
                        self.assertEqual(response.json()["error"]["code"], "FILE_TOO_LARGE")
                    logs = "\n".join(audit.output)
                    for sensitive in (filename, marker.decode(), TestJobsAndSecurity.VALID_CLIENT_ID):
                        self.assertNotIn(sensitive, logs)


if __name__ == "__main__":
    unittest.main()
