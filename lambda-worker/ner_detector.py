"""3단계: KoELECTRA NER 추론(ONNX Runtime + tokenizers, PyTorch 불필요)과 문자 구간 매핑.

기관·직업·수량·날짜·시간 후보와 인명 `PS` → `NAME`, 지명 `LC` → `ADDRESS` 구간을 찾는다.
토크나이저가 주는 `offsets`로 원본 문자열의 `[start, end)`를 구하고 1~2단계와 같은 `Span`으로 반환한다.

개인정보 보호: 전역에는 모델 자산(ONNX 세션, 토크나이저, 라벨표)만 캐싱한다.
입력 문장과 추론 결과는 지역 변수로만 다루며 로그를 남기지 않는다.
"""

from __future__ import annotations

import json
import os
import time
from itertools import groupby
from pathlib import Path

import numpy as np
from pii_detector import SOURCE_NER, Span

CONFIDENCE_THRESHOLD = 0.78  # 인명·지명은 BIO 개체 단위로 판정
MAX_CHARS_PER_CHUNK = 200  # 긴 줄은 이 길이로 잘라 512토큰 제한을 넘지 않게 한다
_TAG_TO_TYPE = {
    "PS": "NAME",
    "LC": "ADDRESS",
    "OG": "ORGANIZATION",
    "CV": "OCCUPATION",
    "QT": "QT",
    "DT": "DT",
    "TI": "TI",
}

_MODEL: tuple | None = (
    None  # (tokenizer, ONNX 세션, id2label). 사용자 데이터는 담지 않는다.
)


def model_dir() -> Path:
    """NER 모델 폴더. `MODEL_DIR` 환경변수 아래 `ner/`(기본 `lambda-worker/models`)."""
    return Path(os.environ.get("MODEL_DIR", "lambda-worker/models")) / "ner"


