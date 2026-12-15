"""배포된 탐지 Lambda의 Cold/Warm 처리 시간과 메모리를 측정한다(#26).

가상 데이터(코드로 생성하거나 #41 데이터셋)만 보내고, 응답은 유형별 개수만 출력한다.
Cold Start는 환경변수 `BENCH_NONCE`를 바꿔 새 실행 환경을 만들어 얻는다(함수 설정만 바뀌고 코드는 그대로).
`--log-type Tail`의 `REPORT` 줄에서 Duration, Init Duration, Max Memory Used를 읽고,
로그 Tail에 개인정보 형태 문자열이 있는지 검사한다.

사용법: python scripts/bench_lambda.py [--cases image,pdf_electronic,pdf_scanned10,pdf_hybrid,payload4mb] [--warm 3]
AWS CLI 자격 증명이 필요하다. 함수는 `kusj-dl-18-detect-worker`(us-east-1)만 쓴다.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import cv2
import numpy as np
import pymupdf

ROOT = Path(__file__).resolve().parent.parent
DATASET = ROOT / "tests" / "dataset" / "files"
FUNCTION = "kusj-dl-18-detect-worker"
REGION = "us-east-1"
JOB_ID = "550e8400-e29b-41d4-a716-446655440000"

# 로그에 있으면 안 되는 형태. 데이터셋의 가상 이름·번호 문자열도 함께 검사한다.
PII_PATTERNS = [
    re.compile(r"\d{2,3}-\d{3,4}-\d{4}"),
    re.compile(r"\d{6}-?[1-8]\d{6}"),
    re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}"),
    re.compile(r"\b(?:\d{4}[- ]?){3}\d{4}\b"),
    re.compile(r"김가상|이테스트|홍테스트|서울특별시|test\.user|010-0000"),
    re.compile(r"[A-Za-z0-9+/]{200,}={0,2}"),  # 긴 Base64
]


def aws(*args: str, check: bool = True) -> str:
    result = subprocess.run(
        ["aws", *args, "--region", REGION], check=False, capture_output=True, text=True, encoding="utf-8"
    )
    if check and result.returncode != 0:
        raise SystemExit(f"aws 실패: {result.stderr.strip()[:300]}")
    return result.stdout.strip()


def png_bytes(name: str) -> bytes:
    return (DATASET / name).read_bytes()


def electronic_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for i, line in enumerate(
        ["Sample electronic document", "Phone: 010-0000-1234", "Mail: sample.user@example.com", "Card: 4111-1111-1111-1111"]
    ):
        page.insert_text((72, 100 + i * 30), line, fontsize=14, fontname="helv")
    data = doc.tobytes()
    doc.close()
    return data


def scanned_pdf(pages: int) -> bytes:
    """송장 이미지를 페이지마다 넣은 스캔형 PDF(텍스트 레이어 없음)."""
    doc = pymupdf.open()
    image = png_bytes("01_shipping_label.png")
    for _ in range(pages):
        page = doc.new_page(width=595, height=842)
        page.insert_image(pymupdf.Rect(30, 60, 565, 440), stream=image)
    data = doc.tobytes(deflate=True)
    doc.close()
    return data


def payload_4mb_image() -> bytes:
    """4MB에 가까운 JPEG. 송장 이미지를 크게 키우고 잡음을 섞어 파일 크기를 맞춘다."""
    img = cv2.imdecode(np.frombuffer(png_bytes("01_shipping_label.png"), np.uint8), cv2.IMREAD_COLOR)
    img = cv2.resize(img, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
    rng = np.random.default_rng(7)
    for quality, amp in ((95, 14), (95, 20), (97, 22), (98, 24)):
        noisy = np.clip(img.astype(np.int16) + rng.integers(-amp, amp, img.shape, dtype=np.int16), 0, 255).astype(np.uint8)
        ok, buf = cv2.imencode(".jpg", noisy, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if ok and len(buf) >= 3_800_000:
            return buf.tobytes()
    return buf.tobytes()


def scan_page_image() -> bytes:
    """스캔 PDF 한 쪽을 200 DPI로 래스터한 PNG. PDF 라이브러리 없는 빌드에서 스캔 쪽당 비용을 재는 대용품."""
    with pymupdf.open(stream=scanned_pdf(1), filetype="pdf") as doc:
        return doc[0].get_pixmap(dpi=200, alpha=False).tobytes("png")


def encrypted_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 50), "Encrypted sample")
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw-0000", owner_pw="pw-0000")
    doc.close()
    return data


def pages_pdf(count: int) -> bytes:
    doc = pymupdf.open()
    for i in range(count):
        doc.new_page().insert_text((50, 50), f"Sample page {i + 1}")
    data = doc.tobytes()
    doc.close()
    return data


CASES = {
    "image": lambda: ("IMAGE", png_bytes("01_shipping_label.png")),
    "scan_page_proxy": lambda: ("IMAGE", scan_page_image()),
    "pdf_scanned1": lambda: ("PDF", scanned_pdf(1)),
    "pdf_encrypted": lambda: ("PDF", encrypted_pdf()),
    "pdf_11pages": lambda: ("PDF", pages_pdf(11)),
    "pdf_electronic": lambda: ("PDF", electronic_pdf()),
    "pdf_scanned10": lambda: ("PDF", scanned_pdf(10)),
    "pdf_hybrid": lambda: ("PDF", (DATASET / "05_hybrid_doc.pdf").read_bytes()),
    "payload4mb": lambda: ("IMAGE", payload_4mb_image()),
}

REPORT = re.compile(
    r"Duration: ([\d.]+) ms.*?Billed Duration: (\d+) ms.*?Memory Size: (\d+) MB.*?Max Memory Used: (\d+) MB(?:.*?Init Duration: ([\d.]+) ms)?"
)


def force_cold_start() -> None:
    """환경변수를 바꿔 새 실행 환경을 만든다. 기존 환경변수는 유지한다."""
    env = json.loads(aws("lambda", "get-function-configuration", "--function-name", FUNCTION, "--query", "Environment.Variables", "--output", "json"))
    env["BENCH_NONCE"] = uuid.uuid4().hex[:8]
    aws("lambda", "update-function-configuration", "--function-name", FUNCTION, "--environment", json.dumps({"Variables": env}), "--output", "text", "--query", "LastUpdateStatus")
    aws("lambda", "wait", "function-updated", "--function-name", FUNCTION)


def restore_env() -> None:
    """측정용 `BENCH_NONCE`를 지워 환경변수를 원래대로 돌린다."""
    env = json.loads(aws("lambda", "get-function-configuration", "--function-name", FUNCTION, "--query", "Environment.Variables", "--output", "json"))
    if env.pop("BENCH_NONCE", None) is None:
        return
    aws("lambda", "update-function-configuration", "--function-name", FUNCTION, "--environment", json.dumps({"Variables": env}), "--output", "text", "--query", "LastUpdateStatus")
    aws("lambda", "wait", "function-updated", "--function-name", FUNCTION)


def invoke(payload_path: Path, tmp: Path) -> dict:
    out = tmp / "response.json"
    t0 = time.perf_counter()
    meta = json.loads(
        aws(
            "lambda", "invoke", "--function-name", FUNCTION, "--payload", f"fileb://{payload_path}",
            "--cli-read-timeout", "120", "--log-type", "Tail", "--output", "json", str(out),
        )
    )
    wall = (time.perf_counter() - t0) * 1000
    log = base64.b64decode(meta.get("LogResult", "")).decode("utf-8", "replace")
    response = json.loads(out.read_text(encoding="utf-8")) if out.stat().st_size else {}
    m = REPORT.search(log)
    leaks = [
        {"pattern": i, "shape": re.sub(r"[0-9]", "#", re.sub(r"[A-Za-z가-힣]", "a", m.group()))[:40]}
        for i, p in enumerate(PII_PATTERNS)
        for m in p.finditer(log)
    ]
    summary = {
        "status": meta.get("StatusCode"),
        "function_error": meta.get("FunctionError"),
        "ok": response.get("ok"),
        "error_code": response.get("error_code"),
        "by_type": (response.get("summary") or {}).get("by_type"),
        "text_boxes": len(response.get("text_boxes", [])),
        "wall_ms": round(wall),
        "response_bytes": out.stat().st_size,
        "duration_ms": float(m.group(1)) if m else None,
        "billed_ms": int(m.group(2)) if m else None,
        "memory_size_mb": int(m.group(3)) if m else None,
        "max_memory_mb": int(m.group(4)) if m else None,
        "init_ms": float(m.group(5)) if m and m.group(5) else None,
        "log_pii_hits": leaks,
        "log_lines": len(log.splitlines()),
    }
    out.unlink()
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default=",".join(CASES))
    parser.add_argument("--warm", type=int, default=3, help="Cold 뒤에 이어서 호출할 Warm 횟수")
    parser.add_argument("--out", type=Path, help="결과 JSON 저장 경로")
    args = parser.parse_args()

    results = []
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for name in args.cases.split(","):
            file_type, data = CASES[name]()
            payload = tmp / "payload.json"
            event = {"action": "DETECT", "job_id": JOB_ID, "file_type": file_type, "file_base64": base64.b64encode(data).decode()}
            payload.write_text(json.dumps(event), encoding="utf-8")
            print(f"[{name}] 파일 {len(data):,}B, 페이로드 {payload.stat().st_size:,}B", flush=True)
            del event
            force_cold_start()
            for i in range(1 + args.warm):
                kind = "cold" if i == 0 else "warm"
                r = {"case": name, "kind": kind, "file_bytes": len(data), **invoke(payload, tmp)}
                results.append(r)
                print(
                    f"  {kind}: duration={r['duration_ms']}ms init={r['init_ms']}ms maxmem={r['max_memory_mb']}MB "
                    f"wall={r['wall_ms']}ms ok={r['ok']} err={r['error_code'] or r['function_error']} "
                    f"pii_hits={r['log_pii_hits']}",
                    flush=True,
                )
            payload.unlink()
    restore_env()
    if args.out:
        args.out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if all(r["status"] == 200 for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
