"""DETECT 핸들러 로컬 호출 테스트. 가상 데이터만 쓰고, 모델이 없으면 skip한다."""

import base64
import json
import logging
import re
import sys
import types
from pathlib import Path

import cv2
import lambda_function
import numpy as np
import pymupdf
import pytest
from face_detector import MODEL_NAME

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "lambda-worker"
MODELS = WORKER / "models"
DATASET = ROOT / "tests" / "dataset" / "files"

pytestmark = pytest.mark.skipif(
    not (MODELS / "ner" / "model_int8.onnx").exists() or not (MODELS / "face" / MODEL_NAME).exists(),
    reason="NER·YuNet 모델 없음",
)

JOB = "550e8400-e29b-41d4-a716-446655440000"
PHONE = "010-4321-8765"  # 가상 번호
RRN = "900101-1234567"  # 가상 형식 번호


@pytest.fixture(autouse=True)
def _model_dir(monkeypatch):
    monkeypatch.setenv("MODEL_DIR", str(MODELS))


def event(data: bytes, file_type: str, **extra) -> dict:
    e = {"action": "DETECT", "job_id": JOB, "file_type": file_type, "file_base64": base64.b64encode(data).decode()}
    e.update(extra)
    return e


def call(data: bytes, file_type: str) -> dict:
    return lambda_function.lambda_handler(event(data, file_type), None)


def electronic_pdf(*lines: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for i, text in enumerate(lines):
        page.insert_text((72, 100 + i * 30), text, fontsize=14, fontname="helv")
    data = doc.tobytes()
    doc.close()
    return data


def dataset(name: str) -> bytes:
    path = DATASET / name
    if not path.exists():
        pytest.skip("#41 데이터셋 없음")
    return path.read_bytes()


def is_polygon(poly) -> bool:
    return len(poly) == 4 and all(len(p) == 2 and all(isinstance(v, float | int) for v in p) for p in poly)


def check_contract(resp: dict) -> None:
    """docs/06 2장 응답 예시와 같은 구조인지 확인한다."""
    assert set(resp) == {
        "ok", "job_id", "pipeline_mode", "page_count", "pages", "summary", "detections", "text_boxes",
    }
    assert resp["ok"] is True and resp["job_id"] == JOB
    assert resp["pipeline_mode"] in {"ELECTRONIC_PDF", "SCANNED_PDF", "HYBRID_PDF", "IMAGE"}
    assert resp["page_count"] == len(resp["pages"]) >= 1
    for i, page in enumerate(resp["pages"], start=1):
        assert set(page) - {"preset"} == {"page", "mode", "width", "height"} and page["page"] == i
        assert page["mode"] in {"ELECTRONIC", "SCANNED", "IMAGE"}
        assert isinstance(page["width"], float) and isinstance(page["height"], float)
    assert set(resp["summary"]) == {"detected_count", "by_type"}
    assert resp["summary"]["detected_count"] == len(resp["detections"])
    counts: dict[str, int] = {}
    for n, d in enumerate(resp["detections"], start=1):
        assert {"id", "page", "type", "source", "score", "polygon"} <= set(d) <= {
            "id", "page", "type", "source", "score", "polygon", "parts", "kind",
        }
        assert d["id"] == f"d{n}" and 1 <= d["page"] <= resp["page_count"]
        assert d["source"] in {"REGEX", "ANCHOR", "NER", "FACE", "CODE"}
        assert 0 <= d["score"] <= 1 and is_polygon(d["polygon"])
        if d["type"] == "CODE":
            assert d["kind"] in {"QR", "BARCODE"}
        if "parts" in d:
            assert d["type"] == "RRN" and set(d["parts"]) == {"back"} and is_polygon(d["parts"]["back"])
        counts[d["type"]] = counts.get(d["type"], 0) + 1
    assert resp["summary"]["by_type"] == counts
    for n, b in enumerate(resp["text_boxes"], start=1):
        assert set(b) == {"id", "page", "polygon"} and b["id"] == f"t{n}" and is_polygon(b["polygon"])
    json.dumps(resp)  # JSON 직렬화 가능


def test_PNG_송장():
    resp = call(dataset("01_shipping_label.png"), "IMAGE")
    check_contract(resp)
    assert resp["pipeline_mode"] == "IMAGE"
    assert {k:v for k,v in resp["pages"][0].items() if k!="preset"} == {"page": 1, "mode": "IMAGE", "width": 900.0, "height": 600.0}
    types_ = set(resp["summary"]["by_type"])
    assert {"NAME", "PHONE", "ADDRESS", "CODE"} <= types_
    assert resp["text_boxes"]


def test_JPEG():
    image = cv2.imdecode(np.frombuffer(dataset("02_receipt.png"), np.uint8), cv2.IMREAD_COLOR)
    ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 92])
    assert ok
    resp = call(jpeg.tobytes(), "IMAGE")
    check_contract(resp)
    assert {"PHONE", "CARD"} <= set(resp["summary"]["by_type"])


