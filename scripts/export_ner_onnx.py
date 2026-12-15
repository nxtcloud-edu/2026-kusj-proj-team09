"""KoELECTRA-small-v3-modu-ner를 ONNX로 변환하고 INT8로 동적 양자화한다.

로컬에서 1회 실행하는 변환 도구이며 Lambda 런타임에는 포함되지 않는다.
PyTorch/Transformers는 이 스크립트 전용 의존성(scripts/requirements-export.txt)이다.

산출물(기본: lambda-worker/models/ner/)
- model_fp32.onnx : 변환 직후 원본
- model_int8.onnx : QUInt8 동적 양자화 결과 (Lambda에서 사용)
- tokenizer.json  : Rust tokenizers 형식
- id2label.json   : 라벨 ID -> 라벨 이름

사용법: python scripts/export_ner_onnx.py [--out-dir DIR] [--model-id ID]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = REPO_ROOT / "lambda-worker" / "models" / "ner"
DEFAULT_MODEL_ID = "Leo97/KoELECTRA-small-v3-modu-ner"
OPSET = 17

# 변환 검증용 가상 문장. 실제 개인정보를 쓰지 않는다.
COMPARE_SENTENCES = [
    "홍길동 씨는 서울특별시 강남구에 살고 있습니다.",
    "김가상 대리가 부산 해운대에서 회의를 했다.",
    "내일 세종시 조치원읍으로 이순신 과장님이 출장 갑니다.",
    "오늘 점심은 구내식당에서 먹었다.",
]


def export_onnx(model_id: str, out_dir: Path) -> Path:
    """HuggingFace 모델을 fp32 ONNX로 변환하고 tokenizer.json, id2label.json을 저장한다."""
    import torch
    from transformers import AutoModelForTokenClassification, AutoTokenizer

    out_dir.mkdir(parents=True, exist_ok=True)
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    model = AutoModelForTokenClassification.from_pretrained(model_id)
    model.eval()

    tokenizer.backend_tokenizer.save(str(out_dir / "tokenizer.json"))
    id2label = {str(i): label for i, label in model.config.id2label.items()}
    (out_dir / "id2label.json").write_text(
        json.dumps(id2label, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    sample = tokenizer("변환용 예시 문장입니다.", return_tensors="pt")
    input_names = ["input_ids", "attention_mask", "token_type_ids"]
    inputs = tuple(sample[name] for name in input_names)
    fp32_path = out_dir / "model_fp32.onnx"
    torch.onnx.export(
        model,
        inputs,
        str(fp32_path),
        input_names=input_names,
        output_names=["logits"],
        dynamic_axes={
            **{name: {0: "batch", 1: "sequence"} for name in input_names},
            "logits": {0: "batch", 1: "sequence"},
        },
        opset_version=OPSET,
        dynamo=False,
    )
    return fp32_path


def quantize_int8(fp32_path: Path, int8_path: Path) -> None:
    """QUInt8 동적 양자화."""
    from onnxruntime.quantization import QuantType, quantize_dynamic

    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(int8_path),
        weight_type=QuantType.QUInt8,
    )


def compare_models(out_dir: Path) -> dict:
    """fp32와 INT8의 토큰별 예측 일치율을 계산한다. 문장 원문은 출력하지 않는다."""
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(str(out_dir / "tokenizer.json"))
    sessions = {
        name: ort.InferenceSession(str(out_dir / f"model_{name}.onnx"), providers=["CPUExecutionProvider"])
        for name in ("fp32", "int8")
    }
    total = same = 0
    max_diff = 0.0
    for text in COMPARE_SENTENCES:
        enc = tok.encode(text)
        feed = {
            "input_ids": np.array([enc.ids], dtype=np.int64),
            "attention_mask": np.array([enc.attention_mask], dtype=np.int64),
            "token_type_ids": np.array([enc.type_ids], dtype=np.int64),
        }
        fp32 = sessions["fp32"].run(None, feed)[0][0]
        int8 = sessions["int8"].run(None, feed)[0][0]
        total += fp32.shape[0]
        same += int((fp32.argmax(-1) == int8.argmax(-1)).sum())
        max_diff = max(max_diff, float(np.abs(fp32 - int8).max()))
    return {"tokens": total, "same": same, "agreement": same / total, "max_logit_diff": max_diff}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--model-id", default=DEFAULT_MODEL_ID)
    args = parser.parse_args()

    fp32_path = export_onnx(args.model_id, args.out_dir)
    int8_path = args.out_dir / "model_int8.onnx"
    quantize_int8(fp32_path, int8_path)

    result = compare_models(args.out_dir)
    print(f"fp32 크기: {fp32_path.stat().st_size / 1e6:.1f} MB")
    print(f"int8 크기: {int8_path.stat().st_size / 1e6:.1f} MB")
    print(
        f"토큰 예측 일치: {result['same']}/{result['tokens']} "
        f"({result['agreement']:.1%}), 최대 logit 차이 {result['max_logit_diff']:.3f}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
