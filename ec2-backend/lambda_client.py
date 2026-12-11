"""
lambda_client.py
- 이슈 #36(실제 Lambda 호출 연동) 및 docs/06-lambda-contract.md 준수 모듈
- 리전 us-east-1, InvocationType=RequestResponse, read_timeout=75초, 재시도 비활성화로 호출합니다.
- 페이로드(file_base64)는 RAM에서만 생성·전송하고 finally에서 즉시 참조를 해제하며 로그에 남기지 않습니다.
"""

import base64
from collections import Counter
import json
import os
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, ConnectTimeoutError, ReadTimeoutError

# Lambda 타임아웃(60초)보다 길게 설정하고 중복 실행 방지를 위해 자동 재시도 비활성화 (06-lambda-contract.md 1절)
LAMBDA_CONNECT_TIMEOUT_SECONDS = 10
LAMBDA_READ_TIMEOUT_SECONDS = 75
DEFAULT_LAMBDA_REGION = "us-east-1"

# Lambda 내부 계약 오류 코드별 HTTP 상태 코드 매핑 (06-lambda-contract.md 3절)
LAMBDA_DOMAIN_ERROR_STATUS: dict[str, int] = {
    "CORRUPTED_FILE": 422,
    "ENCRYPTED_PDF": 422,
    "TOO_MANY_PAGES": 422,
    "WORKER_ERROR": 502,
}

LAMBDA_ERROR_MESSAGES: dict[str, str] = {
    "CORRUPTED_FILE": "파일이 손상되어 분석할 수 없습니다. 정상 파일인지 확인해 주세요.",
    "ENCRYPTED_PDF": "암호가 설정된 PDF는 처리할 수 없습니다. 암호를 해제한 뒤 다시 올려주세요.",
    "TOO_MANY_PAGES": "PDF는 최대 10페이지까지만 처리할 수 있습니다.",
    "WORKER_ERROR": "개인정보 탐지 처리 중 서버 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
    "WORKER_TIMEOUT": "문서 분석 시간이 초과되었습니다. 페이지 수를 줄이거나 다시 시도해 주세요.",
}


class LambdaWorkerError(Exception):
    """Lambda 호출 또는 워커 내부 오류 시 표준 HTTP 상태와 error_code를 전달하는 예외"""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


def create_lambda_client(region_name: str | None = None):
    """
    us-east-1 리전, read_timeout=75초, 재시도 0회 설정이 적용된 boto3 Lambda 클라이언트를 생성합니다.
    EC2 인스턴스 프로파일(IAM Role) 자격 증명을 자동으로 사용합니다.
    """
    target_region = (region_name or os.getenv("AWS_REGION") or DEFAULT_LAMBDA_REGION).strip()
    if not target_region:
        target_region = DEFAULT_LAMBDA_REGION

    boto_config = Config(
        region_name=target_region,
        connect_timeout=LAMBDA_CONNECT_TIMEOUT_SECONDS,
        read_timeout=LAMBDA_READ_TIMEOUT_SECONDS,
        retries={"max_attempts": 0},
    )
    return boto3.client("lambda", region_name=target_region, config=boto_config)


def _parse_lambda_response_payload(raw_bytes: bytes) -> dict[str, Any]:
    """Lambda 응답 스트림 바이트를 JSON 딕셔너리로 파싱합니다."""
    if not raw_bytes:
        raise LambdaWorkerError(502, "WORKER_ERROR", LAMBDA_ERROR_MESSAGES["WORKER_ERROR"])

    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise LambdaWorkerError(502, "WORKER_ERROR", LAMBDA_ERROR_MESSAGES["WORKER_ERROR"])

    if not isinstance(parsed, dict):
        raise LambdaWorkerError(502, "WORKER_ERROR", LAMBDA_ERROR_MESSAGES["WORKER_ERROR"])

    # API Gateway 프록시 형태({"statusCode": ..., "body": "{...}"})로 래핑된 경우도 안전하게 언래핑
    if "ok" not in parsed and isinstance(parsed.get("body"), str):
        try:
            inner = json.loads(parsed["body"])
            if isinstance(inner, dict):
                parsed = inner
        except json.JSONDecodeError:
            raise LambdaWorkerError(502, "WORKER_ERROR", LAMBDA_ERROR_MESSAGES["WORKER_ERROR"])

    return parsed


