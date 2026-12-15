from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import os
import re
import uuid
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

import db
from db import check_db_connection, close_pool, init_pool
from file_validator import FileValidationError, read_and_validate_upload
from job_history import HistoryApiError, router as history_router
from lambda_client import LambdaWorkerError, invoke_detect_worker
from logging_config import (
    log_audit_event,
    reset_audit_context,
    set_audit_endpoint,
    set_audit_error_code,
    set_audit_job_id,
    setup_sanitized_logging,
)
from result_storage import ResultStorageError, router as result_storage_router

setup_sanitized_logging()

AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
S3_BUCKET = os.getenv("S3_BUCKET", "")
LAMBDA_FUNCTION_NAME = os.getenv("LAMBDA_FUNCTION_NAME", "")


class AppError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_pool()
    yield
    close_pool()


app = FastAPI(title="Masking API", lifespan=lifespan)


def cors_origins() -> list[str]:
    configured = os.getenv("CORS_ALLOW_ORIGINS", "").strip()
    origins = [value.strip() for value in configured.split(",")] if configured else [
        "https://main.dnll8yggcu2wb.amplifyapp.com"
    ]
    if any(not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?", origin) for origin in origins):
        raise ValueError("CORS_ALLOW_ORIGINS requires exact HTTPS origins")
    return origins


# 무민감 감사 로깅 미들웨어: 시각, job_id, 엔드포인트, 상태 코드, 오류 코드만 기록 (#35)
@app.middleware("http")
async def sanitized_audit_middleware(request: Request, call_next):
    reset_audit_context()
    try:
        response = await call_next(request)
    except Exception as exc:
        return await unhandled_exception_handler(request, exc)
    route = request.scope.get("route")
    # Only framework route templates are safe to record. Paths may contain private input.
    method = request.method if request.method in {"GET", "POST", "DELETE", "OPTIONS", "HEAD"} else "OTHER"
    set_audit_endpoint(f"{method} {getattr(route, 'path', '-')}")
    log_audit_event(status_code=response.status_code)
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "X-Client-Id"],
)


# 오류 응답 공통 형식: {"error": {"code": ..., "message": ...}}
@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    set_audit_error_code(exc.code)
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message}},
    )


@app.exception_handler(HistoryApiError)
async def history_error_handler(request: Request, exc: HistoryApiError):
    set_audit_error_code(exc.code)
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message}},
    )


@app.exception_handler(ResultStorageError)
async def result_storage_error_handler(request: Request, exc: ResultStorageError):
    set_audit_error_code(exc.code)
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message}},
    )


# 예기치 않은 예외 발생 시 스택 트레이스 대신 예외 클래스명만 기록 (#35)
@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    set_audit_error_code("INTERNAL_ERROR")
    log_audit_event(
        status_code=500,
        error_code="INTERNAL_ERROR",
        exc_type=type(exc).__name__,
    )
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "INTERNAL_ERROR",
                "message": "서버 내부 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
            }
        },
    )


def require_client_id(request: Request) -> str:
    """
    모든 /api/v1/* 요청의 X-Client-Id 헤더가 유효한 UUID인지 검증합니다 (05-api.md 1절).
    """
    raw_client_id = (request.headers.get("X-Client-Id") or "").strip()
    if not raw_client_id:
        raise AppError(
            400,
            "INVALID_CLIENT_ID",
            "X-Client-Id 헤더가 누락되었습니다.",
        )
    try:
        return str(uuid.UUID(raw_client_id)).lower()
    except ValueError:
        raise AppError(
            400,
            "INVALID_CLIENT_ID",
            "X-Client-Id 헤더가 올바른 UUID 형식이 아닙니다.",
        )


