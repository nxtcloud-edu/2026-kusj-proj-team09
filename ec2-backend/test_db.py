"""
test_db.py
- 이슈 #69(백엔드 DB MySQL 8.4 전환) 검증용 단위/통합 테스트
- 기본 실행 시에는 실제 MySQL 서버 없이 스키마 문법, URL 파싱, TLS 설정,
  모든 CRUD 함수의 %s 파라미터 쿼리를 가짜(Fake) 커서로 검증합니다.
- 환경변수 RUN_LIVE_DB_TEST=1 설정 시에만 공유 RDS MySQL 실연결(TLS·UTC)을 점검합니다.
"""

import json
import os
import pathlib
import re
import ssl
import tempfile
import unittest
from unittest.mock import patch

import db


class FakeCursor:
    """실제 DB 없이 실행된 SQL과 바인딩 파라미터를 기록하는 가짜 커서"""

    def __init__(self, fetchone_values=None, fetchall_value=None, rowcount=1):
        self.executed = []  # (sql, params) 튜플이 순서대로 기록됨
        self._fetchone_values = list(fetchone_values or [])
        self._fetchall_value = fetchall_value
        self.rowcount = rowcount

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        """실행 요청된 SQL과 %s 바인딩 인자를 저장"""
        self.executed.append((sql, params))

    def fetchone(self):
        """미리 준비한 단건 조회 결과를 앞에서부터 하나씩 반환"""
        if self._fetchone_values:
            return self._fetchone_values.pop(0)
        return None

    def fetchall(self):
        """미리 준비한 다건 조회 결과 리스트를 반환"""
        return self._fetchall_value


class FakeConnection:
    """트랜잭션 commit 횟수와 연결 종료(close) 여부를 추적하는 가짜 커넥션"""

    def __init__(self, cursor):
        self._cursor = cursor
        self.committed = 0
        self.closed = False

    def cursor(self):
        return self._cursor

    def commit(self):
        self.committed += 1

    def close(self):
        self.closed = True


