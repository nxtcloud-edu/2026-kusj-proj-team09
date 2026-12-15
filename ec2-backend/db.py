import json
import os
import ssl
import uuid
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlparse

import pymysql
from dbutils.pooled_db import PooledDB
from dotenv import load_dotenv
from pymysql.cursors import DictCursor

def load_backend_environment(backend_dir: Path) -> None:
    load_dotenv(backend_dir.parent / ".env", interpolate=False)
    load_dotenv(backend_dir / ".env", interpolate=False)


load_backend_environment(Path(__file__).resolve().parent)

pool: Optional[PooledDB] = None

# ---------------------------------------------------------------------------
# SQL 상수 (모두 %s 파라미터 바인딩, 현재 전용 DB의 masking_jobs 테이블만 접근)
# ---------------------------------------------------------------------------
SQL_INSERT_JOB = """
INSERT INTO masking_jobs (
    job_id,
    client_id,
    file_type,
    status
) VALUES (%s, %s, %s, 'PROCESSING')
""".strip()

SQL_COMPLETE_JOB = """
UPDATE masking_jobs
SET status = 'COMPLETED',
    pipeline_mode = %s,
    page_count = %s,
    detected_count = %s,
    detected_by_type = %s,
    completed_at = CURRENT_TIMESTAMP(6),
    updated_at = CURRENT_TIMESTAMP(6)
WHERE job_id = %s
  AND client_id = %s
  AND status = 'PROCESSING'
""".strip()

SQL_FAIL_JOB = """
UPDATE masking_jobs
SET status = 'FAILED',
    error_code = %s,
    completed_at = CURRENT_TIMESTAMP(6),
    updated_at = CURRENT_TIMESTAMP(6)
WHERE job_id = %s
  AND client_id = %s
  AND status = 'PROCESSING'
""".strip()

SQL_SELECT_JOB = """
SELECT
    job_id,
    client_id,
    file_type,
    pipeline_mode,
    page_count,
    detected_count,
    detected_by_type,
    status,
    error_code,
    s3_object_key,
    result_saved_at,
    created_at,
    updated_at,
    completed_at,
    expires_at,
    deleted_at,
    (expires_at < CURRENT_TIMESTAMP(6)) AS is_expired
FROM masking_jobs
WHERE job_id = %s
  AND client_id = %s
""".strip()

SQL_LIST_JOBS = """
SELECT
    job_id,
    client_id,
    file_type,
    pipeline_mode,
    page_count,
    detected_count,
    detected_by_type,
    status,
    error_code,
    s3_object_key,
    result_saved_at,
    created_at,
    updated_at,
    completed_at,
    expires_at,
    deleted_at,
    (expires_at < CURRENT_TIMESTAMP(6)) AS is_expired
FROM masking_jobs
WHERE client_id = %s
  AND status <> 'DELETED'
ORDER BY created_at DESC
LIMIT %s
""".strip()

SQL_RECORD_RESULT_SAVED = """
UPDATE masking_jobs
SET s3_object_key = %s,
    result_saved_at = CURRENT_TIMESTAMP(6),
    updated_at = CURRENT_TIMESTAMP(6)
WHERE job_id = %s
  AND client_id = %s
  AND status = 'COMPLETED'
  AND result_saved_at IS NULL
  AND expires_at >= CURRENT_TIMESTAMP(6)
""".strip()

SQL_DELETE_JOB = """
UPDATE masking_jobs
SET status = 'DELETED',
    deleted_at = CURRENT_TIMESTAMP(6),
    updated_at = CURRENT_TIMESTAMP(6)
WHERE job_id = %s
  AND client_id = %s
  AND status IN ('COMPLETED', 'FAILED')
""".strip()


# ---------------------------------------------------------------------------
# 접속 설정 및 커넥션 풀 관리
# ---------------------------------------------------------------------------
def parse_mysql_url(database_url: str) -> dict[str, Any]:
    """mysql:// 또는 mysql+pymysql:// 형식의 URL을 PyMySQL 접속 인자로 파싱합니다."""
    try:
        parsed = urlparse(database_url)
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid DATABASE_URL host or port.") from None
    if parsed.scheme not in ("mysql", "mysql+pymysql"):
        raise ValueError("DATABASE_URL must use mysql:// or mysql+pymysql:// scheme.")

    host = parsed.hostname
    database = parsed.path.lstrip("/")
    user = unquote(parsed.username) if parsed.username else ""
    password = unquote(parsed.password) if parsed.password else os.getenv("DB_PASSWORD", "")

    if not host or not user or not database:
        raise ValueError("DATABASE_URL must include user, host, and database name.")

    return {
        "host": host,
        "port": port or 3306,
        "user": user,
        "password": password,
        "database": database,
    }


