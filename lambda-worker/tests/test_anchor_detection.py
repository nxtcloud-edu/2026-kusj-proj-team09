"""2단계 앵커 키워드 공간 탐색과 단계 병합 테스트. 모든 값은 가상 데이터다."""

import math

from pii_detector import (
    SOURCE_ANCHOR,
    SOURCE_NER,
    SOURCE_REGEX,
    Span,
    build_document,
    detect_anchor,
    detect_regex,
    merge_spans,
)


def rect(x0, y0, x1, y1, angle_deg=0.0, origin=(0.0, 0.0)):
    """4점 다각형(좌상단부터 시계 방향). `origin` 기준으로 회전할 수 있다."""
    pts = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    if angle_deg:
        a = math.radians(angle_deg)
        ox, oy = origin
        pts = [
            [ox + (x - ox) * math.cos(a) - (y - oy) * math.sin(a),
             oy + (x - ox) * math.sin(a) + (y - oy) * math.cos(a)]
            for x, y in pts
        ]
    return pts


def found(items):
    """문서 텍스트에서 (유형, 값)으로 바꿔 비교하기 쉽게 만든다."""
    text, boxes = build_document(items)
    return [(s.type, text[s.start : s.end]) for s in detect_anchor(boxes)], text


def test_같은_박스_콜론_뒤_값():
    result, _ = found([
        ("받는분: 김가상", rect(10, 10, 200, 30)),
        ("주소 : 서울특별시 가상구 테스트로 1", rect(10, 40, 400, 60)),
        ("연락처：010-0000-0000", rect(10, 70, 300, 90)),
    ])
    assert result == [
        ("NAME", "김가상"),
        ("ADDRESS", "서울특별시 가상구 테스트로 1"),
        ("PHONE", "010-0000-0000"),
    ]


def test_공백만_있는_라벨_값():
    result, _ = found([("성명 김가상", rect(0, 0, 100, 20))])
    assert result == [("NAME", "김가상")]


def test_다른_박스_오른쪽_값():
    result, _ = found([
        ("받는분", rect(10, 10, 80, 30)),
        ("김가상", rect(100, 11, 170, 31)),
        ("주소", rect(10, 50, 80, 70)),
        ("부산광역시 가상구 예시로 22", rect(100, 51, 420, 71)),
    ])
    assert result == [("NAME", "김가상"), ("ADDRESS", "부산광역시 가상구 예시로 22")]


def test_Y중심_차이가_0_6배_높이_이내일_때만_값으로_본다():
    # 라벨 높이 20 → 허용 12. 라벨 중심 y=20.
    ok, _ = found([("성명", rect(0, 10, 60, 30)), ("김가상", rect(80, 21, 140, 41))])  # 차 11
    assert ok == [("NAME", "김가상")]
    far, _ = found([("성명", rect(0, 10, 60, 30)), ("김가상", rect(80, 24, 140, 44))])  # 차 14
    assert far == []


def test_오른쪽에서_가장_가까운_박스를_고른다():
    result, _ = found([
        ("성명", rect(0, 0, 50, 20)),
        ("홍가상", rect(300, 0, 360, 20)),
        ("김가상", rect(70, 0, 130, 20)),
        ("이가상", rect(150, 0, 210, 20)),
    ])
    assert result == [("NAME", "김가상")]


def test_왼쪽_박스는_값이_아니다():
    result, _ = found([("김가상", rect(0, 0, 60, 20)), ("성명", rect(100, 0, 150, 20))])
    assert result == []


def test_기울어진_송장():
    """전체가 5도 기울어도 라벨 옆 값을 찾는다."""
    origin = (0.0, 0.0)
    result, _ = found([
        ("받는분", rect(20, 100, 100, 124, 5, origin)),
        ("김가상", rect(120, 100, 200, 124, 5, origin)),
        ("연락처", rect(20, 140, 100, 164, 5, origin)),
        ("010-1234-5678", rect(120, 140, 300, 164, 5, origin)),
    ])
    assert result == [("NAME", "김가상"), ("PHONE", "010-1234-5678")]


def test_표_형태_라벨_행과_값_행():
    """라벨과 값이 같은 행에 있고 옆 칸에 다른 라벨이 이어지는 표."""
    result, _ = found([
        ("성명", rect(0, 0, 60, 20)),
        ("김가상", rect(60, 0, 140, 20)),
        ("계좌번호", rect(140, 0, 220, 20)),
        ("110-123-456789", rect(220, 0, 360, 20)),
        ("성명", rect(0, 30, 60, 50)),
        ("계좌번호", rect(140, 30, 220, 50)),
        ("110-123-456789", rect(220, 30, 360, 50)),
    ])
    # 두 번째 행의 `성명`은 오른쪽 값이 라벨(`계좌번호`)이라 값이 없다.
    assert result == [("NAME", "김가상"), ("ACCOUNT", "110-123-456789"), ("ACCOUNT", "110-123-456789")]


