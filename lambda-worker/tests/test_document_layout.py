"""실제 문서 원문 없이 OCR 분할·병합 오류를 재현한다."""

from collections import Counter

import ner_detector
from certificate import certificate_regions
from pii_detector import Span, build_document, detect_text


def box(text, x, y, width):
    return text, [[x, y], [x + width, y], [x + width, y + 10], [x, y + 10]]


def test_license_address_continuation_and_seal(monkeypatch):
    text, boxes = build_document(
        [
            box("자동차운전면허증", 20, 0, 100),
            box("12-34-567890-12", 20, 12, 90),
            box("부산광역시 동구 가상로12", 20, 24, 140),
            box("(가상동 3)", 22, 36, 65),
            box("적성검사", 20, 48, 40),
            box("A2C3D4", 160, 60, 50),
            box("부산광역", 160, 72, 50),
            box("301호", 20, 90, 30),
        ]
    )
    monkeypatch.setattr(
        ner_detector,
        "detect_ner",
        lambda _: [
            Span(b.offset, b.offset + 2, "ADDRESS", "NER", 0.99)
            for b in (boxes[2], boxes[6])
        ],
    )
    spans = detect_text(text, boxes)
    assert [(s.type, text[s.start : s.end]) for s in spans] == [
        ("LICENSE", boxes[1].text),
        ("ADDRESS", boxes[2].text),
        ("ADDRESS", boxes[3].text),
        ("LICENSE", boxes[5].text),
    ]


def test_no_license_context(monkeypatch):
    monkeypatch.setattr(ner_detector, "detect_ner", lambda _: [])
    text, boxes = build_document(
        [box("12-34-567890-12", 0, 0, 90), box("A2C3D4", 0, 12, 50)]
    )
    assert [s.type for s in detect_text(text, boxes)] == ["ACCOUNT"]


def test_certificate_merged_missing_and_misread_cells():
    items = [box("가족관계중명서", 40, 0, 100), box("가상시 테스트동123", 35, 12, 120)]
    for y in (40, 55):
        items.extend(
            [
                box("()", 20, y, 40),
                box("1990년1월1일", 60, y, 50),
                box("900101-123456", 110, y, 45),
            ]
        )
    items.append(box("김가상1991년1월1일910101-1234567", 20, 70, 135))
    _, boxes = build_document(items)
    old = [{"type": "ACCOUNT", "polygon": boxes[4].polygon}]
    regions = certificate_regions(boxes, old, (160, 80))
    assert Counter(r["type"] for r in regions) == {
        "NAME": 3,
        "RRN": 3,
        "BIRTH_DATE": 3,
        "ADDRESS": 1,
    }
    for r in regions:
        if r["type"] == "RRN":
            assert 110 < r["parts"]["back"][0][0] < 133
            assert r["parts"]["back"][2] == r["polygon"][2]
    assert certificate_regions(boxes[1:], old, (160, 80)) == old


def test_all_names_merged_with_birth_dates():
    from masking import TextLine, document_from_lines

    lines = [TextLine("가족관계증명서", [None] * 7, box("", 40, 0, 90)[1])]
    for y in (20, 35):
        text = "김예시 1990년01월01일"
        chars = [None] * len(text)
        chars[text.index("1990")] = box("", 60, y, 5)[1]
        lines.append(TextLine(text, chars, box("", 20, y, 86)[1]))
        lines.append(TextLine("900101-123456", [None] * 13, box("", 110, y, 45)[1]))
    _, boxes = document_from_lines(lines)
    regions = certificate_regions(boxes, [], (160, 60), lines)
    assert Counter(r["type"] for r in regions) == {"NAME": 2, "BIRTH_DATE": 2, "RRN": 2}
    assert all(
        58 < r["polygon"][0][0] <= 60 for r in regions if r["type"] == "BIRTH_DATE"
    )
    assert all("back" in r["parts"] for r in regions if r["type"] == "RRN")
    for line in lines:
        line.chars[:] = [None] * len(line.text)
    assert certificate_regions(boxes, [], (160, 60), lines) == []


def test_column_headers_are_not_names():
    from pii_detector import detect_anchor

    _, boxes = build_document([box("성명", 20, 10, 20), box("출생 연월일", 60, 10, 40)])
    assert detect_anchor(boxes) == []