def get_model():
    """토크나이저와 INT8 ONNX 세션을 만든다(최초 1회)."""
    global _MODEL
    if _MODEL is None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        base = model_dir()
        tokenizer = Tokenizer.from_file(str(base / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=512)
        id2label = {
            int(k): v
            for k, v in json.loads(
                (base / "id2label.json").read_text(encoding="utf-8")
            ).items()
        }
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(os.environ.get("ORT_NUM_THREADS", "2"))
        opts.inter_op_num_threads = 1
        session = ort.InferenceSession(
            str(base / "model_int8.onnx"),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        _MODEL = (tokenizer, session, id2label)
    return _MODEL


def _softmax(logits: np.ndarray) -> np.ndarray:
    exp = np.exp(logits - logits.max(-1, keepdims=True))
    return exp / exp.sum(-1, keepdims=True)


def _entities(chunk: str, base: int, threshold: float) -> list[Span]:
    """한 조각(512토큰 이하)을 추론해 개체 후보 구간을 반환한다. `base`는 문서 내 시작 위치."""
    tokenizer, session, id2label = get_model()
    enc = tokenizer.encode(chunk)
    feed = {
        "input_ids": np.array([enc.ids], dtype=np.int64),
        "attention_mask": np.array([enc.attention_mask], dtype=np.int64),
        "token_type_ids": np.array([enc.type_ids], dtype=np.int64),
    }
    probs = _softmax(session.run(None, feed)[0][0])
    pred = probs.argmax(-1)

    tokens = [
        (start, end, id2label[int(pred[i])], float(probs[i, pred[i]]))
        for i, (start, end) in enumerate(enc.offsets)
        if not enc.special_tokens_mask[i] and start != end
    ]
    return _decode_bio(chunk, base, tokens, threshold)


def _supported_runs(parts, contextual, orphan, threshold):
    """근소한 미달 한 곳을 복원하고, 나머지는 근거가 이어지는 구간만 보존한다."""
    if not contextual:
        yield parts
        return
    weak = [p for p in parts if p[2] < threshold]
    if not orphan and (
        not weak
        or (
            len(weak) == 1
            and weak[0][2] >= threshold - 0.1
            and sum(p[2] for p in parts) / len(parts) >= threshold
        )
    ):
        yield parts
        return

    # OCR이 라벨과 값을 붙이면 실제 이름 전체가 I-PS로만 나올 수 있다.
    # 끊어진 I 한 글자는 독립 개체로 만들지 않는다.
    for strong, tokens in groupby(parts, key=lambda p: p[2] >= threshold):
        if strong:
            run = list(tokens)
            if run[-1][1] - run[0][0] >= 2:
                yield run


def _decode_bio(chunk, base, tokens, threshold=CONFIDENCE_THRESHOLD):
    """인명·지명은 B부터 한 개체를 구성한 뒤 판정한다. 고립된 I 한 글자는 시작점이 아니다."""
    entities = []
    current = None
    for start, end, label, score in tokens:
        prefix, _, tag = label.partition("-")
        if tag not in _TAG_TO_TYPE or (tag not in ("PS", "LC") and score < threshold):
            current = None
            continue
        if prefix == "B" or current is None or current["tag"] != tag:
            current = {"tag": tag, "orphan": prefix != "B", "tokens": []}
            entities.append(current)
        current["tokens"].append((start, end, score))

    valid = []
    for ent in entities:
        tag, parts = ent["tag"], ent["tokens"]
        for group in _supported_runs(
            parts, tag in ("PS", "LC"), ent["orphan"], threshold
        ):
            scores = [p[2] for p in group]
            if tag in ("PS", "LC") and (ent["orphan"] or group[0] != parts[0]):
                # 시작 토큰이 불분명한 연속 구간은 마스킹하되 검토 대상으로 표시한다.
                scores = [min(score, max(threshold, 0.8)) for score in scores]
            valid.append(
                {
                    "tag": tag,
                    "start": group[0][0],
                    "end": group[-1][1],
                    "scores": scores,
                }
            )

    # 공백만 사이에 둔 같은 태그(예: "서울특별시 강남구")는 하나로 합친다.
    merged: list[dict] = []
    for ent in valid:
        prev = merged[-1] if merged else None
        if (
            prev
            and prev["tag"] == ent["tag"]
            and not chunk[prev["end"] : ent["start"]].strip()
        ):
            prev["end"] = ent["end"]
            prev["scores"] += ent["scores"]
        else:
            merged.append(ent)

    return [
        Span(
            base + e["start"],
            base + e["end"],
            _TAG_TO_TYPE[e["tag"]],
            SOURCE_NER,
            round(sum(e["scores"]) / len(e["scores"]), 4),
        )
        for e in merged
    ]


def detect_ner(text: str, threshold: float = CONFIDENCE_THRESHOLD) -> list[Span]:
    """3단계: 줄(`\\n`) 단위로 NER을 돌려 문서 텍스트 기준 `[start, end)` 구간을 반환한다."""
    spans: list[Span] = []
    pos = 0
    for line in text.split("\n"):
        for off in range(0, len(line), MAX_CHARS_PER_CHUNK):
            chunk = line[off : off + MAX_CHARS_PER_CHUNK]
            if chunk.strip():
                spans += _entities(chunk, pos + off, threshold)
        pos += len(line) + 1
    return sorted(spans, key=lambda s: (s.start, s.end, s.type))


def time_inference(sentence: str, runs: int = 50, warmup: int = 5) -> dict[str, float]:
    """문장 1줄 추론 시간(ms)을 잰다. 문장 내용은 반환하지 않는다."""
    for _ in range(warmup):
        detect_ner(sentence)
    samples = []
    for _ in range(runs):
        t0 = time.perf_counter()
        detect_ner(sentence)
        samples.append((time.perf_counter() - t0) * 1000)
    samples.sort()
    return {
        "runs": runs,
        "median_ms": samples[len(samples) // 2],
        "p95_ms": samples[int(len(samples) * 0.95) - 1],
        "min_ms": samples[0],
        "max_ms": samples[-1],
    }
