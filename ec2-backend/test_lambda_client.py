"""
test_lambda_client.py
- 이슈 #36(실제 Lambda 호출 연동) 및 docs/06-lambda-contract.md 준수 검증 테스트
"""

import asyncio
import base64
import io
import json
import os
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import MagicMock, patch
import zlib

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from botocore.exceptions import ReadTimeoutError
from fastapi.testclient import TestClient

import lambda_client
import main


def _make_valid_png(width: int = 320, height: int = 240) -> bytes:
    """실제 유효한 PNG 바이트를 생성합니다."""
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr_crc = zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF
    ihdr_chunk = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + struct.pack(">I", ihdr_crc)
    iend_crc = zlib.crc32(b"IEND") & 0xFFFFFFFF
    iend_chunk = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", iend_crc)
    pixels = zlib.compress(bytes(height * (1 + 3 * width)))
    idat = b"IDAT" + pixels
    idat_chunk = struct.pack(">I", len(pixels)) + idat + struct.pack(">I", zlib.crc32(idat))
    return signature + ihdr_chunk + idat_chunk + iend_chunk


class TestRealLambdaIntegration(unittest.TestCase):
    VALID_CLIENT_ID = "11111111-2222-4333-8444-555555555555"

    def setUp(self):
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        pool = patch.object(main.db, "pool", None)
        pool.start()
        self.addCleanup(pool.stop)

    def test_create_lambda_client_enforces_us_east_1_timeout_and_no_retries(self):
        """boto3 Lambda 클라이언트가 us-east-1, read_timeout>=75, max_attempts=0으로 생성되는지 확인 (#36)"""
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("lambda_client.boto3.client") as mock_boto_client,
        ):
            os.environ.pop("AWS_REGION", None)
            lambda_client.create_lambda_client()

            mock_boto_client.assert_called_once()
            args, kwargs = mock_boto_client.call_args
            self.assertEqual(args[0], "lambda")
            self.assertEqual(kwargs["region_name"], "us-east-1")
            cfg = kwargs["config"]
            self.assertGreaterEqual(cfg.read_timeout, 75)
            self.assertEqual(cfg.retries["max_attempts"], 0)

    def test_post_jobs_invokes_real_lambda_and_parses_contract_response(self):
        """실제 Lambda RequestResponse 호출 페이로드와 정상 탐지 응답 변환을 검증 (#36)"""
        png_bytes = _make_valid_png(400, 300)
        lambda_body = {
            "ok": True,
            "job_id": "ignored-by-ec2",
            "pipeline_mode": "IMAGE",
            "page_count": 1,
            "pages": [{"page": 1, "mode": "IMAGE", "width": 400.0, "height": 300.0}],
            "summary": {"detected_count": 1, "by_type": {"PHONE": 1}},
            "detections": [
                {
                    "id": "d1",
                    "page": 1,
                    "type": "PHONE",
                    "source": "REGEX",
                    "score": 0.99,
                    "polygon": [[10.0, 20.0], [110.0, 20.0], [110.0, 40.0], [10.0, 40.0]],
                }
            ],
            "text_boxes": [
                {"id": "t1", "page": 1, "polygon": [[10.0, 20.0], [110.0, 20.0], [110.0, 40.0], [10.0, 40.0]]}
            ],
        }

        mock_stream = io.BytesIO(json.dumps(lambda_body).encode("utf-8"))
        mock_client = MagicMock()

        def invoke(**kwargs):
            with self.assertRaises(RuntimeError):
                asyncio.get_running_loop()
            return {"StatusCode": 200, "Payload": mock_stream}

        mock_client.invoke.side_effect = invoke

        with (
            patch.dict(os.environ, {"LAMBDA_FUNCTION_NAME": "kusj-dl-18-pii-detector"}),
            patch("lambda_client.create_lambda_client", return_value=mock_client),
        ):
            res = self.client.post(
                "/api/v1/jobs",
                headers={"X-Client-Id": self.VALID_CLIENT_ID},
                files={"file": ("upload", io.BytesIO(png_bytes), "image/png")},
            )

        self.assertEqual(res.status_code, 201)
        body = res.json()
        self.assertEqual(body["status"], "COMPLETED")
        self.assertTrue(mock_stream.closed)
        for key in ("pipeline_mode", "page_count", "pages", "summary", "detections", "text_boxes"):
            self.assertEqual(body[key], lambda_body[key])

        # Lambda 호출 인자 및 06-lambda-contract.md 페이로드 스키마 확인
        mock_client.invoke.assert_called_once()
        invoke_kwargs = mock_client.invoke.call_args.kwargs
        self.assertEqual(invoke_kwargs["FunctionName"], "kusj-dl-18-pii-detector")
        self.assertEqual(invoke_kwargs["InvocationType"], "RequestResponse")

        sent_payload = json.loads(invoke_kwargs["Payload"].decode("utf-8"))
        self.assertEqual(sent_payload["action"], "DETECT")
        self.assertEqual(sent_payload["job_id"], body["job_id"])
        self.assertEqual(sent_payload["file_type"], "IMAGE")
        self.assertEqual(base64.b64decode(sent_payload["file_base64"]), png_bytes)

    def test_lambda_timeout_returns_504_worker_timeout_and_marks_failed(self):
        """Lambda 호출 시간 초과 시 504 WORKER_TIMEOUT 반환 및 RDS FAILED 기록 확인 (#36)"""
        png_bytes = _make_valid_png(300, 300)
        mock_client = MagicMock()
        mock_client.invoke.side_effect = ReadTimeoutError(endpoint_url="https://lambda.us-east-1.amazonaws.com")
        failed_calls: list[dict] = []

        with (
            patch.dict(os.environ, {"LAMBDA_FUNCTION_NAME": "kusj-dl-18-pii-detector"}),
            patch("lambda_client.create_lambda_client", return_value=mock_client),
            patch.object(main, "_try_db_fail_job", side_effect=lambda **kw: failed_calls.append(kw)),
        ):
            res = self.client.post(
                "/api/v1/jobs",
                headers={"X-Client-Id": self.VALID_CLIENT_ID},
                files={"file": ("upload", io.BytesIO(png_bytes), "image/png")},
            )

        self.assertEqual(res.status_code, 504)
        self.assertEqual(res.json()["error"]["code"], "WORKER_TIMEOUT")
        self.assertEqual(len(failed_calls), 1)
        self.assertEqual(failed_calls[0]["error_code"], "WORKER_TIMEOUT")

    def test_lambda_function_error_returns_502_worker_error(self):
        """Lambda FunctionError 발생 시 502 WORKER_ERROR 반환 확인 (#36)"""
        png_bytes = _make_valid_png(300, 300)
        mock_client = MagicMock()
        mock_client.invoke.return_value = {
            "StatusCode": 200,
            "FunctionError": "Unhandled",
            "Payload": io.BytesIO(b'{"errorMessage":"Runtime exited"}'),
        }

        with (
            patch.dict(os.environ, {"LAMBDA_FUNCTION_NAME": "kusj-dl-18-pii-detector"}),
            patch("lambda_client.create_lambda_client", return_value=mock_client),
        ):
            res = self.client.post(
                "/api/v1/jobs",
                headers={"X-Client-Id": self.VALID_CLIENT_ID},
                files={"file": ("upload", io.BytesIO(png_bytes), "image/png")},
            )

        self.assertEqual(res.status_code, 502)
        self.assertEqual(res.json()["error"]["code"], "WORKER_ERROR")

    def test_lambda_domain_error_encrypted_pdf_returns_422(self):
        """Lambda가 ok=false, error_code=ENCRYPTED_PDF 반환 시 422 ENCRYPTED_PDF로 전달 확인 (#36)"""
        png_bytes = _make_valid_png(300, 300)
        mock_client = MagicMock()
        mock_client.invoke.return_value = {
            "StatusCode": 200,
            "Payload": io.BytesIO(b'{"ok": false, "job_id": "x", "error_code": "ENCRYPTED_PDF"}'),
        }

        with (
            patch.dict(os.environ, {"LAMBDA_FUNCTION_NAME": "kusj-dl-18-pii-detector"}),
            patch("lambda_client.create_lambda_client", return_value=mock_client),
        ):
            res = self.client.post(
                "/api/v1/jobs",
                headers={"X-Client-Id": self.VALID_CLIENT_ID},
                files={"file": ("upload", io.BytesIO(png_bytes), "image/png")},
            )

        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["error"]["code"], "ENCRYPTED_PDF")

    def test_worker_failures_are_mapped_and_recorded(self):
        cases = [
            ({"ok": False, "error_code": code}, {}, 422, code)
            for code in ("CORRUPTED_FILE", "TOO_MANY_PAGES")
        ] + [
            ({"errorType": "Sandbox.Timedout"}, {"FunctionError": "Unhandled"}, 504, "WORKER_TIMEOUT"),
            ({"errorMessage": "Task timed out after 60.00 seconds"}, {"FunctionError": "Unhandled"}, 504, "WORKER_TIMEOUT"),
            ({"ok": False, "error_code": "UNKNOWN"}, {}, 502, "WORKER_ERROR"),
            ({"ok": True}, {}, 502, "WORKER_ERROR"),
            (b"invalid json", {}, 502, "WORKER_ERROR"),
            (ReadTimeoutError(endpoint_url="offline"), {}, 504, "WORKER_TIMEOUT"),
        ]
        for payload, metadata, status, code in cases:
            with (
                self.subTest(payload=payload),
                patch.dict(os.environ, {"LAMBDA_FUNCTION_NAME": "offline"}),
                patch("lambda_client.create_lambda_client") as create,
                patch.object(main, "_try_db_fail_job") as fail,
            ):
                if isinstance(payload, Exception):
                    stream = MagicMock()
                    stream.read.side_effect = payload
                else:
                    stream = io.BytesIO(payload if isinstance(payload, bytes) else json.dumps(payload).encode())
                create.return_value.invoke.return_value = {"Payload": stream, **metadata}
                response = self.client.post(
                    "/api/v1/jobs",
                    headers={"X-Client-Id": self.VALID_CLIENT_ID},
                    files={"file": ("upload", _make_valid_png(), "image/png")},
                )
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["error"]["code"], code)
                fail.assert_called_once()
                self.assertEqual(fail.call_args.kwargs["error_code"], code)
                if isinstance(stream, io.BytesIO):
                    self.assertTrue(stream.closed)
                else:
                    stream.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()