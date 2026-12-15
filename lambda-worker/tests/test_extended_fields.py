"""선택형 마스킹과 문서 추천. 모델 없이도 합성 박스로 회귀 검사한다."""

import ner_detector
import pytest
from document_fields import recommend
from pii_detector import Span, build_document, detect_text


def cell(text, x, y, w=90):
    return text, [[x, y], [x + w, y], [x + w, y + 15], [x, y + 15]]


def found(monkeypatch, items, entities=()):
    text, boxes = build_document(items)
    monkeypatch.setattr(ner_detector, "detect_ner", lambda _: list(entities))
    return [(s.type, text[s.start : s.end]) for s in detect_text(text, boxes)]


@pytest.mark.parametrize(
    "title,code",
    [
        ("가 족 관 계 증 명 서", "FAMILY"),
        ("자동차운전면허증", "ID"),
        ("택배 운송장", "SHIPPING"),
        ("급여명세서", "FINANCE"),
        ("학생증", "SCHOOL"),
        ("경력증명서", "RESUME"),
        ("진료확인서", "MEDICAL"),
        ("예약확인서", "TRAVEL"),
        ("주택임대차표준계약서", "LEASE"),
        ("기본급 실수령액", "FINANCE"),
        ("근무기관", None),
        ("주소를 알려 주세요", None),
    ],
)
def test_recommendations(title, code):
    assert recommend(title) == code


def test_amount_fragments_and_birth(monkeypatch):
    assert found(
        monkeypatch,
        [cell("기본급 3,200,000원", 0, 0), cell("생년월일 1990.02.03", 0, 22)],
        [Span(4, 5, "QT", "NER", 0.9)],
    ) == [("MONEY", "3,200,000원"), ("BIRTH_DATE", "1990.02.03")]


def test_table_ids_and_adjacent_fields(monkeypatch):
    items = [
        cell("학번", 0, 0),
        cell("학교명", 120, 0),
        cell("20230123", 0, 24),
        cell("가상대학교", 120, 24),
        cell("20230124", 0, 48),
        cell("예시대학교", 120, 48),
    ]
    assert found(monkeypatch, items) == [
        ("MEMBER_ID", "20230123"),
        ("ORGANIZATION", "가상대학교"),
        ("MEMBER_ID", "20230124"),
        ("ORGANIZATION", "예시대학교"),
    ]


def test_normal_numbers_and_dates(monkeypatch):
    assert found(monkeypatch, [cell("택배 무게 15kg 3층 100개 0세", 0, 0)]) == []
    assert found(monkeypatch, [cell("예약 일시: 2026.12.15 14:30", 0, 0)]) == [
        ("SCHEDULE", "2026.12.15 14:30")
    ]


def test_member_and_body(monkeypatch):
    assert found(
        monkeypatch,
        [
            cell("사번", 0, 0),
            cell("A123456", 100, 0),
            cell("나이: 32세 신장: 175cm 체중: 63kg", 0, 40),
        ],
    ) == [
        ("MEMBER_ID", "A123456"),
        ("AGE", "32세"),
        ("BODY_INFO", "175cm"),
        ("BODY_INFO", "63kg"),
    ]


def test_shipping_only(monkeypatch):
    assert found(
        monkeypatch,
        [
            cell("택배 운송장", 0, 0),
            cell("0000–0000–0000", 0, 22),
            cell("김예시/02–123–4567", 0, 44),
        ],
    ) == [("TRACKING", "0000–0000–0000"), ("NAME", "김예시"), ("PHONE", "02–123–4567")]
    assert not found(monkeypatch, [cell("000000000000", 0, 0)])


def test_pdf_overlay_only_in_printed_amount_row(monkeypatch):
    items = [
        cell("보 증 금 금 원정( )", 10, 15, 300),
        cell("100,000,000", 120, 15),
        cell("333,333", 120, 50),
    ]
    assert found(monkeypatch, items) == [("MONEY", "100,000,000")]


def test_ner_context(monkeypatch):
    items = [cell("삼성전자 대리", 0, 0)]
    assert found(
        monkeypatch,
        items,
        [
            Span(0, 4, "ORGANIZATION", "NER", 0.92),
            Span(5, 7, "OCCUPATION", "NER", 0.96),
        ],
    ) == [("ORGANIZATION", "삼성전자"), ("OCCUPATION", "대리")]


def test_affiliation_label_masks_whole_value(monkeypatch):
    value = "고려대학교 세종캠퍼스 과학기술대학 인공지능사이버보안학과"
    assert found(monkeypatch, [cell(f"소속 : {value}", 0, 0, 400)]) == [
        ("ORGANIZATION", value)
    ]


def test_affiliation_does_not_shadow_longer_labels(monkeypatch):
    assert found(monkeypatch, [cell("소속부서: 개발팀", 0, 0)]) == [
        ("OCCUPATION", "개발팀")
    ]


def test_partial_organization_expands_to_whole_word(monkeypatch):
    line = "2026 한국정보보호학회 충청지부 정보보호학술논문발표대회"
    text, _ = build_document([cell(line, 0, 0, 400)])
    spans = [
        Span(text.index("보호학회"), text.index("보호학회") + 4, "ORGANIZATION", "NER", 0.84),
        Span(text.index("지부"), text.index("지부") + 2, "ORGANIZATION", "NER", 0.84),
    ]
    assert found(monkeypatch, [cell(line, 0, 0, 400)], spans) == [
        ("ORGANIZATION", "한국정보보호학회"),
        ("ORGANIZATION", "충청지부"),
    ]


def test_organization_expansion_stops_at_label_colon(monkeypatch):
    line = "주관:고려대학교 확인"
    text, _ = build_document([cell(line, 0, 0, 200)])
    start = text.index("대학교")
    spans = [Span(start, start + 3, "ORGANIZATION", "NER", 0.9)]
    assert ("ORGANIZATION", "고려대학교") in found(
        monkeypatch, [cell(line, 0, 0, 200)], spans
    )

def test_affiliation_word_in_sentence_is_not_a_label(monkeypatch):
    assert found(
        monkeypatch, [cell("참석자는 소속 부서별로 자리를 배정한다.", 0, 0, 400)]
    ) == []