def _invoke_real_lambda(
    function_name: str,
    job_id: str,
    file_bytes: bytes,
    file_type: str,
) -> dict[str, Any]:
    """
    AWS Lambda DETECT 함수를 동기(RequestResponse)로 호출하고 결과를 검증합니다.
    """
    client = create_lambda_client()
    file_b64: str | None = None
    payload_bytes: bytes | None = None
    raw_response_bytes: bytes | None = None

    try:
        file_b64 = base64.b64encode(file_bytes).decode("ascii")
        request_payload = {
            "action": "DETECT",
            "job_id": job_id,
            "file_type": file_type,
            "file_base64": file_b64,
        }
        payload_bytes = json.dumps(request_payload, separators=(",", ":")).encode("utf-8")
        # 직렬화 완료 후 원본 base64 문자열 참조 조기 해제
        request_payload.clear()
        file_b64 = None

        response = client.invoke(
            FunctionName=function_name,
            InvocationType="RequestResponse",
            Payload=payload_bytes,
        )
    except (ReadTimeoutError, ConnectTimeoutError):
        raise LambdaWorkerError(
            504,
            "WORKER_TIMEOUT",
            LAMBDA_ERROR_MESSAGES["WORKER_TIMEOUT"],
        )
    except (ClientError, BotoCoreError) as exc:
        # botocore 예외 메시지에 타임아웃이 포함된 경우 504로 분기
        err_text = str(exc).lower()
        if "timed out" in err_text or "timeout" in err_text:
            raise LambdaWorkerError(
                504,
                "WORKER_TIMEOUT",
                LAMBDA_ERROR_MESSAGES["WORKER_TIMEOUT"],
            )
        raise LambdaWorkerError(
            502,
            "WORKER_ERROR",
            LAMBDA_ERROR_MESSAGES["WORKER_ERROR"],
        )
    finally:
        # 페이로드 바이트와 base64 참조를 즉시 해제해 메모리에 잔류하지 않도록 처리
        file_b64 = None
        payload_bytes = None

    # Lambda 런타임 자체 오류(Unhandled 예외, OOM, 60초 타임아웃 종료 등)
    if response.get("FunctionError"):
        payload_stream = response.get("Payload")
        if payload_stream is not None and hasattr(payload_stream, "close"):
            payload_stream.close()
        raise LambdaWorkerError(
            502,
            "WORKER_ERROR",
            LAMBDA_ERROR_MESSAGES["WORKER_ERROR"],
        )

    payload_stream = response.get("Payload")
    if payload_stream is None:
        raise LambdaWorkerError(502, "WORKER_ERROR", LAMBDA_ERROR_MESSAGES["WORKER_ERROR"])

    try:
        raw_response_bytes = payload_stream.read()
    finally:
        if hasattr(payload_stream, "close"):
            payload_stream.close()

    body = _parse_lambda_response_payload(raw_response_bytes)
    raw_response_bytes = None

    if body.get("ok") is not True:
        raw_code = str(body.get("error_code") or "WORKER_ERROR").strip().upper()
        status_code = LAMBDA_DOMAIN_ERROR_STATUS.get(raw_code, 502)
        normalized_code = raw_code if raw_code in LAMBDA_DOMAIN_ERROR_STATUS else "WORKER_ERROR"
        message = LAMBDA_ERROR_MESSAGES.get(normalized_code, LAMBDA_ERROR_MESSAGES["WORKER_ERROR"])
        raise LambdaWorkerError(status_code, normalized_code, message)

    summary = body.get("summary") or {}
    detections = body.get("detections") or []
    by_type = summary.get("by_type")
    if not isinstance(by_type, dict):
        by_type = dict(Counter(item.get("type", "UNKNOWN") for item in detections if isinstance(item, dict)))

    detected_count = summary.get("detected_count")
    if not isinstance(detected_count, int):
        detected_count = len(detections)

    pages = body.get("pages") or []
    page_count = body.get("page_count")
    if not isinstance(page_count, int) or page_count <= 0:
        page_count = len(pages) if pages else 1

    return {
        "pipeline_mode": str(body.get("pipeline_mode") or ("HYBRID_PDF" if file_type == "PDF" else "IMAGE")),
        "page_count": page_count,
        "pages": pages,
        "summary": {
            "detected_count": detected_count,
            "by_type": by_type,
        },
        "detections": detections,
        "text_boxes": body.get("text_boxes") or [],
    }


