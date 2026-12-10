"""로컬 데모 HTTP 서버(표준 라이브러리 `http.server`). `127.0.0.1`에만 바인딩한다.

- `GET /`: 단일 HTML 페이지(`static/index.html`). 외부 CDN·폰트·요청 없음.
- `GET /api/info`: 모드와 경고 문구.
- `POST /api/detect`: 요청 본문이 파일 바이트 자체(`application/octet-stream`). 10MB까지.
  응답 JSON: `result`(Lambda 응답 그대로), `display`(화면 표시용 쪽 이미지와 배율), `analysis`, `elapsed_ms`.

개인정보 보호: 업로드는 메모리에서만 다루고 `finally`에서 참조를 지운다. 디스크에 쓰지 않는다.
로그에는 메서드, 경로, 상태 코드, 처리 시간만 남긴다.
"""

from __future__ import annotations

import base64
import json
import sys
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .core import (
    ANALYSIS_LIMIT,
    UPLOAD_LIMIT,
    DemoError,
    error_message,
    make_analysis_copy,
    render_pdf_pages,
    sniff,
)

HOST = "127.0.0.1"  # 바꾸는 옵션을 두지 않는다(로컬 전용)
STATIC = Path(__file__).resolve().parent / "static"
BANNERS = {
    "lambda": "--lambda 모드에서는 올린 파일이 AWS(us-east-1) Lambda로 전송됩니다. 가상 데이터나 공유해도 되는 파일만 올리세요.",
    "local": "--local 모드: 올린 파일은 이 컴퓨터에서만 처리됩니다.",
}


def process_upload(data: bytes, detector) -> dict:
    """업로드 한 건을 처리해 응답 JSON(dict)을 만든다. 파일 바이트는 이 함수 안에서만 쓴다."""
    started = time.perf_counter()
    copy = None
    try:
        if len(data) > UPLOAD_LIMIT:
            raise DemoError("FILE_TOO_LARGE")
        kind = sniff(data)
        if kind == "PDF":
            if len(data) > ANALYSIS_LIMIT:
                raise DemoError("FILE_TOO_LARGE")
            t0 = time.perf_counter()
            result = detector.detect(data, "PDF")
            detect_ms = (time.perf_counter() - t0) * 1000
            pages = render_pdf_pages(data) if result.get("ok") else []
            display = {"file_type": "PDF", "pages": pages}
            analysis = {"bytes": len(data)}
        else:
            copy = make_analysis_copy(data)
            t0 = time.perf_counter()
            result = detector.detect(copy["bytes"], "IMAGE")
            detect_ms = (time.perf_counter() - t0) * 1000
            image_url = f"data:{copy['mime']};base64," + base64.b64encode(copy["bytes"]).decode()
            display = {
                "file_type": "IMAGE",
                "pages": [{"page": 1, "scale": 1.0, "width": copy["width"], "height": copy["height"], "image": image_url}],
            }
            analysis = {
                "bytes": len(copy["bytes"]),
                "mime": copy["mime"],
                "width": copy["width"],
                "height": copy["height"],
                "resized": copy["resized"],
                "original_size": copy["original_size"],
            }
        if not result.get("ok"):
            result = {**result, "message": error_message(result.get("error_code"))}
        return {
            "mode": detector.mode,
            "result": result,
            "display": display,
            "analysis": analysis,
            "detect_ms": round(detect_ms),
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
        }
    except DemoError as exc:
        return {
            "mode": detector.mode,
            "result": {"ok": False, "job_id": None, "error_code": exc.code, "message": error_message(exc.code)},
            "display": {"file_type": None, "pages": []},
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
        }
    finally:
        del copy, data


class DemoHandler(BaseHTTPRequestHandler):
    server_version = "DetectDemo/1.0"
    detector = None  # make_server가 설정한다

    def log_message(self, format, *args):
        # 기본 로그(클라이언트 주소 포함)를 쓰지 않는다. log_request에서 필요한 것만 남긴다.
        return

    def log_request(self, code="-", size="-"):
        elapsed = (time.perf_counter() - getattr(self, "_started", time.perf_counter())) * 1000
        path = self.path.split("?", 1)[0]
        sys.stderr.write(f"{self.command} {path} {int(code) if str(code).isdigit() else code} {elapsed:.0f}ms\n")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; connect-src 'self'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj: dict) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        self._started = time.perf_counter()
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(HTTPStatus.OK, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/info":
            mode = self.detector.mode
            self._json(HTTPStatus.OK, {"mode": mode, "banner": BANNERS[mode], "upload_limit": UPLOAD_LIMIT})
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})

    def do_POST(self):
        self._started = time.perf_counter()
        if self.path.split("?", 1)[0] != "/api/detect":
            self._json(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})
            return
        length = self.headers.get("Content-Length")
        if length is None or not length.isdigit():
            self._json(HTTPStatus.LENGTH_REQUIRED, {"error": "LENGTH_REQUIRED"})
            return
        size = int(length)
        if size > UPLOAD_LIMIT:
            self.close_connection = True
            self._json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"result": {"ok": False, "error_code": "FILE_TOO_LARGE", "message": error_message("FILE_TOO_LARGE")}},
            )
            return
        data = self.rfile.read(size)
        try:
            body = process_upload(data, self.detector)
        finally:
            del data
        self._json(HTTPStatus.OK, body)


def make_server(detector, port: int = 8765) -> HTTPServer:
    """`127.0.0.1:port`에 바인딩한 서버를 만든다. port=0이면 빈 포트를 고른다."""
    handler = type("BoundDemoHandler", (DemoHandler,), {"detector": detector})
    return HTTPServer((HOST, port), handler)
