"""NER 문장 1줄 추론 시간 측정. 문장 원문은 출력하지 않는다.

사용법: python scripts/bench_ner.py [--runs 100]
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambda-worker"))
os.environ.setdefault("MODEL_DIR", str(ROOT / "lambda-worker" / "models"))

import ner_detector

# 가상 문장
SENTENCES = {
    "짧은 문장(약 15자)": "박지민 대리님 안녕하세요",
    "메신저 문장(약 30자)": "안녕하세요, 담당자 이영희입니다. 연락 부탁드립니다.",
    "긴 문장(약 100자)": "오늘 서울에서 김철수 씨를 만났고 내일은 부산에서 회의를 한 뒤 대전을 거쳐 세종으로 돌아올 예정입니다. 자세한 일정은 추후 공유하겠습니다.",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=100)
    args = parser.parse_args()

    ner_detector.get_model()
    print(f"ORT_NUM_THREADS={os.environ.get('ORT_NUM_THREADS', '2(기본)')}, runs={args.runs}")
    for name, sentence in SENTENCES.items():
        s = ner_detector.time_inference(sentence, runs=args.runs)
        print(f"{name}: 중앙값 {s['median_ms']:.1f}ms, p95 {s['p95_ms']:.1f}ms, 최소 {s['min_ms']:.1f}ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
