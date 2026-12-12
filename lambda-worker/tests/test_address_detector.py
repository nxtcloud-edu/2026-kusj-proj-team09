"""지역 사전과 송장 문맥으로만 검출되는 구간을 원문 기준으로 검사한다."""

import ner_detector
import pytest
from address_detector import address_spans
from pii_detector import Span, build_document, detect_text


def addresses(text, shipping=False):
    return [text[s.start : s.end] for s in address_spans(text, shipping)]


@pytest.mark.parametrize(
    "place",
    [
        "구로중앙",
        "구 로 중 앙",
        "강남역삼",
        "부산해운대",
        "분당서현",
        "성수영업소",
        "제주애월",
        "강원춘천",
        "경남진주",
        "서울강남구",
        "강남역삼배송센터",
    ],
)
def test_shipping_compound(place):
    assert addresses(place, shipping=True) == [place]
    assert not addresses(place)


@pytest.mark.parametrize(
    "word",
    [
        "고양",
        "신사",
        "중앙",
        "중앙처리장치",
        "참고로 3",
        "강남해운대",
        "상품명 구로중앙",
        "주문번호 101호",
        "미등록지역중앙",
        "7층",
        "101동 302호",
    ],
)
def test_skip_unrelated_lines(word):
    assert not addresses(word, shipping=True)


@pytest.mark.parametrize(
    "line",
    [
        "성수동1가 123–4",
        "서울특별시강남구역삼동123-4 한빛아파트 101동 302호",
        "성남시 분당구 서현동 34-2",
        "강남구 테헤란로 1O3 지하2층",
        "강원특별자치도 춘천시 신북읍 율문리 산 12-1",
        "제주특별자치도 제주시 애월읍 애월리 12",
    ],
)
def test_street_and_lot(line):
    assert addresses(line) == [line]


def test_bounds_and_multiline():
    assert addresses(
        "  집배점： 구 로 중앙  \r\n서울 강남 테헤란로 12\n  예시타워 \n3층 301호\n상품명\n102호"
    ) == ["구 로 중앙", "서울 강남 테헤란로 12", "예시타워", "3층 301호"]


def test_supplement_partial_ner_and_codes(monkeypatch):
    lines = ["택배 운송장", "구로중앙", "4D27–1a", "J-07", "상품명 J-07", "A001_블랙"]
    text, boxes = build_document(
        [
            (line, [[0, y], [90, y], [90, y + 12], [0, y + 12]])
            for y, line in enumerate(lines, 1)
        ]
    )
    start = boxes[1].offset
    monkeypatch.setattr(
        ner_detector,
        "detect_ner",
        lambda _: [Span(start, start + 2, "ADDRESS", "NER", 0.99)],
    )
    assert [(s.type, text[s.start : s.end]) for s in detect_text(text, boxes)] == [
        ("ADDRESS", "구로중앙"),
        ("TRACKING", "4D27–1a"),
        ("TRACKING", "J-07"),
    ]
    monkeypatch.setattr(ner_detector, "detect_ner", lambda _: [])
    assert not detect_text(text.replace("택배 운송장", "상품 안내문"), boxes[1:])


def test_split_address_and_comma():
    lines = ["서울 강남구", "테헤란로 123", "한빛아파트", "101동 302호"]
    assert addresses("\n".join(lines)) == lines
    merged = "서울특별시 강남구 테헤란로 123, 101동 203호"
    assert addresses(merged) == [merged]


def test_address_does_not_swallow_phone(monkeypatch):
    monkeypatch.setattr(ner_detector, "detect_ner", lambda _: [])
    text, boxes = build_document(
        [
            (
                "주소: 서울특별시 강남구 역삼동 1 전화번호: 010-1234-5678",
                [[0, 0], [400, 0], [400, 20], [0, 20]],
            )
        ]
    )
    assert [(s.type, text[s.start : s.end]) for s in detect_text(text, boxes)] == [
        ("ADDRESS", "서울특별시 강남구 역삼동 1"),
        ("PHONE", "010-1234-5678"),
    ]