def _scale_polygon(
    norm_polygon: list[list[float]],
    width: float,
    height: float,
) -> list[list[float]]:
    """0~1 비율 좌표를 현재 페이지(픽셀 또는 PDF 포인트) 좌표로 변환합니다."""
    return [
        [round(x * width, 1), round(y * height, 1)]
        for x, y in norm_polygon
    ]


def _invoke_mock_worker(
    file_bytes: bytes,
    file_type: str,
    width: int,
    height: int,
    page_count: int = 1,
) -> dict[str, Any]:
    """
    LAMBDA_FUNCTION_NAME이 미설정된 로컬 단독 개발 환경용 Mock 응답 생성기.
    """
    _ = len(file_bytes)

    if file_type == "PDF":
        effective_pages = max(1, min(page_count, 10))
        page_w, page_h = 595.0, 842.0
        pipeline_mode = "HYBRID_PDF" if effective_pages >= 2 else "ELECTRONIC_PDF"
        pages = [
            {
                "page": p,
                "mode": "ELECTRONIC" if p % 2 == 1 else "SCANNED",
                "width": page_w,
                "height": page_h,
            }
            for p in range(1, effective_pages + 1)
        ]

        detections: list[dict[str, Any]] = [
            {
                "id": "d1",
                "page": 1,
                "type": "RRN",
                "source": "REGEX",
                "score": 1.0,
                "polygon": [[102.4, 210.0], [240.5, 210.0], [240.5, 226.2], [102.4, 226.2]],
                "parts": {
                    "back": [[170.1, 210.0], [240.5, 210.0], [240.5, 226.2], [170.1, 226.2]],
                },
            },
            {
                "id": "d2",
                "page": 1,
                "type": "PHONE",
                "source": "REGEX",
                "score": 0.99,
                "polygon": [[102.4, 248.0], [218.0, 248.0], [218.0, 264.0], [102.4, 264.0]],
            },
            {
                "id": "d3",
                "page": 1,
                "type": "NAME",
                "source": "ANCHOR",
                "score": 0.97,
                "polygon": [[102.4, 174.0], [164.0, 174.0], [164.0, 190.0], [102.4, 190.0]],
            },
            {
                "id": "d4",
                "page": 1,
                "type": "ADDRESS",
                "source": "NER",
                "score": 0.94,
                "polygon": [[102.4, 286.0], [340.0, 286.0], [340.0, 302.0], [102.4, 302.0]],
            },
        ]

        target_page = 2 if effective_pages >= 2 else 1
        detections.extend(
            [
                {
                    "id": "d5",
                    "page": target_page,
                    "type": "EMAIL",
                    "source": "REGEX",
                    "score": 1.0,
                    "polygon": [[300.0, 500.0], [440.0, 500.0], [440.0, 515.0], [300.0, 515.0]],
                },
                {
                    "id": "d6",
                    "page": target_page,
                    "type": "FACE",
                    "source": "FACE",
                    "score": 0.98,
                    "polygon": [[72.0, 120.0], [162.0, 120.0], [162.0, 230.0], [72.0, 230.0]],
                },
                {
                    "id": "d7",
                    "page": target_page,
                    "type": "CODE",
                    "source": "CODE",
                    "score": 0.99,
                    "polygon": [[430.0, 680.0], [510.0, 680.0], [510.0, 760.0], [430.0, 760.0]],
                },
            ]
        )

        text_boxes = [
            {"id": "t1", "page": 1, "polygon": [[80.0, 100.0], [160.0, 100.0], [160.0, 114.0], [80.0, 114.0]]},
            {"id": "t2", "page": 1, "polygon": [[172.0, 100.0], [260.0, 100.0], [260.0, 114.0], [172.0, 114.0]]},
            {"id": "t3", "page": target_page, "polygon": [[80.0, 340.0], [190.0, 340.0], [190.0, 354.0], [80.0, 354.0]]},
        ]
    else:
        img_w = float(max(width, 1))
        img_h = float(max(height, 1))
        pipeline_mode = "IMAGE"
        pages = [
            {
                "page": 1,
                "mode": "IMAGE",
                "width": img_w,
                "height": img_h,
            }
        ]

        detections = [
            {
                "id": "d1",
                "page": 1,
                "type": "RRN",
                "source": "REGEX",
                "score": 1.0,
                "polygon": _scale_polygon([[0.28, 0.34], [0.58, 0.34], [0.58, 0.38], [0.28, 0.38]], img_w, img_h),
                "parts": {
                    "back": _scale_polygon([[0.43, 0.34], [0.58, 0.34], [0.58, 0.38], [0.43, 0.38]], img_w, img_h),
                },
            },
            {
                "id": "d2",
                "page": 1,
                "type": "PHONE",
                "source": "REGEX",
                "score": 0.99,
                "polygon": _scale_polygon([[0.28, 0.42], [0.54, 0.42], [0.54, 0.46], [0.28, 0.46]], img_w, img_h),
            },
            {
                "id": "d3",
                "page": 1,
                "type": "NAME",
                "source": "ANCHOR",
                "score": 0.96,
                "polygon": _scale_polygon([[0.28, 0.27], [0.42, 0.27], [0.42, 0.31], [0.28, 0.31]], img_w, img_h),
            },
            {
                "id": "d4",
                "page": 1,
                "type": "ADDRESS",
                "source": "NER",
                "score": 0.93,
                "polygon": _scale_polygon([[0.28, 0.50], [0.74, 0.50], [0.74, 0.54], [0.28, 0.54]], img_w, img_h),
            },
            {
                "id": "d5",
                "page": 1,
                "type": "FACE",
                "source": "FACE",
                "score": 0.98,
                "polygon": _scale_polygon([[0.08, 0.24], [0.24, 0.24], [0.24, 0.48], [0.08, 0.48]], img_w, img_h),
            },
        ]

        text_boxes = [
            {
                "id": "t1",
                "page": 1,
                "polygon": _scale_polygon([[0.28, 0.18], [0.48, 0.18], [0.48, 0.22], [0.28, 0.22]], img_w, img_h),
            },
            {
                "id": "t2",
                "page": 1,
                "polygon": _scale_polygon([[0.28, 0.58], [0.55, 0.58], [0.55, 0.62], [0.28, 0.62]], img_w, img_h),
            },
        ]

    by_type = dict(Counter(item["type"] for item in detections))
    return {
        "pipeline_mode": pipeline_mode,
        "page_count": len(pages),
        "pages": pages,
        "summary": {
            "detected_count": len(detections),
            "by_type": by_type,
        },
        "detections": detections,
        "text_boxes": text_boxes,
    }


def invoke_detect_worker(
    file_bytes: bytes,
    file_type: str,
    width: int,
    height: int,
    page_count: int = 1,
    job_id: str = "",
) -> dict[str, Any]:
    """
    LAMBDA_FUNCTION_NAME이 설정된 경우 실제 AWS Lambda(boto3)를 호출하고,
    미설정 로컬 단독 환경에서만 Mock 워커로 동작합니다.
    """
    function_name = os.getenv("LAMBDA_FUNCTION_NAME", "").strip()
    if function_name:
        return _invoke_real_lambda(
            function_name=function_name,
            job_id=job_id,
            file_bytes=file_bytes,
            file_type=file_type,
        )

    return _invoke_mock_worker(
        file_bytes=file_bytes,
        file_type=file_type,
        width=width,
        height=height,
        page_count=page_count,
    )