class TestMySQLSchemaAndConfig(unittest.TestCase):
    """MySQL 8.4 DDL 규칙, 접속 URL 파싱, TLS 강제 및 SQL 안전성 검증"""

    def test_schema_sql_matches_mysql8_rules(self):
        """schema.sql이 MySQL 8 기준을 지키고 PostgreSQL·타 DB 접근 구문이 없는지 확인"""
        schema_path = pathlib.Path(__file__).parent / "schema.sql"
        raw_sql = schema_path.read_text(encoding="utf-8")

        # 주석(-- 한 줄 주석, /* */ 블록 주석)은 제외하고 실제 실행될 SQL 본문만 검사
        sql = re.sub(r"--[^\n]*", "", raw_sql)
        sql = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)

        # 1) 필수 MySQL 8.4 테이블·타입·표현식 기본값·인라인 인덱스 포함 여부 확인
        self.assertIn("masking_jobs", sql)
        self.assertIn("CHAR(36)", sql)
        self.assertIn("JSON", sql)
        self.assertIn("DATETIME(6)", sql)
        self.assertIn("CURRENT_TIMESTAMP(6)", sql)
        self.assertIn("INTERVAL 24 HOUR", sql)
        self.assertIn("INDEX idx_masking_jobs_client_created", sql)
        self.assertIn("INDEX idx_masking_jobs_status", sql)
        self.assertIn("utf8mb4", sql)

        # 2) PostgreSQL 전용 문법 및 공유 RDS에서 금지된 타 DB/권한 변경 구문 차단 확인
        for forbidden in (
            r"\bUUID\b",
            r"\bJSONB\b",
            r"\bTIMESTAMPTZ\b",
            r"\bNOW\s*\(",
            r"\bRETURNING\b",
            r"\bCREATE\s+INDEX\b",
            r"\bUSE\s+",
            r"\bCREATE\s+DATABASE\b",
            r"\bGRANT\s+",
            r"\$\d+",
        ):
            self.assertIsNone(
                re.search(forbidden, sql, re.IGNORECASE),
                f"허용되지 않는 SQL 패턴이 포함되어 있습니다: {forbidden}",
            )

    def test_parse_mysql_url_valid_and_invalid(self):
        """mysql:// URL 파싱(특수문자 인코딩 비밀번호 포함)과 PostgreSQL URL 거부 확인"""
        cfg = db.parse_mysql_url(
            "mysql://kusj_dl_18_user:p%40ss@nxt-kusj-dl-3tier.example.com:3306/kusj_dl_18"
        )
        self.assertEqual(cfg["host"], "nxt-kusj-dl-3tier.example.com")
        self.assertEqual(cfg["port"], 3306)
        self.assertEqual(cfg["user"], "kusj_dl_18_user")
        self.assertEqual(cfg["password"], "p@ss")
        self.assertEqual(cfg["database"], "kusj_dl_18")

        # PostgreSQL 스킴이 남아 있으면 즉시 ValueError 발생해야 함
        with self.assertRaises(ValueError):
            db.parse_mysql_url("postgresql://user:pass@localhost:5432/masking")

    def test_ssl_context_enforces_tls(self):
        """RDS 접속 시 TLS 1.2 이상 암호화 컨텍스트가 강제되는지 확인"""
        ctx = db.build_ssl_context("")
        self.assertIsInstance(ctx, ssl.SSLContext)
        self.assertGreaterEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_root_env_fields_pass_literal_password_and_verify_ca(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"DB_USER": "process-user"}, clear=True),
            patch.object(db, "pool", None),
            patch.object(db, "PooledDB") as pool_factory,
            patch.object(ssl, "create_default_context") as tls,
        ):
            root = pathlib.Path(tmp)
            backend = root / "ec2-backend"
            backend.mkdir()
            (root / ".env").write_text(
                "DB_HOST=db.invalid\nDB_USER=file-user\nDB_PASSWORD='p@/${DB_USER}'\n"
                "DB_NAME=demo\nDB_SSL_CA=/example/ca.pem\n",
                encoding="utf-8",
            )
            (backend / ".env").write_text("DB_HOST=other.invalid\n", encoding="utf-8")
            db.load_backend_environment(backend)
            db.init_pool()
            cfg = pool_factory.call_args.kwargs
            self.assertEqual(cfg["host"], "db.invalid")
            self.assertEqual(cfg["port"], 3306)
            self.assertEqual(cfg["database"], "demo")
            self.assertEqual(cfg["user"], "process-user")
            self.assertEqual(cfg["password"], "p@/${DB_USER}")
            tls.assert_called_once_with(cafile="/example/ca.pem")
            self.assertTrue(cfg["ssl"].check_hostname)
            self.assertEqual(cfg["ssl"].verify_mode, ssl.CERT_REQUIRED)

    def test_url_precedence_and_custom_field_port(self):
        fields = {"DB_HOST": "fields.invalid", "DB_PORT": "3307", "DB_USER": "user",
                  "DB_PASSWORD": "sample", "DB_NAME": "demo"}
        with patch.dict(os.environ, fields, clear=True), patch.object(db, "PooledDB") as factory:
            db.create_mysql_pool()
            self.assertEqual(factory.call_args.kwargs["port"], 3307)
            os.environ["DATABASE_URL"] = "mysql://user:sample@url.invalid/demo"
            with patch.object(db, "pool", None):
                db.init_pool()
            self.assertEqual(factory.call_args.kwargs["host"], "url.invalid")
            self.assertEqual(factory.call_args.kwargs["port"], 3306)

    def test_partial_config_and_invalid_port_do_not_expose_values(self):
        with patch.dict(os.environ, {"DB_PASSWORD": "private-test-value"}, clear=True):
            with self.assertRaises(ValueError) as error:
                db.init_pool()
            self.assertIn("DB_HOST", str(error.exception))
            self.assertNotIn("private-test-value", str(error.exception))
            os.environ.update(DB_HOST="db.invalid", DB_USER="user", DB_NAME="demo",
                              DB_PORT="private-test-value")
            with self.assertRaises(ValueError) as error:
                db.init_pool()
            self.assertIn("DB_PORT", str(error.exception))
            self.assertNotIn("private-test-value", str(error.exception))

    def test_all_sql_constants_use_percent_s_and_only_masking_jobs(self):
        """모든 쿼리 상수가 %s 파라미터만 사용하고 전용 DB의 masking_jobs만 접근하는지 확인"""
        sqls = [
            db.SQL_INSERT_JOB,
            db.SQL_COMPLETE_JOB,
            db.SQL_FAIL_JOB,
            db.SQL_SELECT_JOB,
            db.SQL_LIST_JOBS,
            db.SQL_RECORD_RESULT_SAVED,
            db.SQL_DELETE_JOB,
        ]
        for q in sqls:
            self.assertIn("%s", q)
            self.assertIn("masking_jobs", q)
            self.assertNotIn("RETURNING", q.upper())
            # PostgreSQL 위치 파라미터($1 등) 및 타 DB 접두사(other_db.masking_jobs) 금지
            self.assertIsNone(re.search(r"\$\d+", q))
            self.assertIsNone(re.search(r"\b[a-zA-Z0-9_]+\.masking_jobs\b", q))


