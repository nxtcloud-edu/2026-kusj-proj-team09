"""Lambda 탐지 워커 진입점. 요청·응답 형식은 docs/06-lambda-contract.md 2장과 3장을 따른다.

- 이미지(PNG, JPEG)와 PDF를 받아 모든 유형의 개인정보 좌표를 반환한다. 유형 필터링은 브라우저가 한다.
- 이미지를 수정하거나 저장하지 않는다. 외부 저장소나 AWS SDK를 쓰지 않는다(입력은 Base64 이벤트뿐).

개인정보 보호(docs/02 3장): 파일 바이트, 디코딩한 이미지, OCR 결과는 핸들러 안의 지역 변수로만 두고
`finally`에서 `del`한다. 예외가 나면 에러 클래스명과 오류 코드만 로그에 남기고, 원문 텍스트·Base64·
QR 내용·파일명은 로그, 응답, 예외 메시지 어디에도 넣지 않는다.
"""

from __future__ import annotations

import base64
import binascii
import logging
import os
import re
from collections import Counter

import cv2
import numpy as np

logger = logging.getLogger("detect_worker")
logger.setLevel(logging.INFO)

MODE_IMAGE = "IMAGE"
_PNG = b"\x89PNG"
_JPEG = b"\xff\xd8\xff"
_PDF = b"%PDF-"
_JOB_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")

ERR_CORRUPTED = "CORRUPTED_FILE"
ERR_WORKER = "WORKER_ERROR"


class WorkerError(Exception):
    """오류 코드만 가진 예외. 메시지는 코드와 같다."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _safe_job_id(event: object) -> str | None:
    job_id = event.get("job_id") if isinstance(event, dict) else None
    return job_id if isinstance(job_id, str) and _JOB_ID.match(job_id) else None


def _error(job_id: str | None, code: str) -> dict:
    return {"ok": False, "job_id": job_id, "error_code": code}


def _decode_file(event: dict) -> tuple[bytes, str]:
    """요청 검증과 Base64 디코딩. 반환: (파일 바이트, `IMAGE`|`PDF`)."""
    if event.get("action") != "DETECT":
        raise WorkerError(ERR_WORKER)
    file_type = event.get("file_type")
    encoded = event.get("file_base64")
    if file_type not in ("IMAGE", "PDF") or not isinstance(encoded, str) or not encoded:
        raise WorkerError(ERR_WORKER)
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise WorkerError(ERR_CORRUPTED) from exc
    if file_type == "PDF" and not data.startswith(_PDF):
        raise WorkerError(ERR_CORRUPTED)
    if file_type == "IMAGE" and not (data.startswith((_PNG, _JPEG))):
        raise WorkerError(ERR_CORRUPTED)
    return data, file_type


def _detect_image_file(data: bytes) -> dict:
    from image_detector import detect_image

    array = np.frombuffer(data, dtype=np.uint8)
    image = cv2.imdecode(array, cv2.IMREAD_COLOR)
    if image is None:
        raise WorkerError(ERR_CORRUPTED)
    try:
        result = detect_image(image)
    finally:
        del image, array
    width, height = result["width"], result["height"]
    return {
        "pipeline_mode": MODE_IMAGE,
        "page_count": 1,
        "pages": [{"page": 1, "mode": MODE_IMAGE, "width": float(width), "height": float(height),
                   **({"preset": result["preset"]} if result.get("preset") else {})}],
        "detections": [{"page": 1, **d} for d in result["detections"]],
        "text_boxes": [{"page": 1, "polygon": b} for b in result["text_boxes"]],
        "clamp": {"chars": 0},
    }


def _detect_pdf_file(data: bytes) -> dict:
    from pdf_detector import PdfError, detect_pdf

    try:
        return detect_pdf(data)
    except PdfError as exc:
        raise WorkerError(exc.code) from exc


def _order_key(d: dict) -> tuple:
    xs = [p[0] for p in d["polygon"]]
    ys = [p[1] for p in d["polygon"]]
    return (d["page"], round(min(ys), 1), min(xs), d["type"])


def build_response(job_id: str | None, raw: dict) -> dict:
    """탐지 결과를 docs/06 응답 형식으로 만든다. 탐지·텍스트 박스에 `id`를 붙인다."""
    detections = []
    for i, d in enumerate(sorted(raw["detections"], key=_order_key), start=1):
        item = {
            "id": f"d{i}",
            "page": d["page"],
            "type": d["type"],
            "source": d["source"],
            "score": round(float(d["score"]), 4),
            "polygon": d["polygon"],
        }
        if "parts" in d:
            item["parts"] = d["parts"]
        if "kind" in d:
            item["kind"] = d["kind"]
        detections.append(item)
    text_boxes = [
        {"id": f"t{i}", "page": b["page"], "polygon": b["polygon"]}
        for i, b in enumerate(raw["text_boxes"], start=1)
    ]
    by_type = dict(Counter(d["type"] for d in detections))
    return {
        "ok": True,
        "job_id": job_id,
        "pipeline_mode": raw["pipeline_mode"],
        "page_count": raw["page_count"],
        "pages": raw["pages"],
        "summary": {"detected_count": len(detections), "by_type": by_type},
        "detections": detections,
        "text_boxes": text_boxes,
    }


def lambda_handler(event, context):
    job_id = _safe_job_id(event)
    data = None
    raw = None
    try:
        data, file_type = _decode_file(event)
        raw = _detect_image_file(data) if file_type == "IMAGE" else _detect_pdf_file(data)
        clamp = raw.get("clamp", {})
        if clamp.get("chars"):  # 숫자만 기록한다
            logger.info(
                "page_bounds_clamped chars=%d max_overflow_pt=%s",
                clamp["chars"],
                clamp.get("max_overflow_pt"),
            )
        return build_response(job_id, raw)
    except WorkerError as exc:
        logger.error("detect_failed error_class=%s error_code=%s", type(exc).__name__, exc.code)
        return _error(job_id, exc.code)
    except Exception as exc:  # noqa: BLE001  예상 밖 오류는 클래스명과 코드만 남긴다
        logger.error("detect_failed error_class=%s error_code=%s", type(exc).__name__, ERR_WORKER)
        return _error(job_id, ERR_WORKER)
    finally:
        if isinstance(event, dict):  # 이벤트가 들고 있는 Base64 참조를 놓는다
            event.pop("file_base64", None)
        del data, raw


def preload() -> None:
    """콜드 스타트의 Init 구간에서 ONNX 모델을 미리 읽는다(첫 요청 지연 감소). 사용자 데이터는 다루지 않는다."""
    from face_detector import get_detector
    from ner_detector import get_model
    from ocr_chars import get_engine

    get_model()
    get_engine()
    get_detector()


if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):  # Lambda 실행 환경에서만(로컬 테스트·임포트 시에는 건너뜀)
    try:
        preload()
    except Exception as _exc:  # noqa: BLE001  실패해도 요청 처리에서 오류 코드로 응답한다
        logger.error("preload_failed error_class=%s", type(_exc).__name__)
