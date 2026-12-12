"""
test_jobs_history_delete.py
- 이슈 #33(GET /jobs, GET /jobs/{id}/result) 및 #34(DELETE /jobs/{id}) 완료 조건 검증 테스트
"""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, call, patch

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient
from botocore.exceptions import ClientError

import job_history
import main


class InMemoryJobStore:
    """RDS 없이 #33/#34의 상태 전이(보관 -> 조회 -> 삭제 -> 410)를 검증하는 테스트용 저장소"""

    def __init__(self, initial_jobs: list[dict]):
        self.jobs: dict[str, dict] = {j["job_id"]: dict(j) for j in initial_jobs}

    def list_jobs(self, client_id: str, limit: int) -> list[dict]:
        items = [
            dict(j)
            for j in self.jobs.values()
            if j["client_id"] == client_id and j["status"] != "DELETED"
        ]
        items.sort(key=lambda x: x["created_at"], reverse=True)
        return items[:limit]

    def get_job(self, job_id: str):
        row = self.jobs.get(job_id)
        return dict(row) if row is not None else None

    def mark_deleted(self, job_id: str, client_id: str) -> None:
        row = self.jobs.get(job_id)
        if row and row["client_id"] == client_id:
            row["status"] = "DELETED"
            row["deleted_at"] = datetime.now(timezone.utc)


