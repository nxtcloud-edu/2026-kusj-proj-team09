import os
from typing import Any
from dotenv import load_dotenv
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
pool = None

if DATABASE_URL:
    pool = ConnectionPool(conninfo=DATABASE_URL, min_size=1, max_size=10, open=False)


def init_pool():
    if pool is not None:
        pool.open()


def close_pool():
    if pool is not None:
        pool.close()


def check_db_connection() -> bool:
    if pool is None:
        return False
    try:
        with pool.connection(timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def get_db():
    if pool is None:
        raise RuntimeError("DATABASE_URL is not configured.")
    with pool.connection() as conn:
        yield conn


# --- 쿼리 함수 (07-database.md 기준) ---

def create_job(conn, job_id: str, client_id: str, file_type: str) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            INSERT INTO masking_jobs (job_id, client_id, file_type, status)
            VALUES (%s, %s, %s, 'PROCESSING')
            RETURNING *
            """,
            (job_id, client_id, file_type),
        )
        return cur.fetchone()


def update_job_completed(
    conn,
    job_id: str,
    pipeline_mode: str,
    page_count: int,
    detected_count: int,
    detected_by_type: dict[str, int],
) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            UPDATE masking_jobs
            SET status = 'COMPLETED',
                pipeline_mode = %s,
                page_count = %s,
                detected_count = %s,
                detected_by_type = %s,
                completed_at = NOW(),
                updated_at = NOW()
            WHERE job_id = %s
            RETURNING *
            """,
            (pipeline_mode, page_count, detected_count, Jsonb(detected_by_type), job_id),
        )
        return cur.fetchone()


def update_job_failed(conn, job_id: str, error_code: str) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            UPDATE masking_jobs
            SET status = 'FAILED',
                error_code = %s,
                updated_at = NOW()
            WHERE job_id = %s
            RETURNING *
            """,
            (error_code, job_id),
        )
        return cur.fetchone()


def get_job(conn, job_id: str, client_id: str) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT *, (expires_at < NOW()) AS is_expired
            FROM masking_jobs
            WHERE job_id = %s AND client_id = %s
            """,
            (job_id, client_id),
        )
        return cur.fetchone()


def list_jobs(conn, client_id: str, limit: int = 20) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT *, (expires_at < NOW()) AS is_expired
            FROM masking_jobs
            WHERE client_id = %s AND status <> 'DELETED'
            ORDER BY created_at DESC
            LIMIT %s
            """,
            (client_id, limit),
        )
        return cur.fetchall()


def mark_result_saved(
    conn, job_id: str, client_id: str, s3_object_key: str
) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            UPDATE masking_jobs
            SET s3_object_key = %s,
                result_saved_at = NOW(),
                updated_at = NOW()
            WHERE job_id = %s
              AND client_id = %s
              AND status = 'COMPLETED'
              AND expires_at > NOW()
              AND result_saved_at IS NULL
            RETURNING *
            """,
            (s3_object_key, job_id, client_id),
        )
        return cur.fetchone()


def soft_delete_job(conn, job_id: str, client_id: str) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            UPDATE masking_jobs
            SET status = 'DELETED',
                deleted_at = NOW(),
                updated_at = NOW()
            WHERE job_id = %s
              AND client_id = %s
              AND status <> 'DELETED'
            RETURNING *
            """,
            (job_id, client_id),
        )
        return cur.fetchone()