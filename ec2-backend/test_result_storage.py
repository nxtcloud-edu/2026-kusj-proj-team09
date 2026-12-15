"""
test_result_storage.py
- 이슈 #52(POST /jobs/{id}/result/upload-url, POST /jobs/{id}/result/complete) 완료 조건 검증 테스트
"""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

import job_history
import main
import result_storage


def _s3_404_error() -> ClientError:
    return ClientError(
        error_response={
            "Error": {"Code": "404", "Message": "Not Found"},
            "ResponseMetadata": {"HTTPStatusCode": 404},
        },
        operation_name="HeadObject",
    )


class InMemoryStorageRepo:
    """#52 보관 완료 이후 #33 GET /jobs의 result_saved: true 반영까지 검증하는 메모리 저장소"""

    def __init__(self, initial_jobs: list[dict]):
        self.jobs: dict[str, dict] = {j["job_id"]: dict(j) for j in initial_jobs}

    def get_job(self, job_id: str):
        row = self.jobs.get(job_id)
        return dict(row) if row is not None else None

    def list_jobs(self, client_id: str, limit: int) -> list[dict]:
        items = [
            dict(j)
            for j in self.jobs.values()
            if j["client_id"] == client_id and j["status"] != "DELETED"
        ]
        items.sort(key=lambda x: x["created_at"], reverse=True)
        return items[:limit]

    def save_result_metadata(self, job_id: str, client_id: str, s3_object_key: str) -> bool:
        row = self.jobs.get(job_id)
        if not row or row["client_id"] != client_id or row.get("result_saved_at") is not None:
            return False
        row["s3_object_key"] = s3_object_key
        row["result_saved_at"] = datetime.now(timezone.utc)
        return True