def build_ssl_context(ca_path: Optional[str] = None) -> ssl.SSLContext:
    """TLS 1.2 이상을 강제하는 SSLContext를 생성합니다."""
    ca = (ca_path if ca_path is not None else os.getenv("DB_SSL_CA", "")).strip()
    if ca:
        ctx = ssl.create_default_context(cafile=ca)
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.check_hostname = True
    else:
        # RDS REQUIRE SSL 충족용(TLS 암호화 강제, 별도 CA 파일 미지정 시)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def create_mysql_pool(database_url: str | None = None, ca_path: Optional[str] = None) -> PooledDB:
    """PyMySQL + DBUtils 커넥션 풀을 생성합니다 (SSL 필수, 세션 UTC 고정)."""
    if database_url:
        cfg = parse_mysql_url(database_url)
    else:
        required = ("DB_HOST", "DB_USER", "DB_PASSWORD", "DB_NAME")
        missing = [key for key in required if not os.getenv(key)]
        if missing:
            raise ValueError("Missing database settings: " + ", ".join(missing))
        try:
            port = int(os.getenv("DB_PORT") or "3306")
        except ValueError:
            raise ValueError("DB_PORT must be an integer between 1 and 65535.") from None
        if not 1 <= port <= 65535:
            raise ValueError("DB_PORT must be an integer between 1 and 65535.")
        cfg = {
            "host": os.environ["DB_HOST"],
            "port": port,
            "user": os.environ["DB_USER"],
            "password": os.environ["DB_PASSWORD"],
            "database": os.environ["DB_NAME"],
        }
    ssl_ctx = build_ssl_context(ca_path)
    return PooledDB(
        creator=pymysql,
        mincached=0,
        maxcached=5,
        maxconnections=10,
        blocking=True,
        ping=1,
        host=cfg["host"],
        port=cfg["port"],
        user=cfg["user"],
        password=cfg["password"],
        database=cfg["database"],
        charset="utf8mb4",
        cursorclass=DictCursor,
        ssl=ssl_ctx,
        init_command="SET time_zone = '+00:00'",
        connect_timeout=5,
        autocommit=False,
    )


def init_pool() -> None:
    global pool
    database_url = os.getenv("DATABASE_URL")
    fields = ("DB_HOST", "DB_USER", "DB_PASSWORD", "DB_NAME", "DB_PORT")
    if pool is None and (database_url or any(os.getenv(key) for key in fields)):
        pool = create_mysql_pool(database_url)


def close_pool() -> None:
    global pool
    if pool is not None:
        pool.close()
        pool = None


def check_db_connection() -> bool:
    if pool is None:
        return False
    conn = None
    try:
        conn = pool.connection()
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return True
    except Exception:
        return False
    finally:
        if conn is not None:
            conn.close()


def get_db():
    if pool is None:
        raise RuntimeError("Database connection is not configured.")
    conn = pool.connection()
    try:
        yield conn
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 쿼리 헬퍼 (UUID 소문자 하이픈 정규화, JSON 직렬화/역직렬화)
# ---------------------------------------------------------------------------
def _normalize_uuid(value: str) -> str:
    return str(uuid.UUID(str(value))).lower()


