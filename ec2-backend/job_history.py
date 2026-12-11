"""
job_history.py
- 이슈 #33(작업 이력과 보관 결과 다운로드 URL API) 및 #34(DELETE /jobs/{id} 결과물 즉시 삭제 API) 구현 모듈
- 05-api.md 3.4, 3.7, 3.8절 및 07-database.md MySQL 8 스키마(result_saved_at)를 준수합니다.
"""

from datetime import datetime, timezone
import os
import posixpath
from typing import Any, Optional
import uuid

import boto3
from fastapi import APIRouter, Depends, Query, Request, Response

import db

router = APIRouter(prefix="/api/v1", tags=["jobs-history"])

DEFAULT_HISTORY_LIMIT = 20
MAX_HISTORY_LIMIT = 50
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
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_utc_iso(dt: datetime) -> str:
    return _normalize_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_datetime_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        return _normalize_utc(value)
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        return _normalize_utc(datetime.fromisoformat(cleaned))
    raise ValueError("지원하지 않는 시각 형식입니다.")


def _is_result_saved(row: dict[str, Any]) -> bool:
    """MySQL 스키마의 result_saved_at과 메모리 테스트의 result_saved 필드를 모두 지원합니다."""
    if row.get("result_saved_at") is not None:
        return True
    return bool(row.get("result_saved"))


def _is_job_expired_or_deleted(row: dict[str, Any], now_utc: datetime) -> bool:
    status = str(row.get("status") or "").upper()
    if status in {"DELETED", "EXPIRED"} or row.get("deleted_at") is not None:
        return True
    expires_raw = row.get("expires_at")
    if expires_raw is None:
        return False
    return _parse_datetime_utc(expires_raw) <= now_utc


def _resolve_download_extension(row: dict[str, Any]) -> str:
    s3_key = str(row.get("s3_object_key") or "").strip()
    if s3_key:
        _, ext = posixpath.splitext(s3_key)
        clean_ext = ext.lstrip(".").lower()
        if clean_ext in {"pdf", "png", "jpg", "jpeg"}:
            return clean_ext
    file_type = str(row.get("file_type") or "").upper()
    return "pdf" if file_type == "PDF" else "png"


def _get_s3_client():
    region = os.getenv("AWS_REGION", "us-east-1")
    return boto3.client("s3", region_name=region)


def _db_list_jobs(client_id: str, limit: int) -> list[dict[str, Any]]:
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
    if not bucket:
        return

    keys_to_delete: set[str] = set()
    if s3_object_key:
        keys_to_delete.add(s3_object_key)

    prefix = f"results/{job_id}."
    listed = s3_client.list_objects_v2(Bucket=bucket, Prefix=prefix)
    for obj in listed.get("Contents", []):
        key = obj.get("Key")
        if key:
            keys_to_delete.add(key)

    for key in sorted(keys_to_delete):
        s3_client.delete_object(Bucket=bucket, Key=key)


@router.get("/jobs")
def list_jobs(
    limit: int = Query(default=DEFAULT_HISTORY_LIMIT, ge=1, le=MAX_HISTORY_LIMIT),
    client_id: str = Depends(require_valid_client_id),
):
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
        if bucket:
            s3_client = _get_s3_client()
            _delete_s3_result_objects(
                s3_client=s3_client,
                bucket=bucket,
                job_id=normalized_job_id,
                s3_object_key=s3_object_key,
            )

    _db_mark_deleted(job_id=normalized_job_id, client_id=client_id)
    return Response(status_code=204)