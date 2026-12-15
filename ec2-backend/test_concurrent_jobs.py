"""Exercise the actual DETECT wire contract concurrently without network or ML dependencies."""

import asyncio
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import MagicMock, patch
from uuid import UUID

import httpx

import lambda_client
import main
from test_jobs_api import _make_valid_png


class ConcurrentJobs(unittest.IsolatedAsyncioTestCase):
    async def test_sixteen_jobs_through_worker_contract(self):
        count = 16
        barrier = threading.Barrier(count, timeout=15)
        path = Path(__file__).resolve().parents[1] / "lambda-worker" / "lambda_function.py"
        spec = importlib.util.spec_from_file_location("offline_worker", path)
        worker = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, cv2=MagicMock(), numpy=MagicMock()), patch.dict(os.environ, AWS_LAMBDA_FUNCTION_NAME=""):
            spec.loader.exec_module(worker)

        def detect(data):
            width = int.from_bytes(data[16:20], "big")
            barrier.wait()
            return {"pipeline_mode": "IMAGE", "page_count": 1, "detections": [], "text_boxes": [],
                    "pages": [{"page": 1, "mode": "IMAGE", "width": width, "height": 240}]}

        def invoke(*, FunctionName, InvocationType, Payload):
            self.assertEqual((FunctionName, InvocationType), ("offline", "RequestResponse"))
            result = worker.lambda_handler(json.loads(Payload), None)
            return {"Payload": io.BytesIO(json.dumps(result).encode())}

        transport = httpx.ASGITransport(app=main.app)
        with (
            patch.dict(os.environ, LAMBDA_FUNCTION_NAME="offline"),
            patch.object(worker, "_detect_image_file", side_effect=detect),
            patch.object(lambda_client, "create_lambda_client") as create_client,
            patch.object(main, "_try_db_create_job") as create_job,
            patch.object(main, "_try_db_complete_job") as complete_job,
        ):
            create_client.return_value.invoke.side_effect = invoke
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                responses = await asyncio.gather(*(client.post(
                    "/api/v1/jobs", headers={"X-Client-Id": str(UUID(int=i))},
                    files={"file": ("upload", _make_valid_png(width=i), "image/png")},
                ) for i in range(1, count + 1)))

        expected = set()
        for i, response in enumerate(responses, start=1):
            self.assertEqual(response.status_code, 201)
            body = response.json()
            self.assertEqual((body["status"], body["pages"][0]["width"]), ("COMPLETED", i))
            expected.add((body["job_id"], str(UUID(int=i))))
        self.assertEqual(len({job_id for job_id, _ in expected}), count)
        for recorder in (create_job, complete_job):
            self.assertEqual(recorder.call_count, count)
            self.assertEqual({(c.kwargs["job_id"], c.kwargs["client_id"]) for c in recorder.call_args_list}, expected)
