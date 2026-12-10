"""PyTorch 없이 onnxruntime + tokenizers만으로 NER ONNX 모델이 동작하는지 확인한다.

사용법: python scripts/smoke_ner_onnx.py [--model-dir DIR] [--variant int8|fp32]
출력에는 라벨과 문자 구간만 찍고 문장 원문은 찍지 않는다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

DEFAULT_MODEL_DIR = Path(__file__).resolve().parent.parent / "lambda-worker" / "models" / "ner"

# 가상 문장이며 실제 개인정보가 아니다.
SAMPLE_SENTENCES = [
    "홍길동 씨는 서울특별시 강남구에 살고 있습니다.",
    "김가상 대리가 부산 해운대에서 회의를 했다.",
]


def load_ner(model_dir: Path, variant: str = "int8"):
    """토크나이저, 세션, id2label을 읽는다."""
    tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    id2label = {int(k): v for k, v in json.loads((model_dir / "id2label.json").read_text(encoding="utf-8")).items()}
    session = ort.InferenceSession(
        str(model_dir / f"model_{variant}.onnx"), providers=["CPUExecutionProvider"]
    )
    return tokenizer, session, id2label


def extract_entities(text: str, tokenizer, session, id2label) -> list[dict]:
    """BIO 태그를 묶어 `[start, end)` 문자 구간과 태그, 평균 확률을 반환한다."""
    enc = tokenizer.encode(text)
    feed = {
        "input_ids": np.array([enc.ids], dtype=np.int64),
        "attention_mask": np.array([enc.attention_mask], dtype=np.int64),
        "token_type_ids": np.array([enc.type_ids], dtype=np.int64),
    }
    logits = session.run(None, feed)[0][0]
    exp = np.exp(logits - logits.max(-1, keepdims=True))
    probs = exp / exp.sum(-1, keepdims=True)
    pred = probs.argmax(-1)

    entities: list[dict] = []
    current: dict | None = None
    for idx, (start, end) in enumerate(enc.offsets):
        if enc.special_tokens_mask[idx] or start == end:
            continue
        label = id2label[int(pred[idx])]
        score = float(probs[idx, pred[idx]])
        prefix, _, tag = label.partition("-")
        if prefix == "B" or (prefix == "I" and (current is None or current["tag"] != tag)):
            current = {"tag": tag, "start": start, "end": end, "scores": [score]}
            entities.append(current)
        elif prefix == "I":
            current["end"] = end
            current["scores"].append(score)
        else:
            current = None
    return [
        {"tag": e["tag"], "start": e["start"], "end": e["end"], "score": sum(e["scores"]) / len(e["scores"])}
        for e in entities
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--variant", choices=["int8", "fp32"], default="int8")
    args = parser.parse_args()

    tokenizer, session, id2label = load_ner(args.model_dir, args.variant)
    for i, text in enumerate(SAMPLE_SENTENCES, 1):
        for ent in extract_entities(text, tokenizer, session, id2label):
            print(f"문장{i}: {ent['tag']} [{ent['start']}, {ent['end']}) score={ent['score']:.2f}")
    print("torch 로드 여부:", "torch" in sys.modules)
    return 0


if __name__ == "__main__":
    sys.exit(main())