class TestResultStorageApi(unittest.TestCase):
    OWNER_ID = "11111111-2222-4333-8444-555555555555"
    OTHER_ID = "99999999-8888-4777-8666-555555555555"
    JOB_READY_ID = "550e8400-e29b-41d4-a716-446655440000"
    JOB_SAVED_ID = "660e8400-e29b-41d4-a716-446655440001"
    JOB_EXPIRED_ID = "770e8400-e29b-41d4-a716-446655440002"

    def setUp(self):
        self.client = TestClient(main.app)
        now = datetime.now(timezone.utc)
        self.repo = InMemoryStorageRepo(
            [
                {
                    "job_id": self.JOB_READY_ID,
                    "client_id": self.OWNER_ID,
                    "status": "COMPLETED",
                    "file_type": "PDF",
                    "pipeline_mode": "HYBRID_PDF",
                    "page_count": 2,
                    "detected_count": 5,
                    "s3_object_key": None,
                    "result_saved_at": None,
                    "created_at": now - timedelta(minutes=10),
                    "expires_at": now + timedelta(hours=23, minutes=50),
                    "deleted_at": None,
                },
                {
                    "job_id": self.JOB_SAVED_ID,
                    "client_id": self.OWNER_ID,
                    "status": "COMPLETED",
                    "file_type": "IMAGE",
                    "pipeline_mode": "IMAGE",
                    "page_count": 1,
                    "detected_count": 2,
                    "s3_object_key": f"results/{self.JOB_SAVED_ID}.png",
                    "result_saved_at": now - timedelta(minutes=5),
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
                    "detected_count": 1,
                    "s3_object_key": None,
                    "result_saved_at": None,
                    "created_at": now - timedelta(hours=25),
                    "expires_at": now - timedelta(hours=1),
                    "deleted_at": None,
                },
            ]
        )

    def test_upload_url_issues_presigned_post_with_strict_policy(self):
        """Presigned POST에 key, Content-Type, AES256, content-length-range(1~20MB), 5분 만료가 고정되는지 확인 (#52)"""
        mock_s3 = MagicMock()
        mock_s3.generate_presigned_post.return_value = {
            "url": "https://kusj-dl-18-results.s3.us-east-1.amazonaws.com/",
            "fields": {
                "key": f"results/{self.JOB_READY_ID}.pdf",
                "Content-Type": "application/pdf",
                "x-amz-server-side-encryption": "AES256",
                "policy": "base64-policy",
                "x-amz-signature": "sig",
            },
        }

        with (
            patch.dict(os.environ, {"S3_BUCKET": "kusj-dl-18-results"}),
            patch.object(result_storage, "_db_get_job", side_effect=self.repo.get_job),
            patch.object(result_storage, "_get_s3_client", return_value=mock_s3),
        ):
            res = self.client.post(
                f"/api/v1/jobs/{self.JOB_READY_ID}/result/upload-url",
                headers={"X-Client-Id": self.OWNER_ID},
                json={"content_type": "application/pdf", "size": 2483021},
            )

        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["expires_in_seconds"], 300)
        self.assertEqual(body["upload"]["fields"]["key"], f"results/{self.JOB_READY_ID}.pdf")

        mock_s3.generate_presigned_post.assert_called_once_with(
            Bucket="kusj-dl-18-results",
            Key=f"results/{self.JOB_READY_ID}.pdf",
            Fields={
                "Content-Type": "application/pdf",
                "x-amz-server-side-encryption": "AES256",
            },
            Conditions=[
                {"key": f"results/{self.JOB_READY_ID}.pdf"},
                {"Content-Type": "application/pdf"},
                {"x-amz-server-side-encryption": "AES256"},
                ["content-length-range", 1, 20 * 1024 * 1024],
            ],
            ExpiresIn=300,
        )

    def test_upload_url_rejects_invalid_type_size_and_state(self):
        """허용 외 형식/크기(0B, 20MB 초과) 400, 만료 410, 중복 보관 409, 타 사용자 404 검증 (#52)"""
        with patch.object(result_storage, "_db_get_job", side_effect=self.repo.get_job):
            # 허용되지 않는 MIME
            res_mime = self.client.post(
                f"/api/v1/jobs/{self.JOB_READY_ID}/result/upload-url",
                headers={"X-Client-Id": self.OWNER_ID},
                json={"content_type": "application/zip", "size": 1024},
            )
            self.assertEqual(res_mime.status_code, 400)
            self.assertEqual(res_mime.json()["error"]["code"], "INVALID_RESULT")

            # 20MB 초과 크기
            res_big = self.client.post(
                f"/api/v1/jobs/{self.JOB_READY_ID}/result/upload-url",
                headers={"X-Client-Id": self.OWNER_ID},
                json={"content_type": "application/pdf", "size": 20 * 1024 * 1024 + 1},
            )
            self.assertEqual(res_big.status_code, 400)
            self.assertEqual(res_big.json()["error"]["code"], "INVALID_RESULT")

            # 만료 작업 -> 410 JOB_EXPIRED
            res_exp = self.client.post(
                f"/api/v1/jobs/{self.JOB_EXPIRED_ID}/result/upload-url",
                headers={"X-Client-Id": self.OWNER_ID},
                json={"content_type": "application/pdf", "size": 1024},
            )
            self.assertEqual(res_exp.status_code, 410)
            self.assertEqual(res_exp.json()["error"]["code"], "JOB_EXPIRED")

            # 이미 보관된 작업 -> 409 RESULT_ALREADY_SAVED
            res_dup = self.client.post(
                f"/api/v1/jobs/{self.JOB_SAVED_ID}/result/upload-url",
                headers={"X-Client-Id": self.OWNER_ID},
                json={"content_type": "image/png", "size": 1024},
            )
            self.assertEqual(res_dup.status_code, 409)
            self.assertEqual(res_dup.json()["error"]["code"], "RESULT_ALREADY_SAVED")

            # 다른 사용자 -> 404 JOB_NOT_FOUND
            res_other = self.client.post(
                f"/api/v1/jobs/{self.JOB_READY_ID}/result/upload-url",
                headers={"X-Client-Id": self.OTHER_ID},
                json={"content_type": "application/pdf", "size": 1024},
            )
            self.assertEqual(res_other.status_code, 404)
            self.assertEqual(res_other.json()["error"]["code"], "JOB_NOT_FOUND")

    def test_complete_verifies_head_object_and_updates_get_jobs_result_saved(self):
        """complete 호출 시 HeadObject 검증 후 DB 기록 및 GET /jobs의 result_saved: true 반영 확인 (#52)"""
        mock_s3 = MagicMock()
        mock_s3.head_object.return_value = {
            "ContentLength": 2483021,
            "ContentType": "application/pdf",
            "ServerSideEncryption": "AES256",
        }

        with (
            patch.dict(os.environ, {"S3_BUCKET": "kusj-dl-18-results"}),
            patch.object(result_storage, "_db_get_job", side_effect=self.repo.get_job),
            patch.object(result_storage, "_db_save_result_metadata", side_effect=self.repo.save_result_metadata),
            patch.object(result_storage, "_get_s3_client", return_value=mock_s3),
            patch.object(job_history, "_db_list_jobs", side_effect=self.repo.list_jobs),
        ):
            res_complete = self.client.post(
                f"/api/v1/jobs/{self.JOB_READY_ID}/result/complete",
                headers={"X-Client-Id": self.OWNER_ID},
            )
            self.assertEqual(res_complete.status_code, 200)
            body = res_complete.json()
            self.assertEqual(body["job_id"], self.JOB_READY_ID)
            self.assertTrue(body["result_saved"])
            self.assertTrue(body["expires_at"].endswith("Z"))

            mock_s3.head_object.assert_called_once_with(
                Bucket="kusj-dl-18-results",
                Key=f"results/{self.JOB_READY_ID}.pdf",
            )

            # 보관 완료 후 GET /api/v1/jobs에서 result_saved: true 확인 (#52 완료 조건)
            res_list = self.client.get("/api/v1/jobs", headers={"X-Client-Id": self.OWNER_ID})
            self.assertEqual(res_list.status_code, 200)
            target = next(j for j in res_list.json()["jobs"] if j["job_id"] == self.JOB_READY_ID)
            self.assertTrue(target["result_saved"])

            # 동일 작업에 재호출 시 409 RESULT_ALREADY_SAVED 확인
            res_again = self.client.post(
                f"/api/v1/jobs/{self.JOB_READY_ID}/result/complete",
                headers={"X-Client-Id": self.OWNER_ID},
            )
            self.assertEqual(res_again.status_code, 409)
            self.assertEqual(res_again.json()["error"]["code"], "RESULT_ALREADY_SAVED")

    def test_conditional_update_misses_report_current_job_state(self):
        ready = self.repo.get_job(self.JOB_READY_ID)
        now = datetime.now(timezone.utc)
        for changes, status, code in (
            ({"status": "DELETED"}, 410, "JOB_EXPIRED"),
            ({"deleted_at": now}, 410, "JOB_EXPIRED"),
            ({"expires_at": now}, 410, "JOB_EXPIRED"),
            ({"status": "PROCESSING"}, 400, "INVALID_RESULT"),
            ({"result_saved_at": now}, 409, "RESULT_ALREADY_SAVED"),
            ({"client_id": self.OTHER_ID}, 404, "JOB_NOT_FOUND"),
            (None, 404, "JOB_NOT_FOUND"),
            ({}, 500, "INTERNAL_ERROR"),
        ):
            current = None if changes is None else {**ready, **changes}
            conn = MagicMock()
            cursor = conn.cursor.return_value.__enter__.return_value
            cursor.rowcount = 0
            with (
                self.subTest(changes=changes),
                patch.dict(os.environ, {"S3_BUCKET": "test-results"}),
                patch.object(result_storage, "_db_get_job", side_effect=[ready, current]),
                patch.object(result_storage.db, "get_db", return_value=(connection for connection in [conn])),
                patch.object(result_storage, "_get_s3_client") as s3,
            ):
                s3.return_value.head_object.return_value = {"ContentLength": 1, "ContentType": "application/pdf",
                                                           "ServerSideEncryption": "AES256"}
                res = self.client.post(
                    f"/api/v1/jobs/{self.JOB_READY_ID}/result/complete",
                    headers={"X-Client-Id": self.OWNER_ID},
                )
                self.assertEqual((res.status_code, res.json()["error"]["code"]), (status, code))
                statement, params = cursor.execute.call_args.args
                self.assertEqual(params, (f"results/{self.JOB_READY_ID}.pdf", self.JOB_READY_ID, self.OWNER_ID))
                where = statement.split("WHERE ")[1]
                self.assertEqual(set(where.split("\n  AND ")), {
                    "job_id = %s", "client_id = %s", "status = 'COMPLETED'", "deleted_at IS NULL",
                    "expires_at > CURRENT_TIMESTAMP(6)", "result_saved_at IS NULL",
                })

    def test_complete_requires_confirmed_db_write(self):
        for failure in ("no connection", "unknown rowcount", "commit failed"):
            conn = MagicMock()
            conn.cursor.return_value.__enter__.return_value.rowcount = None if failure == "unknown rowcount" else 1
            with (
                self.subTest(failure=failure),
                patch.dict(os.environ, {"S3_BUCKET": "test-results"}),
                patch.object(result_storage, "_db_get_job", side_effect=self.repo.get_job),
                patch.object(result_storage.db, "get_db", return_value=(connection for connection in [conn])) as get_db,
                patch.object(result_storage, "_get_s3_client") as s3,
            ):
                if failure == "no connection":
                    get_db.side_effect = RuntimeError("database unavailable")
                if failure == "commit failed":
                    conn.commit.side_effect = RuntimeError("commit failed")
                s3.return_value.head_object.return_value = {"ContentLength": 1, "ContentType": "application/pdf",
                                                           "ServerSideEncryption": "AES256"}
                res = self.client.post(
                    f"/api/v1/jobs/{self.JOB_READY_ID}/result/complete",
                    headers={"X-Client-Id": self.OWNER_ID},
                )
                self.assertEqual((res.status_code, res.json()["error"]["code"]), (500, "INTERNAL_ERROR"))

    def test_complete_rejects_policy_mismatch_before_db_save(self):
        with (
            patch.dict(os.environ, {"S3_BUCKET": "test-results"}),
            patch.object(result_storage, "_db_get_job", side_effect=self.repo.get_job),
            patch.object(result_storage, "_get_s3_client") as s3,
            patch.object(result_storage, "_db_save_result_metadata") as save,
        ):
            for mime, encryption in [("image/png", "AES256"), ("", "AES256"), ("application/pdf", "aws:kms")]:
                with self.subTest(mime=mime, encryption=encryption):
                    s3.return_value.head_object.return_value = {
                        "ContentLength": 1, "ContentType": mime, "ServerSideEncryption": encryption,
                    }
                    response = self.client.post(f"/api/v1/jobs/{self.JOB_READY_ID}/result/complete",
                                                headers={"X-Client-Id": self.OWNER_ID})
                    self.assertEqual((response.status_code, response.json()["error"]["code"]), (400, "INVALID_RESULT"))
            save.assert_not_called()

    def test_missing_bucket_configuration(self):
        with (
            patch.dict(os.environ, {"S3_BUCKET": ""}),
            patch.object(result_storage, "_db_get_job", side_effect=self.repo.get_job),
            patch.object(result_storage, "_get_s3_client") as s3,
            patch.object(result_storage, "_db_save_result_metadata") as save,
        ):
            for endpoint in ("upload-url", "complete"):
                with self.subTest(endpoint=endpoint):
                    res = self.client.post(
                        f"/api/v1/jobs/{self.JOB_READY_ID}/result/{endpoint}",
                        headers={"X-Client-Id": self.OWNER_ID},
                        json={"content_type": "application/pdf", "size": 1},
                    )
                    self.assertEqual((res.status_code, res.json()["error"]["code"]), (500, "INTERNAL_ERROR"))
            s3.assert_not_called()
            save.assert_not_called()

    def test_s3_missing_bucket_is_storage_failure(self):
        with (
            patch.dict(os.environ, {"S3_BUCKET": "missing-bucket"}),
            patch.object(result_storage, "_db_get_job", side_effect=self.repo.get_job),
            patch.object(result_storage, "_get_s3_client") as s3,
            patch.object(result_storage, "_db_save_result_metadata") as save,
        ):
            s3.return_value.head_object.side_effect = ClientError(
                {"Error": {"Code": "NoSuchBucket"}, "ResponseMetadata": {"HTTPStatusCode": 404}}, "HeadObject"
            )
            res = self.client.post(
                f"/api/v1/jobs/{self.JOB_READY_ID}/result/complete",
                headers={"X-Client-Id": self.OWNER_ID},
            )
            self.assertEqual((res.status_code, res.json()["error"]["code"]), (500, "INTERNAL_ERROR"))
            save.assert_not_called()

    def test_complete_returns_404_when_s3_object_missing(self):
        """S3에 객체가 없을 때 complete가 404 RESULT_NOT_FOUND를 반환하는지 확인 (#52)"""
        mock_s3 = MagicMock()
        mock_s3.head_object.side_effect = _s3_404_error()

        with (
            patch.dict(os.environ, {"S3_BUCKET": "kusj-dl-18-results"}),
            patch.object(result_storage, "_db_get_job", side_effect=self.repo.get_job),
            patch.object(result_storage, "_get_s3_client", return_value=mock_s3),
        ):
            res = self.client.post(
                f"/api/v1/jobs/{self.JOB_READY_ID}/result/complete",
                headers={"X-Client-Id": self.OWNER_ID},
            )

        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.json()["error"]["code"], "RESULT_NOT_FOUND")

    def test_complete_rejects_oversized_s3_object(self):
        """S3 HeadObject 크기가 20MB를 초과하면 400 INVALID_RESULT 반환 확인 (#52)"""
        mock_s3 = MagicMock()
        mock_s3.head_object.return_value = {
            "ContentLength": 20 * 1024 * 1024 + 50,
            "ContentType": "application/pdf",
        }

        with (
            patch.dict(os.environ, {"S3_BUCKET": "kusj-dl-18-results"}),
            patch.object(result_storage, "_db_get_job", side_effect=self.repo.get_job),
            patch.object(result_storage, "_get_s3_client", return_value=mock_s3),
        ):
            res = self.client.post(
                f"/api/v1/jobs/{self.JOB_READY_ID}/result/complete",
                headers={"X-Client-Id": self.OWNER_ID},
            )

        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["error"]["code"], "INVALID_RESULT")


if __name__ == "__main__":
    unittest.main()