def test_라벨_뒤_엉뚱한_값은_버린다():
    result, _ = found([
        ("성명", rect(0, 0, 50, 20)),
        ("전화번호: 없음", rect(0, 30, 200, 50)),
        ("계좌번호: 123", rect(0, 60, 200, 80)),
    ])
    assert ("PHONE", "없음") not in result
    assert all(t != "ACCOUNT" for t, _ in result)


def test_키워드로_시작하는_일반_단어는_앵커가_아니다():
    result, _ = found([
        ("주소록 열기", rect(0, 0, 100, 20)),
        ("이름표 달기", rect(0, 30, 100, 50)),
        ("전화기 판매", rect(0, 60, 100, 80)),
    ])
    assert result == []


def test_띄어쓰기_변형과_영문_라벨():
    result, _ = found([
        ("받는 분 : 박가상", rect(0, 0, 200, 20)),
        ("TEL: 02-123-4567", rect(0, 30, 200, 50)),
    ])
    assert result == [("NAME", "박가상"), ("PHONE", "02-123-4567")]


def test_구간은_문서_텍스트_기준이고_출처는_ANCHOR():
    text, boxes = build_document([
        ("서문", rect(0, 0, 40, 20)),
        ("성명: 김가상", rect(0, 30, 120, 50)),
    ])
    (span,) = detect_anchor(boxes)
    assert text[span.start : span.end] == "김가상"
    assert span.source == SOURCE_ANCHOR and span.type == "NAME"


# --- 병합 ------------------------------------------------------------------------


def test_정규식_ACCOUNT와_앵커_ACCOUNT는_하나로_합쳐진다():
    text, boxes = build_document([
        ("계좌번호", rect(0, 0, 80, 20)),
        ("110-123-456789", rect(100, 0, 260, 20)),
    ])
    regex = detect_regex(text)
    assert [s.type for s in regex] == ["ACCOUNT"] and regex[0].confidence == 0.5
    merged = merge_spans(regex, detect_anchor(boxes))
    assert len(merged) == 1
    assert (merged[0].type, merged[0].source) == ("ACCOUNT", SOURCE_ANCHOR)
    assert text[merged[0].start : merged[0].end] == "110-123-456789"


def test_같은_유형이_겹치면_합집합():
    a = Span(0, 5, "NAME", SOURCE_NER, 0.8)
    b = Span(3, 9, "NAME", SOURCE_ANCHOR, 0.8)
    (m,) = merge_spans([a], [b])
    assert (m.start, m.end, m.type) == (0, 9, "NAME")
    assert m.source == SOURCE_ANCHOR  # 동률이면 우선순위(REGEX > ANCHOR > NER)


def test_다른_유형이_겹치면_신뢰도_높은_쪽만_남긴다():
    phone = Span(0, 13, "PHONE", SOURCE_REGEX, 0.9)
    name = Span(2, 6, "NAME", SOURCE_NER, 0.8)
    assert merge_spans([phone], [name]) == [phone]


def test_겹치지_않으면_모두_유지하고_RRN_parts는_보존된다():
    rrn = Span(0, 14, "RRN", SOURCE_REGEX, 0.95, {"back": (7, 14)})
    name = Span(20, 23, "NAME", SOURCE_NER, 0.8)
    merged = merge_spans([rrn], [name])
    assert [s.type for s in merged] == ["RRN", "NAME"]
    assert merged[0].parts == {"back": (7, 14)}


# --- #27 보완 규칙 ------------------------------------------------------------------


def test_박스_끝_라벨_뒤_오른쪽_박스의_이름():
    result, _ = found([
        ("문의 주신 건의 담당자", rect(0, 0, 200, 20)),
        ("박가상", rect(220, 0, 280, 20)),
    ])
    assert result == [("NAME", "박가상")]


def test_박스_끝_라벨은_한글_이름만_받는다():
    result, _ = found([
        ("문의 주신 건의 담당자", rect(0, 0, 200, 20)),
        ("변경 예정입니다", rect(220, 0, 380, 20)),
    ])
    assert result == []


def test_단어_중간의_라벨은_박스_끝_라벨이_아니다():
    result, _ = found([("공동주소", rect(0, 0, 100, 20)), ("가상시 가상구", rect(120, 0, 260, 20))])
    assert result == []


def test_새_NAME_앵커():
    for label in ("담당자", "작성자", "신청인"):
        result, _ = found([(f"{label}: 최가상", rect(0, 0, 200, 20))])
        assert result == [("NAME", "최가상")]