def _normalize_job_row(row: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if row is None:
        return None
    normalized = dict(row)
    raw_by_type = normalized.get("detected_by_type")
    if isinstance(raw_by_type, (str, bytes, bytearray)):
        normalized["detected_by_type"] = json.loads(raw_by_type)
    if "is_expired" in normalized:
        normalized["is_expired"] = bool(normalized["is_expired"])
    return normalized


# ---------------------------------------------------------------------------
# masking_jobs CRUD 쿼리 함수
# ---------------------------------------------------------------------------
def create_job(
    conn: Any,
    client_id: str,
    file_type: str,
    job_id: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """신규 탐지 작업을 PROCESSING 상태로 생성한 뒤 별도 SELECT로 행을 반환합니다."""
    norm_job_id = _normalize_uuid(job_id) if job_id else str(uuid.uuid4())
    norm_client_id = _normalize_uuid(client_id)

    with conn.cursor() as cursor:
        cursor.execute(SQL_INSERT_JOB, (norm_job_id, norm_client_id, file_type))
    conn.commit()
    return get_job(conn, norm_job_id, norm_client_id)


def complete_job(
    conn: Any,
    job_id: str,
    client_id: str,
    pipeline_mode: str,
    page_count: int,
    detected_count: int,
    detected_by_type: Optional[dict[str, int]] = None,
) -> Optional[dict[str, Any]]:
    """PROCESSING 상태 작업을 COMPLETED로 갱신합니다."""
    norm_job_id = _normalize_uuid(job_id)
    norm_client_id = _normalize_uuid(client_id)
    by_type_json = json.dumps(detected_by_type or {}, ensure_ascii=False)

    with conn.cursor() as cursor:
        cursor.execute(
            SQL_COMPLETE_JOB,
            (
                pipeline_mode,
                int(page_count),
                int(detected_count),
                by_type_json,
                norm_job_id,
                norm_client_id,
            ),
        )
        updated = cursor.rowcount
    conn.commit()
    if updated == 0:
        return None
    return get_job(conn, norm_job_id, norm_client_id)


def fail_job(
    conn: Any,
    job_id: str,
    client_id: str,
    error_code: str,
) -> Optional[dict[str, Any]]:
    """PROCESSING 상태 작업을 FAILED로 갱신합니다."""
    norm_job_id = _normalize_uuid(job_id)
    norm_client_id = _normalize_uuid(client_id)

    with conn.cursor() as cursor:
        cursor.execute(SQL_FAIL_JOB, (error_code, norm_job_id, norm_client_id))
        updated = cursor.rowcount
    conn.commit()
    if updated == 0:
        return None
    return get_job(conn, norm_job_id, norm_client_id)


def get_job(
    conn: Any,
    job_id: str,
    client_id: str,
) -> Optional[dict[str, Any]]:
    """job_id와 client_id가 모두 일치하는 단건 작업을 조회합니다."""
    norm_job_id = _normalize_uuid(job_id)
    norm_client_id = _normalize_uuid(client_id)

    with conn.cursor() as cursor:
        cursor.execute(SQL_SELECT_JOB, (norm_job_id, norm_client_id))
        row = cursor.fetchone()
    return _normalize_job_row(row)


def list_jobs(
    conn: Any,
    client_id: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """삭제되지 않은 작업 이력을 최신순으로 조회합니다."""
    norm_client_id = _normalize_uuid(client_id)
    safe_limit = max(1, min(int(limit), 100))

    with conn.cursor() as cursor:
        cursor.execute(SQL_LIST_JOBS, (norm_client_id, safe_limit))
        rows = cursor.fetchall() or []
    return [_normalize_job_row(r) for r in rows]


def record_result_saved(
    conn: Any,
    job_id: str,
    client_id: str,
    s3_object_key: str,
) -> Optional[dict[str, Any]]:
    """만료 전 미보관 COMPLETED 작업에 S3 키와 보관 시각을 기록합니다."""
    norm_job_id = _normalize_uuid(job_id)
    norm_client_id = _normalize_uuid(client_id)

    with conn.cursor() as cursor:
        cursor.execute(
            SQL_RECORD_RESULT_SAVED,
            (s3_object_key, norm_job_id, norm_client_id),
        )
        updated = cursor.rowcount
    conn.commit()
    if updated == 0:
        return None
    return get_job(conn, norm_job_id, norm_client_id)


def delete_job(
    conn: Any,
    job_id: str,
    client_id: str,
) -> bool:
    """COMPLETED 또는 FAILED 작업을 DELETED 상태로 논리 삭제합니다."""
    norm_job_id = _normalize_uuid(job_id)
    norm_client_id = _normalize_uuid(client_id)

    with conn.cursor() as cursor:
        cursor.execute(SQL_DELETE_JOB, (norm_job_id, norm_client_id))
        updated = cursor.rowcount
    conn.commit()
    return updated > 0
