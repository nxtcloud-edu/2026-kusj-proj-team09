"""탐지 데모 단위 테스트. AWS 호출은 모킹하고 가상 데이터만 쓴다.

실행: `pytest scripts/detect_demo -q` (Pillow, pypdfium2, boto3 필요. lambda-worker 모델은 필요 없음)
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import socket
import tempfile
import threading
from pathlib import Path

import pytest
from PIL import Image

from . import core, server
from .__main__ import build_parser
from .detector import LambdaDetector

FAKE_OK = {
    "ok": True,
    "job_id": "j",
    "pipeline_mode": "IMAGE",
    "page_count": 1,
    "pages": [{"page": 1, "mode": "IMAGE", "width": 40.0, "height": 20.0}],
    "summary": {"detected_count": 1, "by_type": {"PHONE": 1}},
    "detections": [
        {"id": "d1", "page": 1, "type": "PHONE", "source": "REGEX", "score": 0.9,
         "polygon": [[1, 1], [10, 1], [10, 5], [1, 5]]}
    ],
    "text_boxes": [],
}


class FakeDetector:
    mode = "local"

    def __init__(self, response=None):
        self.calls = []
        self.response = response or FAKE_OK

    def detect(self, data: bytes, file_type: str) -> dict:
        self.calls.append((len(data), file_type, data[:8]))
        return self.response


def png(w=40, h=20, color=(200, 10, 10)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def jpeg_with_orientation(w=60, h=20, orientation=6) -> bytes:
    img = Image.new("RGB", (w, h), (0, 120, 200))
    exif = img.getexif()
    exif[274] = orientation
    exif[271] = "TestCameraMake"
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def pdf_bytes(pages=1, rotate=0) -> bytes:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument.new()
    for _ in range(pages):
        page = doc.new_page(595, 842)
        if rotate:
            page.set_rotation(rotate)
        page.close()
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


# --- 분석용 사본 ----------------------------------------------------------------


def test_형식_판별():
    assert core.sniff(png()) == "PNG"
    assert core.sniff(jpeg_with_orientation()) == "JPEG"
    assert core.sniff(pdf_bytes()) == "PDF"
    with pytest.raises(core.DemoError) as err:
        core.sniff(b"plain text")
    assert err.value.code == "UNSUPPORTED_FILE_TYPE"


def test_EXIF_회전을_반영하고_EXIF를_지운다():
    copy = core.make_analysis_copy(jpeg_with_orientation(60, 20, orientation=6))
    assert (copy["width"], copy["height"]) == (20, 60)  # 90도 회전
    assert copy["mime"] == "image/jpeg" and not copy["resized"]
    with Image.open(io.BytesIO(copy["bytes"])) as out:
        assert out.size == (20, 60)
        assert 274 not in out.getexif() and 271 not in out.getexif()


def test_PNG는_PNG로_다시_인코딩():
    copy = core.make_analysis_copy(png(40, 20))
    assert copy["mime"] == "image/png" and (copy["width"], copy["height"]) == (40, 20)


def test_4MB를_넘으면_장변_2400px_이하_JPEG로_줄인다():
    import numpy as np

    rng = np.random.default_rng(0)
    noisy = Image.fromarray(rng.integers(0, 255, (1800, 3000, 3), dtype=np.uint8))
    buf = io.BytesIO()
    noisy.save(buf, "PNG")
    data = buf.getvalue()
    assert len(data) > core.ANALYSIS_LIMIT
    copy = core.make_analysis_copy(data)
    assert copy["resized"] and copy["mime"] == "image/jpeg"
    assert max(copy["width"], copy["height"]) <= 2400
    assert copy["width"] == 2400 and copy["height"] == 1440  # 비율 유지
    assert len(copy["bytes"]) <= core.ANALYSIS_LIMIT
    assert copy["original_size"] == [3000, 1800]


def test_손상된_이미지는_CORRUPTED_FILE():
    with pytest.raises(core.DemoError) as err:
        core.make_analysis_copy(b"\x89PNG\r\n\x1a\nbroken")
    assert err.value.code == "CORRUPTED_FILE"


# --- PDF 렌더링과 좌표 변환 ------------------------------------------------------------


def test_PDF_쪽_렌더링_배율과_최대_10쪽():
    pages = core.render_pdf_pages(pdf_bytes(12), display_width=500)
    assert len(pages) == 10
    p = pages[0]
    assert p["scale"] == pytest.approx(500 / 595)
    assert p["width"] == 500 and abs(p["height"] - 842 * 500 / 595) <= 1
    assert p["image"].startswith("data:image/png;base64,")


def test_회전된_PDF는_회전_반영_크기로_렌더링():
    (p,) = core.render_pdf_pages(pdf_bytes(1, rotate=90), display_width=842)
    assert p["width"] == 842 and abs(p["height"] - 595) <= 1  # 화면 기준 가로가 긴 쪽


def test_열수_없는_PDF는_빈_렌더링():
    assert core.render_pdf_pages(b"%PDF-1.7\nbroken") == []


def test_좌표_변환_이미지와_PDF():
    # 이미지: 사본 픽셀 × (표시 너비 / pages[0].width)
    s = core.display_scale("IMAGE", {"width": 1200.0}, {"width": 600})
    assert s == 0.5
    assert core.to_display([[100, 50], [300, 50], [300, 80], [100, 80]], s) == [[50, 25], [150, 25], [150, 40], [50, 40]]
    # PDF: pt × scale (200 DPI면 200/72)
    s = core.display_scale("PDF", {"width": 595.0}, {"width": 1653, "scale": 200 / 72})
    assert core.to_display([[72, 72]], s)[0] == pytest.approx([200, 200])


def test_오류_코드_설명():
    assert "암호" in core.error_message("ENCRYPTED_PDF")
    assert "10쪽" in core.error_message("TOO_MANY_PAGES")
    assert "손상" in core.error_message("CORRUPTED_FILE")
    assert core.error_message("WORKER_ERROR")
    assert core.error_message("NOPE") == "알 수 없는 오류입니다."
    assert core.error_message(None) == "알 수 없는 오류입니다."


# --- 업로드 처리 --------------------------------------------------------------------


def test_이미지_업로드는_사본을_보내고_표시_이미지를_돌려준다():
    det = FakeDetector()
    body = server.process_upload(jpeg_with_orientation(60, 20), det)
    (_size, ftype, head) = det.calls[0]
    assert ftype == "IMAGE" and head.startswith(b"\xff\xd8\xff")
    assert body["result"]["ok"] and body["display"]["file_type"] == "IMAGE"
    page = body["display"]["pages"][0]
    assert (page["width"], page["height"]) == (20, 60) and page["image"].startswith("data:image/jpeg;base64,")
    assert body["analysis"]["width"] == 20


def test_PDF_업로드는_원본을_보낸다():
    det = FakeDetector({**FAKE_OK, "pipeline_mode": "SCANNED_PDF"})
    data = pdf_bytes(2)
    body = server.process_upload(data, det)
    assert det.calls[0][0] == len(data) and det.calls[0][1] == "PDF"
    assert len(body["display"]["pages"]) == 2


def test_오류_응답에_설명을_붙인다():
    det = FakeDetector({"ok": False, "job_id": "j", "error_code": "ENCRYPTED_PDF"})
    body = server.process_upload(pdf_bytes(1), det)
    assert body["result"]["error_code"] == "ENCRYPTED_PDF" and "암호" in body["result"]["message"]
    assert body["display"]["pages"] == []


def test_형식이_다르거나_너무_크면_탐지를_부르지_않는다():
    det = FakeDetector()
    assert server.process_upload(b"hello", det)["result"]["error_code"] == "UNSUPPORTED_FILE_TYPE"
    big_pdf = b"%PDF-1.7\n" + b"0" * (core.ANALYSIS_LIMIT + 1)
    assert server.process_upload(big_pdf, det)["result"]["error_code"] == "FILE_TOO_LARGE"
    assert det.calls == []


# --- 서버 --------------------------------------------------------------------------


@pytest.fixture()
def running(monkeypatch, tmp_path):
    """임시 디렉터리를 비어 있는 폴더로 바꾸고 서버를 띄운다."""
    watched = tmp_path / "tmp"
    watched.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(watched))
    for var in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(var, str(watched))
    det = FakeDetector()
    srv = server.make_server(det, 0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv, det, watched
    srv.shutdown()
    srv.server_close()


def _post(srv, data: bytes, headers=None):
    conn = http.client.HTTPConnection(*srv.server_address, timeout=30)
    conn.request("POST", "/api/detect", body=data, headers=headers or {"Content-Type": "application/octet-stream"})
    resp = conn.getresponse()
    out = resp.status, json.loads(resp.read())
    conn.close()
    return out


def _snapshot(*dirs: Path) -> set[str]:
    files = set()
    for d in dirs:
        for root, _, names in os.walk(d):
            files |= {os.path.join(root, n) for n in names}
    return files


def test_서버는_127_0_0_1에만_바인딩한다(running):
    srv, _, _ = running
    assert srv.server_address[0] == "127.0.0.1"
    assert server.HOST == "127.0.0.1"
    # 호스트를 바꾸는 옵션이 없다
    options = {o for a in build_parser()._actions for o in a.option_strings}
    assert not options & {"--host", "--bind", "--address"}
    # 다른 주소(이 PC의 외부 IP)로는 접속할 수 없다
    try:
        other = socket.gethostbyname(socket.gethostname())
    except OSError:
        other = None
    if other and not other.startswith("127."):
        with pytest.raises(OSError):
            socket.create_connection((other, srv.server_address[1]), timeout=2).close()


def test_업로드_처리_후_임시_파일이_남지_않는다(running):
    srv, _det, watched = running
    repo = Path(__file__).resolve().parents[2]
    before_repo = _snapshot(repo / "scripts", repo / "tests")
    status, body = _post(srv, jpeg_with_orientation(80, 40))
    assert status == 200 and body["result"]["ok"]
    status, body = _post(srv, pdf_bytes(2))
    assert status == 200
    assert list(watched.iterdir()) == []  # 임시 디렉터리가 비어 있다
    after = _snapshot(repo / "scripts", repo / "tests") - before_repo
    assert not [f for f in after if "__pycache__" not in f]  # 레포에도 새 파일 없음


def test_HTML과_정보_API(running):
    srv, _, _ = running
    conn = http.client.HTTPConnection(*srv.server_address, timeout=10)
    conn.request("GET", "/")
    resp = conn.getresponse()
    html = resp.read().decode("utf-8")
    assert resp.status == 200 and "개인정보 탐지 데모" in html
    assert "http://" not in html.replace("http://127.0.0.1", "") and "https://" not in html  # 외부 요청 없음
    assert "default-src 'self'" in resp.getheader("Content-Security-Policy")
    conn.request("GET", "/api/info")
    info = json.loads(conn.getresponse().read())
    assert info["mode"] == "local" and "이 컴퓨터에서만" in info["banner"]
    conn.close()
    assert "AWS(us-east-1) Lambda로 전송" in server.BANNERS["lambda"]


def test_10MB_초과_업로드는_413(running):
    srv, det, _ = running
    conn = http.client.HTTPConnection(*srv.server_address, timeout=10)
    conn.putrequest("POST", "/api/detect")
    conn.putheader("Content-Length", str(core.UPLOAD_LIMIT + 1))
    conn.endheaders()
    resp = conn.getresponse()
    assert resp.status == 413 and json.loads(resp.read())["result"]["error_code"] == "FILE_TOO_LARGE"
    conn.close()
    assert det.calls == []


def test_로그에는_경로_상태_시간만_남긴다(running, capsys):
    srv, _, _ = running
    _post(srv, jpeg_with_orientation(80, 40))
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert lines and all(line.startswith(("POST /api/detect 200 ", "GET ")) for line in lines)
    assert "127.0.0.1" not in err and "base64" not in err


# --- Lambda 호출(모킹) ---------------------------------------------------------------


class FakeLambdaClient:
    def __init__(self, payload: dict, function_error=None):
        self.kwargs = None
        self.payload = payload
        self.function_error = function_error

    def invoke(self, **kwargs):
        self.kwargs = kwargs
        resp = {"StatusCode": 200, "Payload": io.BytesIO(json.dumps(self.payload).encode())}
        if self.function_error:
            resp["FunctionError"] = self.function_error
        return resp


def test_Lambda_호출_형식은_docs06과_같다():
    client = FakeLambdaClient(FAKE_OK)
    result = LambdaDetector(client).detect(b"\x89PNGfake", "IMAGE")
    assert result == FAKE_OK
    assert client.kwargs["FunctionName"] == "kusj-dl-18-detect-worker"
    assert client.kwargs["InvocationType"] == "RequestResponse"
    event = json.loads(client.kwargs["Payload"])
    assert event["action"] == "DETECT" and event["file_type"] == "IMAGE"
    assert base64.b64decode(event["file_base64"]) == b"\x89PNGfake"


def test_Lambda_함수_오류는_WORKER_ERROR():
    client = FakeLambdaClient({"errorType": "Runtime.ExitError"}, function_error="Unhandled")
    assert LambdaDetector(client).detect(b"x", "PDF")["error_code"] == "WORKER_ERROR"


def test_boto3_클라이언트_설정(monkeypatch):
    import boto3

    captured = {}

    def fake_client(service, config=None):
        captured["service"], captured["config"] = service, config
        return FakeLambdaClient(FAKE_OK)

    monkeypatch.setattr(boto3, "client", fake_client)
    LambdaDetector()
    cfg = captured["config"]
    assert captured["service"] == "lambda"
    assert cfg.region_name == "us-east-1" and cfg.read_timeout == 75
    assert cfg.retries["total_max_attempts"] == 1  # 재시도 끔
