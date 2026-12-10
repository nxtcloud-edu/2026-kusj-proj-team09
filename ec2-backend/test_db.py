import unittest
from unittest.mock import MagicMock
import db


class TestDbQueries(unittest.TestCase):
    def setUp(self):
        self.mock_conn = MagicMock()
        self.mock_cursor = MagicMock()
        self.mock_conn.cursor.return_value.__enter__.return_value = self.mock_cursor

    def test_create_job(self):
        self.mock_cursor.fetchone.return_value = {"job_id": "j1", "status": "PROCESSING"}
        result = db.create_job(self.mock_conn, "j1", "c1", "IMAGE")
        self.assertEqual(result["status"], "PROCESSING")
        self.mock_cursor.execute.assert_called_once()

    def test_update_job_completed(self):
        self.mock_cursor.fetchone.return_value = {"job_id": "j1", "status": "COMPLETED"}
        result = db.update_job_completed(
            self.mock_conn, "j1", "IMAGE", 1, 2, {"PHONE": 2}
        )
        self.assertEqual(result["status"], "COMPLETED")

    def test_update_job_failed(self):
        self.mock_cursor.fetchone.return_value = {"job_id": "j1", "status": "FAILED"}
        result = db.update_job_failed(self.mock_conn, "j1", "LAMBDA_TIMEOUT")
        self.assertEqual(result["status"], "FAILED")

    def test_get_and_list_jobs(self):
        self.mock_cursor.fetchone.return_value = {"job_id": "j1", "is_expired": False}
        self.mock_cursor.fetchall.return_value = [{"job_id": "j1"}]

        job = db.get_job(self.mock_conn, "j1", "c1")
        jobs = db.list_jobs(self.mock_conn, "c1", limit=10)

        self.assertFalse(job["is_expired"])
        self.assertEqual(len(jobs), 1)

    def test_mark_result_saved_and_soft_delete(self):
        self.mock_cursor.fetchone.return_value = {"job_id": "j1", "s3_object_key": "results/j1.png"}
        saved = db.mark_result_saved(self.mock_conn, "j1", "c1", "results/j1.png")
        self.assertEqual(saved["s3_object_key"], "results/j1.png")

        self.mock_cursor.fetchone.return_value = {"job_id": "j1", "status": "DELETED"}
        deleted = db.soft_delete_job(self.mock_conn, "j1", "c1")
        self.assertEqual(deleted["status"], "DELETED")


if __name__ == "__main__":
    unittest.main()