"""3단계 NER 추론·문자 구간 매핑 테스트. 모델이 없으면 skip한다(모델은 커밋하지 않음). 문장은 모두 가상이다."""

import sys
from pathlib import Path

import ner_detector
import pytest
from pii_detector import SOURCE_NER, Span, build_document, detect_text

MODELS = Path(__file__).resolve().parents[1] / "models"
pytestmark = pytest.mark.skipif(
    not (MODELS / "ner" / "model_int8.onnx").exists(),
    reason="NER 모델 미생성: scripts/export_ner_onnx.py 실행 필요",
)


@pytest.fixture(autouse=True)
def _model_dir(monkeypatch):
    monkeypatch.setenv("MODEL_DIR", str(MODELS))


def _found(text, **kw):
    return [(s.type, text[s.start : s.end]) for s in ner_detector.detect_ner(text, **kw)]


def test_메신저_문장에서_이름_탐지():
    text = "안녕하세요, 담당자 이영희입니다."
    assert ("NAME", "이영희") in _found(text)


def test_인명과_지명을_함께_탐지하고_출처는_NER():
    text = "오늘 서울에서 김철수 씨를 만났다"
    spans = ner_detector.detect_ner(text)
    assert [(s.type, text[s.start : s.end]) for s in spans] == [("ADDRESS", "서울"), ("NAME", "김철수")]
    assert all(s.source == SOURCE_NER for s in spans)


def test_구간은_토크나이저_offsets_기준_start_end():
    text = "박지민 대리님 안녕하세요"
    (span,) = ner_detector.detect_ner(text)
    assert (span.start, span.end) == (0, 3)


def test_공백으로_이어진_지명은_하나의_구간():
    text = "서울특별시 강남구에 살고 있습니다."
    assert ("ADDRESS", "서울특별시 강남구") in _found(text)


def test_신뢰도_임계값_0_78_미만은_제외():
    text = "박지민 대리님 안녕하세요"
    assert ner_detector.CONFIDENCE_THRESHOLD == 0.78
    assert all(s.confidence >= 0.78 for s in ner_detector.detect_ner(text))
    assert ner_detector.detect_ner(text, threshold=1.01) == []


def test_여러_줄은_문서_오프셋_기준():
    text = "회의록\n담당자 이영희입니다.\n끝"
    spans = ner_detector.detect_ner(text)
    assert [text[s.start : s.end] for s in spans] == ["이영희"]


def test_긴_줄과_빈_입력():
    assert ner_detector.detect_ner("") == []
    long_line = ("가나다라마바사 " * 100) + "담당자 이영희입니다."
    spans = ner_detector.detect_ner(long_line)  # 512토큰 제한을 넘어도 예외가 없어야 한다
    assert all(0 <= s.start < s.end <= len(long_line) for s in spans)


def test_세션은_전역_캐시이고_PyTorch를_쓰지_않는다():
    ner_detector.detect_ner("김철수 씨")
    first = ner_detector.get_model()
    ner_detector.detect_ner("이영희 씨")
    assert ner_detector.get_model() is first
    assert "torch" not in sys.modules
    # 전역에는 모델 자산만 있다: (tokenizer, session, id2label)
    assert len(first) == 3


def test_1_2단계와_병합_앵커_이름과_NER_이름이_겹치면_하나():
    text, boxes = build_document(
        [
            ("받는분: 김철수", [[0, 0], [100, 0], [100, 20], [0, 20]]),
            ("연락처: 010-1234-5678", [[0, 30], [200, 30], [200, 50], [0, 50]]),
        ]
    )
    spans = detect_text(text, boxes)
    typed = [(s.type, text[s.start : s.end]) for s in spans]
    assert typed == [("NAME", "김철수"), ("PHONE", "010-1234-5678")]
    assert len([s for s in spans if s.type == "NAME"]) == 1


def test_NER_단독_문장도_병합_결과에_포함():
    text = "안녕하세요, 담당자 이영희입니다. 연락처는 010-1234-5678"
    got = {(s.type, text[s.start : s.end], s.source) for s in detect_text(text)}
    assert ("NAME", "이영희", "NER") in got
    assert ("PHONE", "010-1234-5678", "REGEX") in got


def test_문장_1줄_추론시간_측정():
    stats = ner_detector.time_inference("안녕하세요, 담당자 이영희입니다. 연락 부탁드립니다.", runs=20)
    # 기준은 문서(docs/04)의 "문장당 수 ms". 느린 CI에서도 깨지지 않도록 넉넉히 잡는다.
    assert stats["median_ms"] < 100
    assert isinstance(Span(0, 1, "NAME", SOURCE_NER, 0.9), Span)
