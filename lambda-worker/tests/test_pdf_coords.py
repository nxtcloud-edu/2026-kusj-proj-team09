"""pdf_coords(pypdfium2) 글자 좌표 변환, 전자/스캔 분기, PDF.js 좌표 비교 테스트 (가상 문구만 사용)."""

import contextlib
import ctypes

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
import pytest
from make_test_pdfs import build_cases
from pdf_coords import (
    classify_pages,
    extract_page_chars,
    is_electronic_page,
    page_size,
    pipeline_mode,
)
from pdfjs_compare import compare, pdfjs_ready

CASES = build_cases()


@contextlib.contextmanager
def _doc(data: bytes):
    doc = pdfium.PdfDocument(data)
    try:
        yield doc
    finally:
        doc.close()


def _first_origin(name: str) -> tuple[float, float]:
    with _doc(CASES[name]) as doc:
        return extract_page_chars(doc[0])[0].origin


def test_회전_페이지_크기는_화면_기준():
    with _doc(CASES["rotate_90"]) as doc:
        assert page_size(doc[0]) == (842.0, 595.0)
    with _doc(CASES["rotate_180"]) as doc:
        assert page_size(doc[0]) == (595.0, 842.0)


@pytest.mark.parametrize(
    "name,expected",
    [
        ("rotate_0", (72, 100)),
        ("rotate_90", (842 - 100, 72)),
        ("rotate_180", (595 - 72, 842 - 100)),
        ("rotate_270", (100, 595 - 72)),
    ],
)
def test_첫_글자_원점이_회전을_반영해_변환된다(name, expected):
    x, y = _first_origin(name)
    assert x == pytest.approx(expected[0], abs=0.01)
    assert y == pytest.approx(expected[1], abs=0.01)


def test_글자_다각형은_시계_방향_사각형이고_페이지_안에_있다():
    # CropBox 경계에 걸친 글자는 페이지 밖으로 조금 나갈 수 있어 크롭 없는 케이스만 범위를 확인한다.
    for name in ("rotate_0", "rotate_90", "origin_offset_rot0", "origin_offset_rot270"):
        with _doc(CASES[name]) as doc:
            width, height = page_size(doc[0])
            for ch in extract_page_chars(doc[0]):
                (x0, y0), (x1, _y1), (x2, y2), (x3, y3) = ch.polygon
                assert x1 > x0 and y3 > y0 and (x2, y2) == (x1, y3) and (x3, y3) == (x0, y3)
                assert -0.5 <= x0 and x1 <= width + 0.5 and -0.5 <= y0 and y3 <= height + 0.5


def test_하이브리드_페이지_분기와_20자_경계():
    with _doc(CASES["hybrid"]) as doc:
        modes = classify_pages(doc)
        assert modes == ["ELECTRONIC", "SCANNED", "SCANNED", "ELECTRONIC"]  # 19자 스캔, 20자 전자
        assert not is_electronic_page(doc[1])
    assert pipeline_mode(modes) == "HYBRID_PDF"
    assert pipeline_mode(["ELECTRONIC"] * 2) == "ELECTRONIC_PDF"
    assert pipeline_mode(["SCANNED"]) == "SCANNED_PDF"


@pytest.mark.skipif(not pdfjs_ready(), reason="node 또는 pdfjs-dist 없음: tests/pdfjs_check에서 npm install")
@pytest.mark.parametrize("name", list(CASES))
def test_pdf_coords와_PDFjs_좌표_오차_1pt_이내(name, tmp_path):
    results = compare(CASES[name], tmp_path / f"{name}.pdf")
    for r in results:
        print(
            f"{name} p{r['page']} rot={r['rotation']} items={r['items']} "
            f"start={r['max_start']:.4f}pt end={r['max_end']:.4f}pt size_err={r['size_err']:.4f}"
        )
        assert r["unmatched"] == 0
        assert r["size_err"] <= 0.01
        assert r["max_start"] <= 1.0
        assert r["max_end"] <= 1.0


@pytest.mark.skipif(not pdfjs_ready(), reason="node 또는 pdfjs-dist 없음")
def test_회전_변환을_빼면_오차가_커진다(tmp_path):
    """비교 방법이 실제로 회전 오류를 잡아내는지 확인하는 대조 실험."""
    from pdfjs_compare import dump_pdfjs

    path = tmp_path / "rot.pdf"
    path.write_bytes(CASES["rotate_90"])
    js_start = dump_pdfjs(path)[0]["items"][0]["start"]
    with _doc(CASES["rotate_90"]) as doc:
        page = doc[0]
        textpage = page.get_textpage()
        x, y = ctypes.c_double(), ctypes.c_double()
        pdfium_c.FPDFText_GetCharOrigin(textpage.raw, 0, x, y)
        height = page.get_mediabox()[3]
        textpage.close()
        page.close()
    raw_origin = (x.value, height - y.value)  # 회전 없이 좌상단 원점으로만 바꾼 좌표
    err_without = ((raw_origin[0] - js_start[0]) ** 2 + (raw_origin[1] - js_start[1]) ** 2) ** 0.5
    assert err_without > 10