def test_전자_PDF와_RRN_뒷자리():
    resp = call(electronic_pdf(f"Phone: {PHONE}", f"ID: {RRN}", "mail: test.user@example.com"), "PDF")
    check_contract(resp)
    assert resp["pipeline_mode"] == "ELECTRONIC_PDF"
    assert resp["pages"] == [{"page": 1, "mode": "ELECTRONIC", "width": 595.0, "height": 842.0}]
    assert {"PHONE", "RRN", "EMAIL"} <= set(resp["summary"]["by_type"])
    (rrn,) = [d for d in resp["detections"] if d["type"] == "RRN"]
    back, whole = rrn["parts"]["back"], rrn["polygon"]
    assert min(p[0] for p in back) > min(p[0] for p in whole)
    assert max(p[0] for p in back) == pytest.approx(max(p[0] for p in whole), abs=0.1)


def test_스캔_PDF():
    resp = call(dataset("04_scanned_doc.pdf"), "PDF")
    check_contract(resp)
    assert resp["pipeline_mode"] == "SCANNED_PDF"
    assert resp["pages"][0]["mode"] == "SCANNED"
    assert "PHONE" in resp["summary"]["by_type"]


def test_혼합_PDF():
    resp = call(dataset("05_hybrid_doc.pdf"), "PDF")
    check_contract(resp)
    assert resp["pipeline_mode"] == "HYBRID_PDF"
    assert [p["mode"] for p in resp["pages"]] == ["ELECTRONIC", "SCANNED"]
    assert {d["page"] for d in resp["detections"]} == {1, 2}


def _encrypted_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 50), "Encrypted")
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw1", owner_pw="pw1")
    doc.close()
    return data


def _many_pages() -> bytes:
    doc = pymupdf.open()
    for _ in range(11):
        doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


@pytest.mark.parametrize(
    "data,file_type,code",
    [
        (b"\x89PNG\r\n\x1a\nCORRUPTED_DATA", "IMAGE", "CORRUPTED_FILE"),
        (b"%PDF-1.7\nbroken body", "PDF", "CORRUPTED_FILE"),
        (b"plain text not an image", "IMAGE", "CORRUPTED_FILE"),
        (_encrypted_pdf(), "PDF", "ENCRYPTED_PDF"),
        (_many_pages(), "PDF", "TOO_MANY_PAGES"),
    ],
)
def test_오류_응답_형식과_코드(data, file_type, code):
    assert call(data, file_type) == {"ok": False, "job_id": JOB, "error_code": code}


def test_잘못된_요청은_WORKER_ERROR_또는_CORRUPTED():
    bad_action = event(b"x", "PDF", action="UNKNOWN")
    assert lambda_function.lambda_handler(bad_action, None)["error_code"] == "WORKER_ERROR"
    bad_type = event(b"x", "GIF")
    assert lambda_function.lambda_handler(bad_type, None)["error_code"] == "WORKER_ERROR"
    bad_b64 = {"action": "DETECT", "job_id": JOB, "file_type": "PDF", "file_base64": "***not base64***"}
    assert lambda_function.lambda_handler(bad_b64, None)["error_code"] == "CORRUPTED_FILE"
    assert lambda_function.lambda_handler({}, None) == {"ok": False, "job_id": None, "error_code": "WORKER_ERROR"}


