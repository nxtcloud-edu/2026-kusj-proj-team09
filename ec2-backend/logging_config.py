"""
logging_config.py
- 이슈 #35(무민감 로깅 설정) 및 02-privacy-compliance.md 3.4절 준수 모듈
- 로그에는 시각(UTC), job_id, 엔드포인트, HTTP 상태 코드, 오류 코드, 예외 클래스명만 기록합니다.
- 원본 파일명, 파일 내용, OCR 텍스트, 탐지 좌표, X-Client-Id, 스택 트레이스는 기록하지 않습니다.
"""

from contextvars import ContextVar
from datetime import datetime, timezone
import logging
from typing import Optional

# Starlette BaseHTTPMiddleware의 하위 태스크와 미들웨어가 동일한 요청 상태를 공유하도록
# 불변 문자열 대신 요청별 가변 딕셔너리(dict) 참조를 ContextVar에 보관합니다.
_audit_ctx_var: ContextVar[Optional[dict[str, Optional[str]]]] = ContextVar(
    "audit_ctx", default=None
)

AUDIT_LOGGER_NAME = "masking.audit"


def _get_or_init_context() -> dict[str, Optional[str]]:
    """현재 비동기 컨텍스트의 감사 메타데이터 딕셔너리를 반환합니다."""
    ctx = _audit_ctx_var.get()
    if ctx is None:
        ctx = {
            "job_id": "-",
            "endpoint": "-",
            "status_code": "-",
            "error_code": "-",
            "exc_type": None,
        }
        _audit_ctx_var.set(ctx)
    return ctx


def reset_audit_context(endpoint: str = "-") -> None:
    """새 HTTP 요청 시작 시 요청 전용 감사 메타데이터 딕셔너리를 새로 생성합니다."""
    _audit_ctx_var.set(
        {
            "job_id": "-",
            "endpoint": endpoint,
            "status_code": "-",
            "error_code": "-",
            "exc_type": None,
        }
    )


def set_audit_endpoint(endpoint: str) -> None:
    _get_or_init_context()["endpoint"] = endpoint


def set_audit_job_id(job_id: Optional[str]) -> None:
    """작업 생성 직후 현재 요청의 job_id를 감사 로그 컨텍스트에 기록합니다."""
    ctx = _get_or_init_context()
    ctx["job_id"] = job_id if job_id else "-"


def set_audit_error_code(error_code: Optional[str]) -> None:
    """오류 발생 시 표준 오류 코드(예: UNSUPPORTED_FILE_TYPE)를 기록합니다."""
    ctx = _get_or_init_context()
    ctx["error_code"] = error_code if error_code else "-"


def set_audit_status_code(status_code: int) -> None:
    """최종 응답 HTTP 상태 코드를 기록합니다."""
    ctx = _get_or_init_context()
    ctx["status_code"] = str(status_code)


class SanitizedAuditFormatter(logging.Formatter):
    """
    허용된 메타데이터 필드만 출력하는 감사 로그 포맷터.
    record.exc_info(스택 트레이스)가 전달되더라도 본문이나 트레이스를 출력하지 않습니다.
    """

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        ctx = _get_or_init_context()

        job_id = getattr(record, "job_id", None) or ctx.get("job_id") or "-"
        endpoint = getattr(record, "endpoint", None) or ctx.get("endpoint") or "-"
        status_code = getattr(record, "status_code", None) or ctx.get("status_code") or "-"
        error_code = getattr(record, "error_code", None) or ctx.get("error_code") or "-"
        exc_type = getattr(record, "exc_type", None) or ctx.get("exc_type")

        base = (
            f"{ts} | job_id={job_id} | endpoint={endpoint} "
            f"| status={status_code} | error_code={error_code}"
        )
        if exc_type:
            return f"{base} | exc_type={exc_type}"
        return base


def setup_sanitized_logging() -> logging.Logger:
    """
    무민감 감사 로거를 초기화하고 uvicorn.access 기본 로그를 비활성화합니다.
    """
    logger = logging.getLogger(AUDIT_LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(SanitizedAuditFormatter())
        logger.addHandler(handler)

    # uvicorn 기본 access log가 경로/헤더 등을 별도 포맷으로 남기지 않도록 비활성화
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers.clear()
    access_logger.disabled = True
    access_logger.propagate = False

    # Parser diagnostics can embed bytes from a malformed request.
    logging.getLogger("python_multipart.multipart").disabled = True

    return logger


def log_audit_event(
    status_code: int,
    error_code: Optional[str] = None,
    exc_type: Optional[str] = None,
) -> None:
    """현재 요청의 허용된 감사 메타데이터만 한 줄로 출력합니다."""
    ctx = _get_or_init_context()
    ctx["status_code"] = str(status_code)
    if error_code is not None:
        ctx["error_code"] = error_code
    if exc_type is not None:
        ctx["exc_type"] = exc_type

    logger = logging.getLogger(AUDIT_LOGGER_NAME)
    logger.info(
        "audit",
        extra={
            "job_id": ctx.get("job_id"),
            "endpoint": ctx.get("endpoint"),
            "status_code": ctx.get("status_code"),
            "error_code": ctx.get("error_code"),
            "exc_type": ctx.get("exc_type"),
        },
    )
