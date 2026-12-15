"""
job_history.py
- 이슈 #33(작업 이력과 보관 결과 다운로드 URL API) 및 #34(DELETE /jobs/{id} 결과물 즉시 삭제 API) 구현 모듈
- 05-api.md 3.4, 3.7, 3.8절 계약을 준수하며 원본 파일명을 저장하거나 반환하지 않습니다.
"""

from datetime import datetime, timezone
import os
import posixpath
from typing import Any, Optional
import uuid

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, Query, Request, Response

import db

router = APIRouter(prefix="/api/v1", tags=["jobs-history"])

DEFAULT_HISTORY_LIMIT = 20
MAX_HISTORY_LIMIT = 50
RESULT_EXTENSIONS = ("pdf", "png", "jpg", "jpeg")
PRESIGNED_GET_EXPIRES_SECONDS = 300  # 5분 (05-api.md 3.7절)

SQL_LIST_CLIENT_JOBS = """
SELECT
    job_id,
    client_id,
    status,
    file_type,
    pipeline_mode,
    page_count,
    detected_count,
    s3_object_key,
    result_saved_at,
    created_at,
    expires_at,
    deleted_at
FROM masking_jobs
WHERE client_id = %s
  AND status <> 'DELETED'
ORDER BY created_at DESC
LIMIT %s
""".strip()

SQL_GET_JOB_BY_ID = """
SELECT
    job_id,
    client_id,
    status,
    file_type,
    pipeline_mode,
    page_count,
    detected_count,
    s3_object_key,
    result_saved_at,
    created_at,
    expires_at,
    deleted_at
FROM masking_jobs
WHERE job_id = %s
LIMIT 1
""".strip()

SQL_MARK_JOB_DELETED = """
UPDATE masking_jobs
SET
    status = 'DELETED',
    deleted_at = CURRENT_TIMESTAMP(6),
    updated_at = CURRENT_TIMESTAMP(6)
WHERE job_id = %s
  AND client_id = %s
""".strip()


class HistoryApiError(Exception):
    """이력·다운로드·삭제 API 처리 중 표준 오류 응답을 전달하기 위한 예외"""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


def require_valid_client_id(request: Request) -> str:
    """X-Client-Id 헤더가 유효한 UUID 형식인지 검증합니다 (05-api.md 1절)."""
    raw_client_id = (request.headers.get("X-Client-Id") or "").strip()
    if not raw_client_id:
        raise HistoryApiError(
            400,
            "INVALID_CLIENT_ID",
            "X-Client-Id 헤더가 누락되었습니다.",
        )
    try:
        return str(uuid.UUID(raw_client_id)).lower()
    except ValueError:
        raise HistoryApiError(
            400,
            "INVALID_CLIENT_ID",
            "X-Client-Id 헤더가 올바른 UUID 형식이 아닙니다.",
        )