def test_예상_밖_예외는_WORKER_ERROR(monkeypatch, caplog):
    def boom(_):
        raise RuntimeError("SECRET-TEXT-IN-MESSAGE")

    monkeypatch.setattr(lambda_function, "_detect_pdf_file", boom)
    with caplog.at_level(logging.INFO):
        resp = call(electronic_pdf("hello world, this is a test"), "PDF")
    assert resp == {"ok": False, "job_id": JOB, "error_code": "WORKER_ERROR"}
    assert "RuntimeError" in caplog.text and "WORKER_ERROR" in caplog.text
    assert "SECRET-TEXT" not in caplog.text


def test_로그와_응답_오류에_원문이_없다(caplog, capsys):
    data = electronic_pdf(f"Phone: {PHONE}", f"ID: {RRN}")
    encoded = base64.b64encode(data).decode()
    with caplog.at_level(logging.DEBUG):
        ok = call(data, "PDF")
        err = call(b"%PDF-1.7\nSECRET-BODY " + PHONE.encode(), "PDF")
        call(b"\x89PNG\r\n\x1a\n" + PHONE.encode(), "IMAGE")
    assert ok["ok"] and not err["ok"]
    out = capsys.readouterr()
    for blob in (caplog.text, out.out, out.err, json.dumps(err)):
        assert PHONE not in blob and RRN not in blob and "SECRET-BODY" not in blob
        assert encoded[:40] not in blob


def test_이벤트에서_Base64_참조를_놓는다():
    e = event(electronic_pdf("Phone: " + PHONE), "PDF")
    lambda_function.lambda_handler(e, None)
    assert "file_base64" not in e


def test_전역에_사용자_데이터가_남지_않는다():
    call(electronic_pdf(f"Phone: {PHONE}"), "PDF")
    call(dataset("01_shipping_label.png"), "IMAGE")
    names = ["lambda_function", "image_detector", "pdf_detector", "masking", "ner_detector",
             "face_detector", "ocr_chars", "pii_detector", "pdf_coords", "code_detector"]
    for name in names:
        for key, value in vars(sys.modules[name]).items():
            if key.startswith("__") or key.isupper() or isinstance(value, types.ModuleType | type | types.FunctionType):
                continue
            assert not isinstance(value, bytes | bytearray | np.ndarray), (name, key)
            if isinstance(value, str):
                assert PHONE not in value
    # 캐시는 모델 자산만
    import ner_detector

    assert isinstance(ner_detector._MODEL, tuple) and len(ner_detector._MODEL) == 3


def test_S3_boto3_코드가_없다():
    for path in WORKER.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        # 이 파일들의 주석·문서 문자열이 아니라 import와 호출을 본다
        assert not re.search(r"^\s*(import|from)\s+(boto3|botocore)", text, re.MULTILINE), path.name
        for line in text.splitlines():
            code = line.split("#", 1)[0]
            assert not re.search(r"boto3|botocore|s3://|\.s3\.|\bget_object\(|\bput_object\(", code), (path.name, line)
    assert "boto3" not in (WORKER / "requirements.txt").read_text(encoding="utf-8")


def test_응답이_docs06_예시와_같은_구조():
    """docs/06 예시의 키 구조(최상위, pages, summary)를 그대로 따른다."""
    resp = call(dataset("05_hybrid_doc.pdf"), "PDF")
    example_keys = ["ok", "job_id", "pipeline_mode", "page_count", "pages", "summary", "detections", "text_boxes"]
    assert list(resp) == example_keys
    assert [k for k in resp["pages"][0] if k!="preset"] == ["page", "mode", "width", "height"]
    assert list(resp["summary"]) == ["detected_count", "by_type"]
    assert list(resp["detections"][0])[:6] == ["id", "page", "type", "source", "score", "polygon"]
    assert list(resp["text_boxes"][0]) == ["id", "page", "polygon"]