class TestJobsHistoryAndDelete(unittest.TestCase):
    OWNER_ID = "11111111-2222-4333-8444-555555555555"
    OTHER_ID = "99999999-8888-4777-8666-555555555555"
    JOB_SAVED_ID = "550e8400-e29b-41d4-a716-446655440000"
    JOB_UNSAVED_ID = "660e8400-e29b-41d4-a716-446655440001"
    JOB_EXPIRED_ID = "770e8400-e29b-41d4-a716-446655440002"
    JOB_DELETED_ID = "880e8400-e29b-41d4-a716-446655440003"

    def setUp(self):
        self.client = TestClient(main.app)
        now = datetime.now(timezone.utc)
        self.store = InMemoryJobStore(
            [
                {
                    "job_id": self.JOB_SAVED_ID,
                    "client_id": self.OWNER_ID,
                    "status": "COMPLETED",
                    "file_type": "PDF",
                    "pipeline_mode": "HYBRID_PDF",
                    "page_count": 2,
                    "detected_count": 9,
                    "result_saved_at": now - timedelta(minutes=10),
                    "s3_object_key": f"results/{self.JOB_SAVED_ID}.pdf",
                    "created_at": now - timedelta(minutes=10),
                    "expires_at": now + timedelta(hours=23, minutes=50),
                    "deleted_at": None,
                },
                {
                    "job_id": self.JOB_UNSAVED_ID,
                    "client_id": self.OWNER_ID,
                    "status": "COMPLETED",
                    "file_type": "IMAGE",
                    "pipeline_mode": "IMAGE",
                    "page_count": 1,
                    "detected_count": 4,
                    "result_saved_at": None,
                    "s3_object_key": None,
                    "created_at": now - timedelta(minutes=20),
                    "expires_at": now + timedelta(hours=23, minutes=40),
                    "deleted_at": None,
                },
                {
                    "job_id": self.JOB_EXPIRED_ID,
                    "client_id": self.OWNER_ID,
                    "status": "COMPLETED",
                    "file_type": "PDF",
                    "pipeline_mode": "ELECTRONIC_PDF",
                    "page_count": 1,
                    "detected_count": 2,
                    "result_saved_at": now - timedelta(hours=25),
                    "s3_object_key": f"results/{self.JOB_EXPIRED_ID}.pdf",
                    "created_at": now - timedelta(hours=25),
                    "expires_at": now - timedelta(hours=1),
                    "deleted_at": None,
                },
                {
                    "job_id": self.JOB_DELETED_ID,
                    "client_id": self.OWNER_ID,
                    "status": "DELETED",
                    "file_type": "IMAGE",
                    "pipeline_mode": "IMAGE",
                    "page_count": 1,
                    "detected_count": 3,
                    "result_saved_at": now - timedelta(minutes=5),
                    "s3_object_key": f"results/{self.JOB_DELETED_ID}.png",
                    "created_at": now - timedelta(minutes=5),
                    "expires_at": now + timedelta(hours=23),
                    "deleted_at": now - timedelta(minutes=1),
                },
            ]
        )

    def test_queries_select_mysql_result_saved_at(self):
        for query in (job_history.SQL_LIST_CLIENT_JOBS, job_history.SQL_GET_JOB_BY_ID):
            self.assertRegex(query, r"\bresult_saved_at\b")
            self.assertNotRegex(query, r"\bresult_saved\b")

    def test_list_jobs_excludes_deleted_and_enforces_limit(self):
        """GET /api/v1/jobs가 삭제된 작업을 제외하고 result_saved 및 limit(기본20, 최대50)을 지키는지 확인"""
        with patch.object(job_history, "_db_list_jobs", side_effect=self.store.list_jobs):
            res = self.client.get("/api/v1/jobs", headers={"X-Client-Id": self.OWNER_ID})
            self.assertEqual(res.status_code, 200)
            jobs = res.json()["jobs"]

            returned_ids = [j["job_id"] for j in jobs]
            self.assertNotIn(self.JOB_DELETED_ID, returned_ids)
            self.assertEqual(returned_ids[0], self.JOB_SAVED_ID)
            self.assertTrue(jobs[0]["result_saved"])
            unsaved = next(j for j in jobs if j["job_id"] == self.JOB_UNSAVED_ID)
            self.assertFalse(unsaved["result_saved"])
            self.assertFalse(jobs[0]["is_expired"])

            expired_item = next(j for j in jobs if j["job_id"] == self.JOB_EXPIRED_ID)
            self.assertTrue(expired_item["is_expired"])

            # limit 50 초과 시 FastAPI 쿼리 검증(422) 차단 확인
            res_over = self.client.get("/api/v1/jobs?limit=51", headers={"X-Client-Id": self.OWNER_ID})
            self.assertEqual(res_over.status_code, 422)

    def test_download_result_url_success_with_safe_filename_and_5min_ttl(self):
        """보관된 작업의 Presigned GET URL(5분, masked_{앞8자리}.{ext}) 발급 확인 (#33)"""
        mock_s3 = MagicMock()
        mock_s3.generate_presigned_url.return_value = "https://bucket.s3.us-east-1.amazonaws.com/presigned"

        with (
            patch.dict(os.environ, {"S3_BUCKET": "kusj-dl-18-results"}),
            patch.object(job_history, "_db_get_job", side_effect=self.store.get_job),
            patch.object(job_history, "_get_s3_client", return_value=mock_s3),
        ):
            res = self.client.get(
                f"/api/v1/jobs/{self.JOB_SAVED_ID}/result",
                headers={"X-Client-Id": self.OWNER_ID},
            )

        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["filename"], "masked_550e8400.pdf")
        self.assertEqual(body["expires_in_seconds"], 300)
        self.assertEqual(body["download_url"], "https://bucket.s3.us-east-1.amazonaws.com/presigned")

        mock_s3.generate_presigned_url.assert_called_once_with(
            ClientMethod="get_object",
            Params={
                "Bucket": "kusj-dl-18-results",
                "Key": f"results/{self.JOB_SAVED_ID}.pdf",
                "ResponseContentDisposition": 'attachment; filename="masked_550e8400.pdf"',
            },
            ExpiresIn=300,
        )

    def test_download_result_error_cases_404_and_410(self):
        """타 client_id 404, 미보관 404, 만료·삭제 작업 410 반환 확인 (#33)"""
        with patch.object(job_history, "_db_get_job", side_effect=self.store.get_job):
            # 1) 다른 client_id로 조회 시 404 JOB_NOT_FOUND
            res_other = self.client.get(
                f"/api/v1/jobs/{self.JOB_SAVED_ID}/result",
                headers={"X-Client-Id": self.OTHER_ID},
            )
            self.assertEqual(res_other.status_code, 404)
            self.assertEqual(res_other.json()["error"]["code"], "JOB_NOT_FOUND")

            # 2) 보관하지 않은 작업은 404 RESULT_NOT_FOUND
            res_unsaved = self.client.get(
                f"/api/v1/jobs/{self.JOB_UNSAVED_ID}/result",
                headers={"X-Client-Id": self.OWNER_ID},
            )
            self.assertEqual(res_unsaved.status_code, 404)
            self.assertEqual(res_unsaved.json()["error"]["code"], "RESULT_NOT_FOUND")

            # 3) 만료된 작업은 410 JOB_EXPIRED
            res_expired = self.client.get(
                f"/api/v1/jobs/{self.JOB_EXPIRED_ID}/result",
                headers={"X-Client-Id": self.OWNER_ID},
            )
            self.assertEqual(res_expired.status_code, 410)
            self.assertEqual(res_expired.json()["error"]["code"], "JOB_EXPIRED")

            # 4) 삭제된 작업은 410 JOB_EXPIRED
            res_deleted = self.client.get(
                f"/api/v1/jobs/{self.JOB_DELETED_ID}/result",
                headers={"X-Client-Id": self.OWNER_ID},
            )
            self.assertEqual(res_deleted.status_code, 410)
            self.assertEqual(res_deleted.json()["error"]["code"], "JOB_EXPIRED")

    def test_delete_job_removes_s3_objects_and_subsequent_download_returns_410(self):
        """DELETE /api/v1/jobs/{id} 실행 시 S3 삭제, RDS DELETED 갱신(204), 이후 다운로드 410 확인 (#34)"""
        mock_s3 = MagicMock(spec_set=["delete_object"])
        recorded_key = f"results/{self.JOB_SAVED_ID}/masked.pdf"
        self.store.jobs[self.JOB_SAVED_ID]["s3_object_key"] = recorded_key

        with (
            patch.dict(os.environ, {"S3_BUCKET": "kusj-dl-18-results"}),
            patch.object(job_history, "_db_get_job", side_effect=self.store.get_job),
            patch.object(job_history, "_db_mark_deleted", side_effect=self.store.mark_deleted),
            patch.object(job_history, "_get_s3_client", return_value=mock_s3),
        ):
            # 타 사용자 삭제 시도는 404
            res_other = self.client.delete(
                f"/api/v1/jobs/{self.JOB_SAVED_ID}",
                headers={"X-Client-Id": self.OTHER_ID},
            )
            self.assertEqual(res_other.status_code, 404)
            mock_s3.delete_object.assert_not_called()
            self.assertEqual(self.store.jobs[self.JOB_SAVED_ID]["status"], "COMPLETED")

            # 본인 삭제 요청 -> 204 No Content 및 S3 삭제 확인
            res_del = self.client.delete(
                f"/api/v1/jobs/{self.JOB_SAVED_ID}",
                headers={"X-Client-Id": self.OWNER_ID},
            )
            self.assertEqual(res_del.status_code, 204)
            keys = [f"results/{self.JOB_SAVED_ID}.{ext}" for ext in ("pdf", "png", "jpg", "jpeg")]
            self.assertCountEqual(
                mock_s3.delete_object.call_args_list,
                [call(Bucket="kusj-dl-18-results", Key=key) for key in [recorded_key, *keys]],
            )
            self.assertEqual(self.store.jobs[self.JOB_SAVED_ID]["status"], "DELETED")

            # 삭제 직후 다운로드 URL 재요청 -> 410 JOB_EXPIRED
            res_after = self.client.get(
                f"/api/v1/jobs/{self.JOB_SAVED_ID}/result",
                headers={"X-Client-Id": self.OWNER_ID},
            )
            self.assertEqual(res_after.status_code, 410)
            self.assertEqual(res_after.json()["error"]["code"], "JOB_EXPIRED")


    def test_saved_delete_requires_bucket_even_without_recorded_key(self):
        self.store.jobs[self.JOB_SAVED_ID]["s3_object_key"] = None
        with (
            patch.dict(os.environ, {"S3_BUCKET": ""}),
            patch.object(job_history, "_db_get_job", side_effect=self.store.get_job),
            patch.object(job_history, "_db_mark_deleted") as mark_deleted,
            patch.object(job_history, "_get_s3_client") as get_client,
        ):
            response = self.client.delete(
                f"/api/v1/jobs/{self.JOB_SAVED_ID}", headers={"X-Client-Id": self.OWNER_ID},
            )
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["error"]["code"], "INTERNAL_ERROR")
        get_client.assert_not_called()
        mark_deleted.assert_not_called()

    def test_partial_s3_failure_keeps_job_retryable(self):
        mock_s3 = MagicMock(spec_set=["delete_object"])
        mock_s3.delete_object.side_effect = [
            {},
            ClientError({"Error": {"Code": "AccessDenied"}}, "DeleteObject"),
        ]
        url = f"/api/v1/jobs/{self.JOB_SAVED_ID}"
        headers = {"X-Client-Id": self.OWNER_ID}
        with (
            patch.dict(os.environ, {"S3_BUCKET": "test-results"}),
            patch.object(job_history, "_db_get_job", side_effect=self.store.get_job),
            patch.object(job_history, "_db_mark_deleted", side_effect=self.store.mark_deleted) as mark_deleted,
            patch.object(job_history, "_get_s3_client", return_value=mock_s3),
        ):
            response = self.client.delete(url, headers=headers)
            self.assertEqual(response.status_code, 500)
            self.assertEqual(response.json()["error"]["code"], "INTERNAL_ERROR")
            mark_deleted.assert_not_called()
            mock_s3.delete_object.side_effect = None
            self.assertEqual(self.client.delete(url, headers=headers).status_code, 204)
            mark_deleted.assert_called_once_with(job_id=self.JOB_SAVED_ID, client_id=self.OWNER_ID)


if __name__ == "__main__":
    unittest.main()
