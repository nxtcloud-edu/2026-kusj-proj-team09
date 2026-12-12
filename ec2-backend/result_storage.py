"""
result_storage.py
- 이슈 #52(결과 보관 API: Presigned POST 발급, 업로드 확인) 구현 모듈
- docs/05-api.md 3.5~3.6절 및 docs/07-database.md 3~4절 계약을 준수합니다.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import os
from typing import Any, Optional
import uuid

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, Request

import db

router = APIRouter(prefix="/api/v1", tags=["result-storage"])

# 허용 결과물 MIME 타입과 S3 저장 확장자 매핑 (05-api.md 3.5절)
ALLOWED_CONTENT_TYPE_TO_EXT: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "application/pdf": "pdf",
}

MIN_RESULT_BYTES = 1
MAX_RESULT_BYTES = 20 * 1024 * 1024  # 20MB (05-api.md 3.5절)
PRESIGNED_POST_EXPIRES_SECONDS = 300  # 5분

SQL_GET_JOB_FOR_STORAGE = """
SELECT
    job_id,
    client_id,
    status,
    file_type,
    s3_object_key,
    result_saved_at,
    expires_at,
    deleted_at
FROM masking_jobs
WHERE job_id = %s
LIMIT 1
""".strip()

# docs/07-database.md 4절: 이미 보관된 작업에 중복 기록되지 않도록 result_saved_at IS NULL 조건 포함
SQL_MARK_RESULT_SAVED = """
UPDATE masking_jobs
SET
    s3_object_key = %s,
    result_saved_at = CURRENT_TIMESTAMP(6),
    updated_at = CURRENT_TIMESTAMP(6)
WHERE job_id = %s
  AND client_id = %s
  AND status = 'COMPLETED'
  AND deleted_at IS NULL
  AND expires_at > CURRENT_TIMESTAMP(6)
  AND result_saved_at IS NULL