def _format_utc_iso(dt: datetime) -> str:
    """datetime 객체를 ISO 8601 UTC 문자열(YYYY-MM-DDTHH:MM:SSZ)로 변환합니다."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _try_db_create_job(client_id: str, file_type: str, job_id: str) -> None:
    """RDS 커넥션 풀이 활성화된 경우 PROCESSING 상태 행을 생성합니다."""
    if getattr(db, "pool", None) is None or not hasattr(db, "create_job"):
        return
    gen = db.get_db()
    conn = next(gen)
    try:
        db.create_job(conn, client_id=client_id, file_type=file_type, job_id=job_id)
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def _try_db_complete_job(
    job_id: str,
    client_id: str,
    pipeline_mode: str,
    page_count: int,
    detected_count: int,
    detected_by_type: dict[str, int],
) -> None:
    """RDS 커넥션 풀이 활성화된 경우 COMPLETED 상태와 유형별 건수를 갱신합니다."""
    if getattr(db, "pool", None) is None or not hasattr(db, "complete_job"):
        return
    gen = db.get_db()
    conn = next(gen)
    try:
        db.complete_job(
            conn,
            job_id=job_id,
            client_id=client_id,
            pipeline_mode=pipeline_mode,
            page_count=page_count,
            detected_count=detected_count,
            detected_by_type=detected_by_type,
        )
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def _try_db_fail_job(job_id: str, client_id: str, error_code: str) -> None:
    """RDS 커넥션 풀이 활성화된 경우 FAILED 상태와 error_code를 기록합니다."""
    if getattr(db, "pool", None) is None or not hasattr(db, "fail_job"):
        return
    gen = db.get_db()
    conn = next(gen)
    try:
        db.fail_job(conn, job_id=job_id, client_id=client_id, error_code=error_code)
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


app.include_router(history_router)
app.include_router(result_storage_router)


@app.get("/health")
def health_check():
    db_ok = check_db_connection()
    if not db_ok:
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "db_connected": False},
        )
    return {"status": "ok", "db_connected": True}


@app.get("/api/v1/mask-types")
def get_mask_types(client_id: str = Depends(require_client_id)):
    """
    마스킹 유형 목록과 주민등록번호(RRN) 세부 옵션을 반환합니다 (05-api.md 3.2절, #32).
    """
    _ = client_id
    return {
        "mask_types": [
            {"code": "RRN", "label": "주민등록번호", "default_selected": True},
            {"code": "PHONE", "label": "전화번호", "default_selected": True},
            {"code": "EMAIL", "label": "이메일", "default_selected": True},
            {"code": "CARD", "label": "카드번호", "default_selected": True},
            {"code": "LICENSE", "label": "운전면허번호·암호일련번호", "default_selected": True},
            {"code": "ACCOUNT", "label": "계좌번호", "default_selected": True},
            {"code": "NAME", "label": "이름", "default_selected": True},
            {"code": "ADDRESS", "label": "주소", "default_selected": True},
            {"code": "BIRTH_DATE", "label": "생년월일", "default_selected": True},
            {"code": "ORGANIZATION", "label": "회사·학교·기관명", "default_selected": False},
            {"code": "OCCUPATION", "label": "직업·직급·소속", "default_selected": False},
            {"code": "MEMBER_ID", "label": "학번·사번·회원번호", "default_selected": True},
            {"code": "TRACKING", "label": "운송장·배송 분류번호", "default_selected": True},
            {"code": "MONEY", "label": "급여·금액·잔액", "default_selected": False},
            {"code": "AGE", "label": "나이", "default_selected": False},
            {"code": "BODY_INFO", "label": "키·몸무게", "default_selected": False},
            {"code": "SCHEDULE", "label": "날짜·시간·일정", "default_selected": False},
            {"code": "FACE", "label": "얼굴 사진", "default_selected": True},
            {"code": "CODE", "label": "QR / 바코드", "default_selected": True},
        ],
        "options": {
            "rrn_mode": ["FULL", "BACK_ONLY"],
        },
    }


@app.post("/api/v1/jobs", status_code=201)
async def create_detection_job(
    request: Request,
    client_id: str = Depends(require_client_id),
):
    """
    분석용 파일을 메모리에서 검증하고 AWS Lambda 탐지 결과를 반환합니다 (05-api.md 3.3절, #30, #32, #36).
    처리 순서:
    1) X-Client-Id 검증 (Depends)
    2) 메모리 내 매직 바이트(%PDF-, \\x89PNG, \\xFF\\xD8\\xFF) 및 4MB 크기 검증
    3) RDS PROCESSING 행 생성
    4) Lambda DETECT 동기 호출(us-east-1, RequestResponse) 및 호출 직후 파일 바이트 참조 해제
    5) RDS COMPLETED(실패 시 FAILED + error_code) 갱신 후 201 응답
    """
    try:
        validated = await read_and_validate_upload(request)
    except FileValidationError as exc:
        raise AppError(exc.status_code, exc.code, exc.message)

    job_id = str(uuid.uuid4())
    set_audit_job_id(job_id)

    now_utc = datetime.now(timezone.utc)
    expires_at_str = _format_utc_iso(now_utc + timedelta(hours=24))

    _try_db_create_job(client_id=client_id, file_type=validated.file_type, job_id=job_id)

    file_bytes = validated.file_bytes
    validated.file_bytes = b""

    try:
        worker_result = await run_in_threadpool(
            invoke_detect_worker,
            file_bytes=file_bytes,
            file_type=validated.file_type,
            width=validated.width,
            height=validated.height,
            page_count=validated.page_count,
            job_id=job_id,
        )
    except LambdaWorkerError as exc:
        _try_db_fail_job(job_id=job_id, client_id=client_id, error_code=exc.code)
        raise AppError(exc.status_code, exc.code, exc.message)
    except AppError as exc:
        _try_db_fail_job(job_id=job_id, client_id=client_id, error_code=exc.code)
        raise
    except Exception:
        _try_db_fail_job(job_id=job_id, client_id=client_id, error_code="WORKER_ERROR")
        raise AppError(
            502,
            "WORKER_ERROR",
            "개인정보 탐지 처리 중 서버 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
        )
    finally:
        # Lambda 호출 직후 파일 바이트 참조 즉시 해제 (02-privacy-compliance.md 3.2/3.3절)
        file_bytes = None

    _try_db_complete_job(
        job_id=job_id,
        client_id=client_id,
        pipeline_mode=worker_result["pipeline_mode"],
        page_count=worker_result["page_count"],
        detected_count=worker_result["summary"]["detected_count"],
        detected_by_type=worker_result["summary"]["by_type"],
    )

    return {
        "job_id": job_id,
        "status": "COMPLETED",
        "file_type": validated.file_type,
        "pipeline_mode": worker_result["pipeline_mode"],
        "page_count": worker_result["page_count"],
        "pages": worker_result["pages"],
        "summary": worker_result["summary"],
        "detections": worker_result["detections"],
        "text_boxes": worker_result["text_boxes"],
        "expires_at": expires_at_str,
    }
