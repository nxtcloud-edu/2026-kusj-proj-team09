"""PDF 하이브리드 라우터 테스트. 가상 문서만 쓰고, 모델이 없으면 skip한다."""

from pathlib import Path

import pymupdf  # 테스트 PDF 생성과 독립 좌표 기준값 계산용(배포 패키지에는 없음)
import pypdfium2 as pdfium
import pytest
from face_detector import MODEL_NAME
from make_test_pdfs import build_cases
from pdf_detector import PdfError, detect_pdf, open_pdf, render_page

ROOT = Path(__file__).resolve().parents[2]
MODELS = ROOT / "lambda-worker" / "models"
DATASET = ROOT / "tests" / "dataset" / "files"
CASES = build_cases()

needs_models = pytest.mark.skipif(
    not (MODELS / "ner" / "model_int8.onnx").exists() or not (MODELS / "face" / MODEL_NAME).exists(),
    reason="NER·YuNet 모델 없음",
)


@pytest.fixture(autouse=True)
def _model_dir(monkeypatch):
    monkeypatch.setenv("MODEL_DIR", str(MODELS))


def _render(data: bytes):
    doc = pdfium.PdfDocument(data)
    page = doc[0]
    try:
        return render_page(page)
    finally:
        page.close()
        doc.close()


def _code(data: bytes) -> str:
    with pytest.raises(PdfError) as err:
        open_pdf(data)
    return err.value.code


def _pdf(pages: int, password: str | None = None) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((50, 50), f"Page {i + 1}")
    kwargs = {}
    if password:
        kwargs = {"encryption": pymupdf.PDF_ENCRYPT_AES_256, "user_pw": password, "owner_pw": password}
    data = doc.tobytes(**kwargs)
    doc.close()
    return data


def test_오류_코드_4종():
    assert _code(_pdf(1, "pw-1234")) == "ENCRYPTED_PDF"
    assert _code(_pdf(11)) == "TOO_MANY_PAGES"
    assert _code(b"%PDF-1.7\nnot really a pdf") == "CORRUPTED_FILE"
    assert _code(b"") == "CORRUPTED_FILE"


def test_10쪽은_허용():
    doc = open_pdf(_pdf(10))
    try:
        assert len(doc) == 10
    finally:
        doc.close()


def test_오류_메시지에_파일_내용이_없다():
    with pytest.raises(PdfError) as err:
        open_pdf(b"%PDF-1.7\nSECRET-CONTENT")
    assert "SECRET" not in str(err.value) and str(err.value) == "CORRUPTED_FILE"


def test_래스터는_200DPI_회전_반영():
    img = _render(CASES["rotate_90"])
    assert abs(img.shape[1] - 842 * 200 / 72) <= 2 and abs(img.shape[0] - 595 * 200 / 72) <= 2


@needs_models
@pytest.mark.parametrize("name", ["rotate_0", "rotate_90", "rotate_180", "rotate_270", "origin_offset_rot270"])
def test_전자_페이지_탐지_다각형이_회전_반영_글자_위치와_일치(name):
    result = detect_pdf(CASES[name])
    (phone,) = [d for d in result["detections"] if d["type"] == "PHONE"]
    with pymupdf.open(stream=CASES[name], filetype="pdf") as doc:
        page = doc[0]
        rect = page.search_for("010-0000-0000")[0] * page.rotation_matrix
        rect.normalize()
    xs = [p[0] for p in phone["polygon"]]
    ys = [p[1] for p in phone["polygon"]]
    # 여백 1pt와 글자 박스 여유를 감안해 2pt 이내
    assert min(xs) == pytest.approx(rect.x0, abs=2.0) and max(xs) == pytest.approx(rect.x1, abs=2.0)
    assert min(ys) == pytest.approx(rect.y0, abs=2.0) and max(ys) == pytest.approx(rect.y1, abs=2.0)
    assert phone["page"] == 1 and phone["source"] == "REGEX"
    assert result["pipeline_mode"] == "ELECTRONIC_PDF"
    assert result["pages"][0]["mode"] == "ELECTRONIC"


