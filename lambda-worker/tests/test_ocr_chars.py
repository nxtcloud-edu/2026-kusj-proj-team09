"""RapidOCR 글자 좌표 테스트. 단위 테스트는 OCR 없이, 통합 테스트는 폰트·OCR 모델이 있을 때만 실행한다."""

import pytest
from ocr_chars import CharBox, boxes_for_span, map_chars_to_text, polygon_center
from synthetic_images import (
    INVOICE_LINES,
    RECEIPT_LINES,
    evaluate_alignment,
    find_font,
    render_lines,
    rotate,
)


def _box(ch: str, x: float) -> CharBox:
    return CharBox(ch, 0.99, [[x, 0], [x + 10, 0], [x + 10, 10], [x, 10]])


def test_공백이_빠진_CTC_글자를_문자열_인덱스에_맞춘다():
    text = "서울시 가상구"
    chars = [_box(c, i * 10) for i, c in enumerate(text.replace(" ", ""))]
    mapped = map_chars_to_text(text, chars)
    assert len(mapped) == len(text)
    assert mapped[3] is None  # 공백
    assert mapped[4].char == "가"
    assert [b.char for b in mapped if b] == list("서울시가상구")


def test_같은_글자가_반복돼도_커서가_앞으로만_진행한다():
    text = "010-0110"
    chars = [_box(c, i * 10) for i, c in enumerate(text)]
    mapped = map_chars_to_text(text, chars)
    assert [m.polygon[0][0] for m in mapped] == [i * 10 for i in range(len(text))]


def test_찾지_못한_글자는_건너뛰고_이후_정렬을_유지한다():
    text = "가나다"
    chars = [_box("가", 0), _box("X", 10), _box("다", 20)]
    mapped = map_chars_to_text(text, chars)
    assert mapped[0].char == "가" and mapped[1] is None and mapped[2].char == "다"


def test_구간의_글자_박스만_모은다():
    text = "ab cd"
    mapped = map_chars_to_text(text, [_box(c, i) for i, c in enumerate("abcd")])
    assert len(boxes_for_span(mapped, 0, 5)) == 4
    assert len(boxes_for_span(mapped, 2, 3)) == 0  # 공백만
    assert polygon_center(mapped[0].polygon) == (5.0, 5.0)


FONT = find_font()


@pytest.fixture(scope="module")
def engine():
    if FONT is None:
        pytest.skip("한글 폰트 없음")
    try:
        from ocr_chars import get_engine

        return get_engine()
    except Exception:  # noqa: BLE001  모델 다운로드 실패(오프라인 등)
        pytest.skip("RapidOCR 모델을 준비할 수 없음")


@pytest.mark.parametrize("name,lines", [("송장", INVOICE_LINES), ("영수증", RECEIPT_LINES)])
@pytest.mark.parametrize("angle", [0, 5, 10, 15])
def test_합성_문서의_글자_박스가_실제_위치와_맞는다(engine, name, lines, angle):
    from ocr_chars import run_ocr

    image, gt = render_lines(lines, FONT)
    image, gt = rotate(image, gt, angle)
    words = run_ocr(image, engine)
    ocr_chars = [c for w in words for c in w.chars]
    result = evaluate_alignment(gt, ocr_chars)
    # 글자 수준 매칭률과 중심 오차(px)만 출력한다. 텍스트는 출력하지 않는다.
    print(f"{name} {angle}도: hit={result['hit_rate']:.2f} median={result['median_dist']:.1f}px")
    assert result["hit_rate"] >= 0.9
    assert result["median_dist"] <= 8.0
