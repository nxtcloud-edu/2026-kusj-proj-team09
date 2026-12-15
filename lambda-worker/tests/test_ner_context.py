"""OCR 분할, 한 글자 후보 보호와 BIO 복구를 모델 없이 재현한다."""

import ner_detector
import pytest
from masking import IMAGE_MARGIN, TextLine, compute_regions, document_from_lines
from ner_detector import _decode_bio
from pii_detector import Span, build_document, detect_text


def rect(x, y=0, w=16, h=18):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def name(start, end):
    return Span(start, end, "NAME", "NER", 0.96)


def test_restore_one_weak_location_token():
    tokens = [(0, 2, "B-LC", 0.893), (2, 3, "I-LC", 0.778), (3, 4, "I-LC", 0.874)]
    assert _decode_bio("부천광주", 10, tokens) == [
        Span(10, 14, "ADDRESS", "NER", 0.8483)
    ]
    assert not _decode_bio("부천광주", 0, tokens, threshold=0.99)


@pytest.mark.parametrize(
    "text,tokens",
    [
        (
            "금여정산",
            [
                (0, 1, "B-LC", 0.86),
                (1, 2, "I-LC", 0.75),
                (2, 3, "I-LC", 0.802),
                (3, 4, "I-LC", 0.775),
            ],
        ),
        (
            "은 제법규",
            [(0, 1, "B-PS", 0.845), (2, 4, "I-PS", 0.569), (4, 5, "I-PS", 0.858)],
        ),
        ("포함", [(0, 1, "O", 0.94), (1, 2, "I-PS", 0.99)]),
    ],
)
def test_do_not_restart_orphan_character(text, tokens):
    assert not _decode_bio(text, 0, tokens)


def test_preserve_name_even_when_ocr_joins_label():
    tokens = [
        (0, 2, "O", 0.9),
        (2, 3, "I-PS", 0.54),
        (3, 4, "I-PS", 0.87),
        (4, 6, "I-PS", 0.92),
    ]
    assert _decode_bio("발는분김가상", 0, tokens) == [Span(3, 6, "NAME", "NER", 0.8)]


@pytest.mark.parametrize("value,kind", [("김철수", "NAME"), ("서울", "ADDRESS")])
def test_rebuild_with_original_coordinates(monkeypatch, value, kind):
    lines = [
        TextLine("  " + c + " ", [None, None, rect(i * 17), None], rect(i * 17))
        for i, c in enumerate(value)
    ]
    t, boxes = document_from_lines(lines)
    monkeypatch.setattr(
        ner_detector,
        "detect_ner",
        lambda s: [Span(0, len(value), kind, "NER", 0.95)] if s == value else [],
    )
    spans = detect_text(t, boxes)
    assert spans == [Span(2, len(t) - 1, kind, "NER", 0.95)]
    regions = compute_regions(lines, spans, IMAGE_MARGIN)
    assert len(regions) == len(value)
    for i, r in enumerate(regions):
        assert r["polygon"][0][0] < i * 17 < r["polygon"][1][0]


@pytest.mark.parametrize("other", [rect(54), rect(18, 18), rect(18, h=8), rect(-18)])
def test_no_cross_column_or_row(monkeypatch, other):
    t, b = build_document([("영", rect(0)), ("현", other)])
    monkeypatch.setattr(
        ner_detector, "detect_ner", lambda v: [name(0, 2)] if v == "영현" else []
    )
    assert not detect_text(t, b)


def test_do_not_join_labels(monkeypatch):
    t, b = build_document([("차", rect(0)), ("임", rect(17))])
    monkeypatch.setattr(
        ner_detector,
        "detect_ner",
        lambda s: [name(0, 2)] if s == "차임" else [name(2, 3)],
    )
    assert not detect_text(t, b)


@pytest.mark.parametrize(
    "text,raw,expected",
    [
        ("영어표현", 3, []),
        ("운송약관", 0, []),
        ("성명: 김", 4, ["김"]),
        ("김 씨", 0, ["김"]),
        ("김○○", 0, ["김○○"]),
        ("김*수", 0, ["김*수"]),
        ("택배 운송장\n김", 7, ["김"]),
    ],
)
def test_contextual_protection(monkeypatch, text, raw, expected):
    monkeypatch.setattr(ner_detector, "detect_ner", lambda _: [name(raw, raw + 1)])
    assert [text[s.start : s.end] for s in detect_text(text)] == expected


def test_repeat_and_single_anchor(monkeypatch):
    monkeypatch.setattr(ner_detector, "detect_ner", lambda s: [name(0, 1), name(2, 5)])
    text = "김\n김철수"
    assert [(s.start, s.end, s.confidence) for s in detect_text(text)] == [
        (0, 1, 0.8),
        (2, 5, 0.96),
    ]
    t, b = build_document([("성명", rect(0, w=32)), ("이", rect(38))])
    monkeypatch.setattr(ner_detector, "detect_ner", lambda _: [])
    assert detect_text(t, b) == [Span(3, 4, "NAME", "ANCHOR", 0.8)]
