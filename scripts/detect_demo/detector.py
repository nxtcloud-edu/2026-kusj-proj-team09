"""탐지 호출: `--lambda`(배포된 Lambda)와 `--local`(lambda-worker 핸들러 직접 호출).

요청 형식은 docs/06 2장 `DETECT`와 같다. 파일 바이트와 Base64 문자열은 호출 안의 지역 변수로만 둔다.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKER_DIR = ROOT / "lambda-worker"
FUNCTION_NAME = "kusj-dl-18-detect-worker"
REGION = "us-east-1"
READ_TIMEOUT = 75  # docs/06: Lambda 60초보다 길게
CONNECT_TIMEOUT = 10


def _event(data: bytes, file_type: str) -> dict:
    return {
        "action": "DETECT",
        "job_id": str(uuid.uuid4()),
        "file_type": file_type,
        "file_base64": base64.b64encode(data).decode("ascii"),
    }


class LambdaDetector:
    """배포된 Lambda를 동기 호출한다(`RequestResponse`, 재시도 끔, `read_timeout` 75초)."""

    mode = "lambda"

    def __init__(self, client=None):
        if client is None:
            import boto3
            from botocore.config import Config

            config = Config(
                region_name=REGION,
                read_timeout=READ_TIMEOUT,
                connect_timeout=CONNECT_TIMEOUT,
                retries={"total_max_attempts": 1, "mode": "standard"},
            )
            client = boto3.client("lambda", config=config)
        self._client = client

    @staticmethod
    def available() -> bool:
        """자격 증명을 찾을 수 있는지(네트워크 호출 없이)."""
        return LambdaDetector.credential_problem() is None

    @staticmethod
    def credential_problem() -> str | None:
        """자격 증명을 읽을 수 없는 이유. 문제가 없으면 None."""
        try:
            import boto3
        except ImportError:
            return "boto3가 없습니다. scripts/detect_demo/requirements.txt를 설치하세요."
        try:
            if boto3.Session().get_credentials() is None:
                return "AWS 자격 증명을 찾을 수 없습니다. `aws login` 등으로 설정하세요."
        except Exception as exc:  # noqa: BLE001  예: login 자격 증명에 botocore[crt] 필요
            if type(exc).__name__ == "MissingDependencyException":
                return "`aws login` 자격 증명을 읽으려면 boto3[crt]가 필요합니다(requirements.txt 설치)."
            return f"AWS 자격 증명을 읽지 못했습니다({type(exc).__name__})."
        return None

    def detect(self, data: bytes, file_type: str) -> dict:
        from botocore.exceptions import BotoCoreError, ClientError, ReadTimeoutError

        payload = json.dumps(_event(data, file_type)).encode("ascii")
        try:
            resp = self._client.invoke(
                FunctionName=FUNCTION_NAME, InvocationType="RequestResponse", Payload=payload
            )
        except ReadTimeoutError:
            return {"ok": False, "job_id": None, "error_code": "WORKER_TIMEOUT"}
        except (ClientError, BotoCoreError):
            return {"ok": False, "job_id": None, "error_code": "LAMBDA_UNAVAILABLE"}
        finally:
            del payload
        body = resp["Payload"].read()
        if resp.get("FunctionError"):
            return {"ok": False, "job_id": None, "error_code": "WORKER_ERROR"}
        return json.loads(body)


class LocalDetector:
    """`lambda-worker/lambda_function.lambda_handler`를 같은 프로세스에서 호출한다."""

    mode = "local"

    def __init__(self):
        os.environ.setdefault("MODEL_DIR", str(WORKER_DIR / "models"))
        if str(WORKER_DIR) not in sys.path:
            sys.path.insert(0, str(WORKER_DIR))
        import lambda_function

        self._handler = lambda_function.lambda_handler

    @staticmethod
    def models_present() -> bool:
        base = Path(os.environ.get("MODEL_DIR", str(WORKER_DIR / "models")))
        return (base / "ner" / "model_int8.onnx").is_file()

    def detect(self, data: bytes, file_type: str) -> dict:
        event = _event(data, file_type)
        try:
            return self._handler(event, None)
        finally:
            event.clear()