class TestJobQueriesWithoutMySQL(unittest.TestCase):
    """실제 MySQL 서버 없이 db.py의 CRUD 함수 동작과 파라미터 바인딩 검증"""

    CLIENT_ID = "11111111-2222-3333-4444-555555555555"
    JOB_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

    def test_create_job(self):
        """작업 생성 시 UUID 소문자 정규화 후 INSERT + 별도 SELECT(RETURNING 대체) 실행 확인"""
        row = {
            "job_id": self.JOB_ID,
            "client_id": self.CLIENT_ID,
            "file_type": "IMAGE",
            "status": "PROCESSING",
            "detected_by_type": None,
            "is_expired": 0,
        }
        cursor = FakeCursor(fetchone_values=[row])
        conn = FakeConnection(cursor)

        # 대문자 UUID를 넘겨도 소문자 하이픈 형식으로 저장되는지 검증
        created = db.create_job(conn, self.CLIENT_ID.upper(), "IMAGE", job_id=self.JOB_ID.upper())

        self.assertEqual(conn.committed, 1)
        self.assertEqual(len(cursor.executed), 2)
        self.assertEqual(cursor.executed[0], (db.SQL_INSERT_JOB, (self.JOB_ID, self.CLIENT_ID, "IMAGE")))
        self.assertEqual(cursor.executed[1], (db.SQL_SELECT_JOB, (self.JOB_ID, self.CLIENT_ID)))
        self.assertEqual(created["status"], "PROCESSING")
        self.assertFalse(created["is_expired"])

    def test_complete_job_serializes_and_deserializes_json(self):
        """작업 완료 갱신 시 detected_by_type 딕셔너리의 JSON 직렬화·역직렬화 확인"""
        by_type = {"PHONE": 2, "EMAIL": 1}
        row = {
            "job_id": self.JOB_ID,
            "client_id": self.CLIENT_ID,
            "status": "COMPLETED",
            "detected_by_type": json.dumps(by_type),
            "is_expired": 0,
        }
        cursor = FakeCursor(fetchone_values=[row], rowcount=1)
        conn = FakeConnection(cursor)

        res = db.complete_job(conn, self.JOB_ID, self.CLIENT_ID, "IMAGE", 1, 3, by_type)

        self.assertEqual(conn.committed, 1)
        self.assertEqual(
            cursor.executed[0],
            (db.SQL_COMPLETE_JOB, ("IMAGE", 1, 3, json.dumps(by_type), self.JOB_ID, self.CLIENT_ID)),
        )
        self.assertEqual(res["detected_by_type"], by_type)

    def test_fail_job(self):
        """탐지 실패 시 status='FAILED' 및 error_code 바인딩 확인"""
        row = {
            "job_id": self.JOB_ID,
            "client_id": self.CLIENT_ID,
            "status": "FAILED",
            "error_code": "WORKER_TIMEOUT",
        }
        cursor = FakeCursor(fetchone_values=[row], rowcount=1)
        conn = FakeConnection(cursor)

        res = db.fail_job(conn, self.JOB_ID, self.CLIENT_ID, "WORKER_TIMEOUT")

        self.assertEqual(cursor.executed[0], (db.SQL_FAIL_JOB, ("WORKER_TIMEOUT", self.JOB_ID, self.CLIENT_ID)))
        self.assertEqual(res["status"], "FAILED")

    def test_list_jobs_clamps_limit(self):
        """이력 목록 조회 시 limit 상한(100건) 제한 및 JSON/만료 여부 정규화 확인"""
        cursor = FakeCursor(
            fetchall_value=[{"job_id": self.JOB_ID, "detected_by_type": '{"RRN": 1}', "is_expired": 1}]
        )
        conn = FakeConnection(cursor)

        rows = db.list_jobs(conn, self.CLIENT_ID, limit=500)

        self.assertEqual(cursor.executed[0], (db.SQL_LIST_JOBS, (self.CLIENT_ID, 100)))
        self.assertEqual(rows[0]["detected_by_type"], {"RRN": 1})
        self.assertTrue(rows[0]["is_expired"])

    def test_record_result_saved_and_conflict(self):
        """이미 보관되었거나 만료된 작업(rowcount=0)일 때 None 반환(409 처리용) 확인"""
        cursor = FakeCursor(fetchone_values=[], rowcount=0)
        conn = FakeConnection(cursor)

        res = db.record_result_saved(conn, self.JOB_ID, self.CLIENT_ID, f"results/{self.JOB_ID}.png")
        self.assertIsNone(res)
        self.assertEqual(
            cursor.executed[0],
            (db.SQL_RECORD_RESULT_SAVED, (f"results/{self.JOB_ID}.png", self.JOB_ID, self.CLIENT_ID)),
        )

    def test_delete_job(self):
        """논리 삭제(DELETED) 쿼리 바인딩 및 성공 여부 반환 확인"""
        cursor = FakeCursor(rowcount=1)
        conn = FakeConnection(cursor)

        deleted = db.delete_job(conn, self.JOB_ID, self.CLIENT_ID)
        self.assertTrue(deleted)
        self.assertEqual(cursor.executed[0], (db.SQL_DELETE_JOB, (self.JOB_ID, self.CLIENT_ID)))

    def test_check_db_connection(self):
        """/health용 연결 점검이 SELECT 1 실행 후 커넥션을 풀로 반납(close)하는지 확인"""
        cursor = FakeCursor(fetchone_values=[(1,)])
        conn = FakeConnection(cursor)

        class FakePool:
            def connection(self):
                return conn

        with patch.object(db, "pool", FakePool()):
            self.assertTrue(db.check_db_connection())
            self.assertTrue(conn.closed)


@unittest.skipUnless(os.getenv("RUN_LIVE_DB_TEST") == "1", "Set RUN_LIVE_DB_TEST=1 to run live MySQL test")
class TestLiveMySQLConnection(unittest.TestCase):
    """실제 공유 RDS MySQL 8.4 연결·UTC 세션·SSL 암호화 여부 선택 실행 테스트"""

    def test_live_connection_tls_and_utc(self):
        db.init_pool()
        self.addCleanup(db.close_pool)
        self.assertTrue(db.check_db_connection())

        conn = db.pool.connection()
        try:
            with conn.cursor() as cursor:
                # 1) 세션 타임존이 UTC(+00:00)로 고정되었는지 검증
                cursor.execute("SELECT @@session.time_zone AS tz")
                tz = cursor.fetchone()["tz"]
                self.assertEqual(tz, "+00:00")

                # 2) TLS(SSL) 암호화 채널이 실제로 적용되었는지 검증
                cursor.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
                ssl_row = cursor.fetchone()
                self.assertTrue(ssl_row and ssl_row.get("Value"))
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