""".strip()


class ResultStorageError(Exception):
    """결과 보관 API 표준 오류 응답 전달용 예외"""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


def require_valid_client_id(request: Request) -> str:
    """X-Client-Id 헤더가 유효한 UUID 형식인지 검증합니다 (05-api.md 1절)."""
    raw_client_id = (request.headers.get("X-Client-Id") or "").strip()
    if not raw_client_id:
        raise ResultStorageError(
            400,
            "INVALID_CLIENT_ID",
            "X-Client-Id 헤더가 누락되었습니다.",
        )
    try:
        return str(uuid.UUID(raw_client_id)).lower()
    except ValueError:
        raise ResultStorageError(
            400,
            "INVALID_CLIENT_ID",
            "X-Client-Id 헤더가 올바른 UUID 형식이 아닙니다.",
        )


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_datetime_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        return _normalize_utc(value)
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        return _normalize_utc(datetime.fromisoformat(cleaned))
    raise ValueError("지원하지 않는 시각 형식입니다.")


def _format_utc_iso(dt: datetime) -> str:
    return _normalize_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_result_already_saved(row: dict[str, Any]) -> bool:
    if row.get("result_saved_at") is not None:
        return True
    return bool(row.get("result_saved"))


def _get_s3_client():
    """us-east-1 리전과 SigV4 서명을 명시한 boto3 S3 클라이언트를 생성합니다."""
    region = (os.getenv("AWS_REGION") or "us-east-1").strip() or "us-east-1"
    return boto3.client(
        "s3",
        region_name=region,
        config=Config(signature_version="s3v4"),
    )


@contextmanager
def _storage_connection():
    try:
        with contextmanager(db.get_db)() as conn:
            yield conn
    except Exception as exc:
        raise ResultStorageError(500, "INTERNAL_ERROR", "결과 보관 DB 처리 중 오류가 발생했습니다.") from exc


def _db_get_job(job_id: str) -> Optional[dict[str, Any]]:
    """RDS에서 보관 대상 작업 단건을 조회합니다."""
    with _storage_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(SQL_GET_JOB_FOR_STORAGE, (job_id,))
            row = cur.fetchone()
            if row is None:
                return None
            if isinstance(row, dict):
                return dict(row)
            columns = [desc[0] for desc in (cur.description or [])]
            return dict(zip(columns, row))


def _db_save_result_metadata(job_id: str, client_id: str, s3_object_key: str) -> bool:
    """보관 가능한 행 한 건에만 결과 메타데이터를 기록합니다."""
    with _storage_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(SQL_MARK_RESULT_SAVED, (s3_object_key, job_id, client_id))
            updated = cur.rowcount
        if updated not in (0, 1):
            raise RuntimeError("Unexpected result storage update count")
        conn.commit()
        return updated == 1


def _validate_job_eligible_for_storage(
    job_id: str,
    client_id: str,
) -> tuple[dict[str, Any], datetime]:
    """
    보관 요청/완료 처리 전 작업의 소유권, 만료 여부, 중복 보관 여부, COMPLETED 상태를 검증합니다.
    """
    row = _db_get_job(job_id)
    if row is None or str(row.get("client_id") or "").lower() != client_id:
        raise ResultStorageError(
            404,
            "JOB_NOT_FOUND",
            "요청하신 작업을 찾을 수 없습니다.",
        )

    now_utc = datetime.now(timezone.utc)
    status = str(row.get("status") or "").upper()
    expires_dt = _parse_datetime_utc(row["expires_at"])

    if status in {"DELETED", "EXPIRED"} or row.get("deleted_at") is not None or expires_dt <= now_utc:
        raise ResultStorageError(
            410,
            "JOB_EXPIRED",
            "보관 기간(24시간)이 만료되었거나 삭제된 작업입니다.",
        )

    if _is_result_already_saved(row):
        raise ResultStorageError(
            409,
            "RESULT_ALREADY_SAVED",
            "이미 결과물이 보관된 작업입니다.",
        )

    if status != "COMPLETED":
        raise ResultStorageError(
            400,
            "INVALID_RESULT",
            "탐지가 완료된 작업만 결과물을 보관할 수 있습니다.",
        )

    return row, expires_dt


def _is_s3_not_found(exc: ClientError) -> bool:
    err = exc.response.get("Error", {}) if isinstance(exc.response, dict) else {}
    meta = exc.response.get("ResponseMetadata", {}) if isinstance(exc.response, dict) else {}
    code = str(err.get("Code") or "")
    http_status = meta.get("HTTPStatusCode")
    return code in {"404", "NoSuchKey", "NotFound"} or (not code and http_status == 404)


def _candidate_result_keys(
    job_id: str,
    file_type: str,
    preferred_content_type: Optional[str] = None,
) -> list[str]:
    """HeadObject로 확인할 S3 객체 키 후보 목록을 우선순위대로 생성합니다."""
    exts = ["pdf", "png", "jpg", "jpeg"] if file_type.upper() == "PDF" else ["png", "jpg", "jpeg", "pdf"]
    if preferred_content_type and preferred_content_type in ALLOWED_CONTENT_TYPE_TO_EXT:
        pref_ext = ALLOWED_CONTENT_TYPE_TO_EXT[preferred_content_type]
        exts = [pref_ext] + [e for e in exts if e != pref_ext]
    return [f"results/{job_id}.{ext}" for ext in exts]


@router.post("/jobs/{job_id}/result/upload-url")
async def issue_result_upload_url(
    job_id: str,
    request: Request,
    client_id: str = Depends(require_valid_client_id),
):
    """
    POST /api/v1/jobs/{job_id}/result/upload-url (05-api.md 3.5절, 이슈 #52)
    - content_type(image/png, image/jpeg, application/pdf)과 size(1B~20MB) 검증
    - 키 results/{job_id}.{ext}, Content-Type, SSE-S3(AES256), content-length-range(1~20MB), 5분 만료 정책으로
      S3 Presigned POST 발급
    """
    try:
        payload = await request.json()
    except Exception:
        raise ResultStorageError(
            400,
            "INVALID_RESULT",
            "보관 요청 본문은 유효한 JSON 형식이어야 합니다.",
        )

    if not isinstance(payload, dict):
        raise ResultStorageError(
            400,
            "INVALID_RESULT",
            "보관 요청 형식이 올바르지 않습니다.",
        )

    content_type = str(payload.get("content_type") or "").strip().lower()
    size = payload.get("size")

    if content_type not in ALLOWED_CONTENT_TYPE_TO_EXT:
        raise ResultStorageError(
            400,
            "INVALID_RESULT",
            "보관 가능한 결과물 형식은 PNG, JPEG, PDF만 허용됩니다.",
        )

    if isinstance(size, bool) or not isinstance(size, int) or not (MIN_RESULT_BYTES <= size <= MAX_RESULT_BYTES):
        raise ResultStorageError(
            400,
            "INVALID_RESULT",
            "결과물 크기는 1바이트 이상 20MB 이하여야 합니다.",
        )

    normalized_job_id = str(job_id).strip().lower()
    _validate_job_eligible_for_storage(job_id=normalized_job_id, client_id=client_id)

    bucket = os.getenv("S3_BUCKET", "").strip()
    if not bucket:
        raise ResultStorageError(
            500,
            "INTERNAL_ERROR",
            "결과 보관 버킷 설정이 완료되지 않았습니다.",
        )

    ext = ALLOWED_CONTENT_TYPE_TO_EXT[content_type]
    s3_key = f"results/{normalized_job_id}.{ext}"

    s3_client = _get_s3_client()
    presigned = s3_client.generate_presigned_post(
        Bucket=bucket,
        Key=s3_key,
        Fields={
            "Content-Type": content_type,
            "x-amz-server-side-encryption": "AES256",
        },
        Conditions=[
            {"key": s3_key},
            {"Content-Type": content_type},
            {"x-amz-server-side-encryption": "AES256"},
            ["content-length-range", MIN_RESULT_BYTES, MAX_RESULT_BYTES],
        ],
        ExpiresIn=PRESIGNED_POST_EXPIRES_SECONDS,
    )

    return {
        "upload": {
            "url": presigned["url"],
            "fields": presigned["fields"],
        },
        "expires_in_seconds": PRESIGNED_POST_EXPIRES_SECONDS,
    }


@router.post("/jobs/{job_id}/result/complete")
async def complete_result_upload(
    job_id: str,
    request: Request,
    client_id: str = Depends(require_valid_client_id),
):
    """
    POST /api/v1/jobs/{job_id}/result/complete (05-api.md 3.6절, 이슈 #52)
    - S3 HeadObject로 실제 객체 존재 여부와 크기(1B~20MB)·형식을 검증
    - 확인 완료 후 RDS에 s3_object_key와 result_saved_at을 기록하고 200 응답
    """
    preferred_content_type: Optional[str] = None
    raw_body = await request.body()
    if raw_body.strip():
        try:
            body_json = await request.json()
        except Exception:
            raise ResultStorageError(
                400,
                "INVALID_RESULT",
                "요청 본문이 올바른 JSON 형식이 아닙니다.",
            )
        if isinstance(body_json, dict) and body_json.get("content_type"):
            preferred_content_type = str(body_json["content_type"]).strip().lower()

    normalized_job_id = str(job_id).strip().lower()
    row, expires_dt = _validate_job_eligible_for_storage(job_id=normalized_job_id, client_id=client_id)

    bucket = os.getenv("S3_BUCKET", "").strip()
    if not bucket:
        raise ResultStorageError(
            500,
            "INTERNAL_ERROR",
            "결과 보관 버킷 설정이 완료되지 않았습니다.",
        )

    s3_client = _get_s3_client()
    candidate_keys = _candidate_result_keys(
        job_id=normalized_job_id,
        file_type=str(row.get("file_type") or ""),
        preferred_content_type=preferred_content_type,
    )

    found_key: Optional[str] = None
    head_meta: Optional[dict[str, Any]] = None

    for key in candidate_keys:
        try:
            head_meta = s3_client.head_object(Bucket=bucket, Key=key)
            found_key = key
            break
        except ClientError as exc:
            if _is_s3_not_found(exc):
                continue
            raise ResultStorageError(
                500,
                "INTERNAL_ERROR",
                "보관된 결과물을 확인하는 중 오류가 발생했습니다.",
            )

    if found_key is None or head_meta is None:
        raise ResultStorageError(
            404,
            "RESULT_NOT_FOUND",
            "S3에 업로드된 결과물을 찾을 수 없습니다. 업로드를 먼저 완료해 주세요.",
        )

    content_length = head_meta.get("ContentLength")
    if (
        isinstance(content_length, bool)
        or not isinstance(content_length, int)
        or not (MIN_RESULT_BYTES <= content_length <= MAX_RESULT_BYTES)
    ):
        raise ResultStorageError(
            400,
            "INVALID_RESULT",
            "업로드된 결과물 크기가 허용 범위(1B~20MB)를 벗어났습니다.",
        )

    head_content_type = str(head_meta.get("ContentType") or "").split(";")[0].strip().lower()
    extension = found_key.rsplit(".", 1)[-1]
    if extension == "jpeg":  # Existing result keys can use either JPEG extension.
        extension = "jpg"
    if (
        ALLOWED_CONTENT_TYPE_TO_EXT.get(head_content_type) != extension
        or head_meta.get("ServerSideEncryption") != "AES256"
    ):
        raise ResultStorageError(
            400,
            "INVALID_RESULT",
            "업로드된 결과물의 형식 또는 암호화 설정이 올바르지 않습니다.",
        )

    saved = _db_save_result_metadata(
        job_id=normalized_job_id,
        client_id=client_id,
        s3_object_key=found_key,
    )
    if not saved:
        _validate_job_eligible_for_storage(job_id=normalized_job_id, client_id=client_id)
        raise ResultStorageError(
            500,
            "INTERNAL_ERROR",
            "결과 보관 정보를 기록하지 못했습니다.",
        )

    return {
        "job_id": normalized_job_id,
        "result_saved": True,
        "expires_at": _format_utc_iso(expires_dt),
    }