@needs_models
def test_CropBox_경계_글자는_페이지_안으로_자르고_보고한다():
    result = detect_pdf(CASES["origin_offset_cropbox_rot180"])
    page = result["pages"][0]
    assert result["clamp"]["chars"] >= 1
    assert result["clamp"]["max_overflow_pt"] == pytest.approx(3.33, abs=0.05)
    assert result["clamp"]["pages"] == [1]
    for d in result["detections"]:
        for x, y in d["polygon"]:
            assert 0 <= x <= page["width"] and 0 <= y <= page["height"]
    for b in result["text_boxes"]:
        for x, y in b["polygon"]:
            assert 0 <= x <= page["width"] and 0 <= y <= page["height"]


@needs_models
def test_정상_PDF는_클램프_보고가_0():
    assert detect_pdf(CASES["rotate_90"])["clamp"] == {"chars": 0, "max_overflow_pt": 0.0, "pages": []}


@needs_models
@pytest.mark.skipif(not (DATASET / "05_hybrid_doc.pdf").exists(), reason="#41 데이터셋 없음")
def test_혼합_PDF가_페이지별로_분기():
    result = detect_pdf((DATASET / "05_hybrid_doc.pdf").read_bytes())
    assert result["pipeline_mode"] == "HYBRID_PDF"
    assert [(p["page"], p["mode"]) for p in result["pages"]] == [(1, "ELECTRONIC"), (2, "SCANNED")]
    assert result["page_count"] == 2
    by_page = {(d["page"], d["type"]) for d in result["detections"]}
    assert (1, "PHONE") in by_page and (2, "CARD") in by_page
    assert {b["page"] for b in result["text_boxes"]} == {1, 2}
    assert all(set(b) == {"page", "polygon"} for b in result["text_boxes"])  # 텍스트 없음


@needs_models
@pytest.mark.skipif(not (DATASET / "04_scanned_doc.pdf").exists(), reason="#41 데이터셋 없음")
def test_스캔_페이지_좌표는_200DPI_래스터_결과에_72_200을_곱한_값():
    from image_detector import detect_image

    data = (DATASET / "04_scanned_doc.pdf").read_bytes()
    result = detect_pdf(data)
    assert result["pipeline_mode"] == "SCANNED_PDF"
    raster = _render(data)
    direct = detect_image(raster)
    assert len(direct["detections"]) == len(result["detections"]) >= 3
    k = 72 / 200
    for d_pdf, d_img in zip(result["detections"], direct["detections"]):
        assert d_pdf["type"] == d_img["type"]
        for (xp, yp), (xi, yi) in zip(d_pdf["polygon"], d_img["polygon"]):
            assert xp == pytest.approx(xi * k, abs=0.1) and yp == pytest.approx(yi * k, abs=0.1)
    # 삽입된 송장 이미지 영역(40,40)-(555,420pt) 안에 전화번호가 있다
    (phone,) = [d for d in result["detections"] if d["type"] == "PHONE"]
    assert all(40 <= x <= 555 and 40 <= y <= 420 for x, y in phone["polygon"])


@needs_models
@pytest.mark.skipif(not (DATASET / "06_rotated_cropbox.pdf").exists(), reason="#41 데이터셋 없음")
def test_회전과_CropBox_PDF_페이지_크기():
    result = detect_pdf((DATASET / "06_rotated_cropbox.pdf").read_bytes())
    assert [(p["width"], p["height"]) for p in result["pages"]] == [(842.0, 595.0), (495.0, 742.0)]
    assert {d["type"] for d in result["detections"]} == {"PHONE", "EMAIL"}


@needs_models
def test_전자_페이지에_이미지가_있으면_QR을_찾는다():
    import io

    import qrcode

    buf = io.BytesIO()
    qrcode.make("https://example.com/fake").resize((200, 200)).save(buf, "PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 80), "Electronic page with an embedded picture", fontsize=12)
    page.insert_image(pymupdf.Rect(100, 200, 300, 400), stream=buf.getvalue())
    data = doc.tobytes()
    doc.close()
    result = detect_pdf(data)
    (code,) = [d for d in result["detections"] if d["type"] == "CODE"]
    assert code["kind"] == "QR"
    assert all(95 <= x <= 305 and 195 <= y <= 405 for x, y in code["polygon"])
