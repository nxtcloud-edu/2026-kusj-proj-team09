"""NER ONNX 스모크 테스트. 모델 파일이 없으면 skip한다 (모델은 커밋하지 않음)."""

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import smoke_ner_onnx as smoke

MODEL_DIR = smoke.DEFAULT_MODEL_DIR
pytestmark = pytest.mark.skipif(
    not (MODEL_DIR / "model_int8.onnx").exists(), reason="NER 모델 미생성: scripts/export_ner_onnx.py 실행 필요"
)


def _tags(variant: str, text: str):
    tok, sess, id2label = smoke.load_ner(MODEL_DIR, variant)
    return [(e["tag"]) for e in smoke.extract_entities(text, tok, sess, id2label)]


def test_int8_가상문장에서_PS_LC_추출():
    tags = _tags("int8", smoke.SAMPLE_SENTENCES[0])
    assert "PS" in tags
    assert "LC" in tags


def test_int8_fp32_태그_일치():
    for text in smoke.SAMPLE_SENTENCES:
        assert _tags("int8", text) == _tags("fp32", text)


def test_int8_모델_크기_범위():
    size_mb = (MODEL_DIR / "model_int8.onnx").stat().st_size / 1e6
    assert 10 <= size_mb <= 20


def test_torch_없이_동작():
    assert "torch" not in sys.modules