def _normalize_utc(dt: datetime) -> datetime:
    """naive/aware datetime을 모두 UTC aware datetime으로 정규화합니다."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_utc_iso(dt: datetime) -> str:
    """UTC datetime을 ISO 8601 UTC 문자열(YYYY-MM-DDTHH:MM:SSZ)로 변환합니다."""
    return _normalize_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_datetime_utc(value: Any) -> datetime:
    """DB datetime 또는 ISO 문자열을 UTC datetime으로 파싱합니다."""
    if isinstance(value, datetime):
        return _normalize_utc(value)
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        return _normalize_utc(datetime.fromisoformat(cleaned))
    raise ValueError("지원하지 않는 시각 형식입니다.")


def _is_result_saved(row: dict[str, Any]) -> bool:
    return row.get("result_saved_at") is not None


def _is_job_expired_or_deleted(row: dict[str, Any], now_utc: datetime) -> bool:
    """작업 상태가 DELETED/EXPIRED이거나 expires_at이 지났는지 판별합니다."""
    status = str(row.get("status") or "").upper()
    if status in {"DELETED", "EXPIRED"} or row.get("deleted_at") is not None:
        return True
    expires_raw = row.get("expires_at")
    if expires_raw is None:
        return False
    return _parse_datetime_utc(expires_raw) <= now_utc


def _resolve_download_extension(row: dict[str, Any]) -> str:
    """보관된 S3 객체 키 또는 file_type에서 안전한 다운로드 확장자를 결정합니다."""
    s3_key = str(row.get("s3_object_key") or "").strip()
    if s3_key:
        _, ext = posixpath.splitext(s3_key)
        clean_ext = ext.lstrip(".").lower()
        if clean_ext in RESULT_EXTENSIONS:
            return clean_ext
    file_type = str(row.get("file_type") or "").upper()
    return "pdf" if file_type == "PDF" else "png"


def _get_s3_client():
    """S3 Presigned GET 및 객체 삭제용 boto3 S3 클라이언트를 생성합니다."""
    region = os.getenv("AWS_REGION", "us-east-1")
    return boto3.client("s3", region_name=region)


def _db_list_jobs(client_id: str, limit: int) -> list[dict[str, Any]]:
    """RDS에서 해당 client_id의 비삭제 작업 이력을 최신순으로 조회합니다."""
    if getattr(db, "pool", None) is None:
        return []
    gen = db.get_db()
    conn = next(gen)
    try:
        with conn.cursor() as cur:
            cur.execute(SQL_LIST_CLIENT_JOBS, (client_id, limit))
            rows = cur.fetchall()
            if rows and isinstance(rows[0], dict):
                return list(rows)
            columns = [desc[0] for desc in (cur.description or [])]
            return [dict(zip(columns, r)) for r in rows]
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def _db_get_job(job_id: str) -> Optional[dict[str, Any]]:
    """RDS에서 job_id로 단건 작업 메타데이터를 조회합니다."""
    if getattr(db, "pool", None) is None:
        return None
    gen = db.get_db()
    conn = next(gen)
    try:
        with conn.cursor() as cur:
            cur.execute(SQL_GET_JOB_BY_ID, (job_id,))
            row = cur.fetchone()
            if row is None:
                return None
            if isinstance(row, dict):
                return dict(row)
            columns = [desc[0] for desc in (cur.description or [])]
            return dict(zip(columns, row))
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def _db_mark_deleted(job_id: str, client_id: str) -> None:
    """RDS에서 작업 상태를 DELETED로 바꾸고 deleted_at을 기록합니다."""
    if getattr(db, "pool", None) is None:
        return
    gen = db.get_db()
    conn = next(gen)
    try:
        with conn.cursor() as cur:
            cur.execute(SQL_MARK_JOB_DELETED, (job_id, client_id))
        if hasattr(conn, "commit"):
            conn.commit()
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def _delete_s3_result_objects(
    s3_client: Any,
    bucket: str,
    job_id: str,
    s3_object_key: Optional[str],
) -> None:
    """기록된 객체 키와 작업별 결과 키를 버킷 조회 없이 삭제합니다."""
    keys_to_delete = {f"results/{job_id}.{ext}" for ext in RESULT_EXTENSIONS}
    if s3_object_key:
        keys_to_delete.add(s3_object_key)

    for key in sorted(keys_to_delete):
        s3_client.delete_object(Bucket=bucket, Key=key)


@router.get("/jobs")
def list_jobs(
    limit: int = Query(default=DEFAULT_HISTORY_LIMIT, ge=1, le=MAX_HISTORY_LIMIT),
    client_id: str = Depends(require_valid_client_id),
):
    """
    GET /api/v1/jobs (05-api.md 3.4절, 이슈 #33)
    - 요청자의 X-Client-Id와 일치하는 작업만 조회 (삭제된 작업 제외)
    - limit 기본 20, 최대 50 제한 및 result_saved 포함
    """
    effective_limit = max(1, min(int(limit), MAX_HISTORY_LIMIT))
    now_utc = datetime.now(timezone.utc)
    rows = _db_list_jobs(client_id=client_id, limit=effective_limit)

    jobs: list[dict[str, Any]] = []
    for row in rows:
        status = str(row.get("status") or "").upper()
        if status == "DELETED" or row.get("deleted_at") is not None:
            continue

        created_dt = _parse_datetime_utc(row["created_at"])
        expires_dt = _parse_datetime_utc(row["expires_at"])
        is_expired = status == "EXPIRED" or expires_dt <= now_utc

        jobs.append(
            {
                "job_id": str(row["job_id"]),
                "status": status,
                "file_type": str(row["file_type"]),
                "pipeline_mode": row.get("pipeline_mode"),
                "page_count": int(row.get("page_count") or 1),
                "detected_count": int(row.get("detected_count") or 0),
                "result_saved": _is_result_saved(row),
                "created_at": _format_utc_iso(created_dt),
                "expires_at": _format_utc_iso(expires_dt),
                "is_expired": is_expired,
            }
        )

    return {"jobs": jobs}


@router.get("/jobs/{job_id}/result")
def get_job_result_download_url(
    job_id: str,
    client_id: str = Depends(require_valid_client_id),
):
    """
    GET /api/v1/jobs/{job_id}/result (05-api.md 3.7절, 이슈 #33)
    - client_id 불일치 또는 미존재: 404 JOB_NOT_FOUND
    - 만료 또는 삭제된 작업: 410 JOB_EXPIRED
    - 보관되지 않은 작업: 404 RESULT_NOT_FOUND
    - 보관된 경우: 5분 유효시간, attachment filename="masked_{job_id 앞 8자리}.{ext}" Presigned GET 발급
    """
    normalized_job_id = str(job_id).strip().lower()
    row = _db_get_job(normalized_job_id)

    # 다른 사용자의 작업이 존재하는지 여부를 노출하지 않도록 불일치 시 404 반환
    if row is None or str(row.get("client_id") or "").lower() != client_id:
        raise HistoryApiError(
            404,
            "JOB_NOT_FOUND",
            "요청하신 작업을 찾을 수 없습니다.",
        )

    now_utc = datetime.now(timezone.utc)
    if _is_job_expired_or_deleted(row, now_utc):
        raise HistoryApiError(
            410,
            "JOB_EXPIRED",
            "보관 기간(24시간)이 만료되었거나 삭제된 작업입니다.",
        )

    s3_object_key = str(row.get("s3_object_key") or "").strip()
    if not _is_result_saved(row) or not s3_object_key:
        raise HistoryApiError(
            404,
            "RESULT_NOT_FOUND",
            "보관된 결과물이 없습니다.",
        )

    ext = _resolve_download_extension(row)
    # 원본 파일명을 절대 사용하지 않고 job_id 앞 8자리만 사용 (05-api.md 1절, #33 완료 조건)
    safe_filename = f"masked_{normalized_job_id[:8]}.{ext}"

    bucket = os.getenv("S3_BUCKET", "").strip()
    if not bucket:
        raise HistoryApiError(
            500,
            "INTERNAL_ERROR",
            "결과 보관 버킷 설정이 완료되지 않았습니다.",
        )

    s3_client = _get_s3_client()
    download_url = s3_client.generate_presigned_url(
        ClientMethod="get_object",
        Params={
            "Bucket": bucket,
            "Key": s3_object_key,
            "ResponseContentDisposition": f'attachment; filename="{safe_filename}"',
        },
        ExpiresIn=PRESIGNED_GET_EXPIRES_SECONDS,
    )

    return {
        "job_id": normalized_job_id,
        "download_url": download_url,
        "filename": safe_filename,
        "expires_in_seconds": PRESIGNED_GET_EXPIRES_SECONDS,
    }


@router.delete("/jobs/{job_id}", status_code=204)
def delete_job_and_result(
    job_id: str,
    client_id: str = Depends(require_valid_client_id),
):
    """
    DELETE /api/v1/jobs/{job_id} (05-api.md 3.8절, 이슈 #34)
    - client_id 불일치 또는 미존재: 404 JOB_NOT_FOUND
    - 이미 삭제되었거나 만료된 작업: 410 JOB_EXPIRED
    - 보관된 결과물이 있으면 S3(results/{job_id}.*)에서 즉시 삭제 후 RDS status=DELETED, deleted_at 기록
    - 204 No Content 응답
    """
    normalized_job_id = str(job_id).strip().lower()
    row = _db_get_job(normalized_job_id)

    if row is None or str(row.get("client_id") or "").lower() != client_id:
        raise HistoryApiError(
            404,
            "JOB_NOT_FOUND",
            "요청하신 작업을 찾을 수 없습니다.",
        )

    now_utc = datetime.now(timezone.utc)
    if _is_job_expired_or_deleted(row, now_utc):
        raise HistoryApiError(
            410,
            "JOB_EXPIRED",
            "이미 삭제되었거나 보관 기간(24시간)이 만료된 작업입니다.",
        )

    s3_object_key = str(row.get("s3_object_key") or "").strip() or None
    if _is_result_saved(row) or s3_object_key:
        bucket = os.getenv("S3_BUCKET", "").strip()
        if not bucket:
            raise HistoryApiError(500, "INTERNAL_ERROR", "결과 보관 버킷 설정이 완료되지 않았습니다.")
        try:
            s3_client = _get_s3_client()
            _delete_s3_result_objects(
                s3_client=s3_client,
                bucket=bucket,
                job_id=normalized_job_id,
                s3_object_key=s3_object_key,
            )
        except (BotoCoreError, ClientError) as exc:
            raise HistoryApiError(500, "INTERNAL_ERROR", "보관된 결과물을 삭제할 수 없습니다.") from exc

    _db_mark_deleted(job_id=normalized_job_id, client_id=client_id)
    return Response(status_code=204)
