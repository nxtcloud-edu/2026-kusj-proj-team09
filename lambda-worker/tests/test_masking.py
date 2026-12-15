"""마스킹 다각형 계산, 얼굴 탐지, 이미지 통합 테스트. 모든 데이터는 가상이다."""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from face_detector import MODEL_NAME, detect_faces, expand_box
from masking import (
    IMAGE_MARGIN,
    PDF_MARGIN,
    TextLine,
    compute_regions,
    document_from_lines,
    word_boxes,
)
from pii_detector import SOURCE_REGEX, Span
from synthetic_images import INVOICE_LINES, find_font, render_lines, rotate

MODELS = Path(__file__).resolve().parents[1] / "models"


def box(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def line_of(text, x0=10.0, y0=10.0, w=10.0, h=20.0):
    """글자 폭 w, 높이 h로 가로 배치한 줄. 공백은 None."""
    chars = [None if c == " " else box(x0 + i * w, y0, x0 + (i + 1) * w, y0 + h) for i, c in enumerate(text)]
    return TextLine(text, chars)


def test_이미지_여백은_단변의_12퍼센트():
    lines = [line_of("010-1234-5678")]  # 13글자 x 10 = 130 x 20
    (det,) = compute_regions(lines, [Span(0, 13, "PHONE", SOURCE_REGEX, 0.9)], IMAGE_MARGIN)
    xs = [p[0] for p in det["polygon"]]
    ys = [p[1] for p in det["polygon"]]
    pad = 0.12 * 20
    assert min(xs) == pytest.approx(10 - pad, abs=0.1) and max(xs) == pytest.approx(140 + pad, abs=0.1)
    assert min(ys) == pytest.approx(10 - pad, abs=0.1) and max(ys) == pytest.approx(30 + pad, abs=0.1)
    assert set(det) == {"type", "source", "score", "polygon"}
    assert det["polygon"][0][0] < det["polygon"][1][0] and det["polygon"][0][1] < det["polygon"][3][1]  # 좌상단, 시계 방향


def test_전자_PDF_여백은_1pt():
    lines = [line_of("a@b.co")]
    (det,) = compute_regions(lines, [Span(0, 6, "EMAIL", SOURCE_REGEX, 0.9)], PDF_MARGIN)
    xs = [p[0] for p in det["polygon"]]
    assert min(xs) == pytest.approx(9.0, abs=0.01) and max(xs) == pytest.approx(71.0, abs=0.01)


def test_경계로_자른다():
    lines = [line_of("010-1234-5678", x0=0, y0=0)]
    (det,) = compute_regions(lines, [Span(0, 13, "PHONE", SOURCE_REGEX, 0.9)], IMAGE_MARGIN, (125.0, 20.0))
    assert min(p[0] for p in det["polygon"]) == 0 and max(p[0] for p in det["polygon"]) == 125.0
    assert min(p[1] for p in det["polygon"]) == 0 and max(p[1] for p in det["polygon"]) == 20.0


def test_기울어진_글자는_기울어진_다각형():
    angle = np.deg2rad(10)
    rot = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    chars = [(np.array(box(i * 10, 0, i * 10 + 10, 20), float) @ rot.T).tolist() for i in range(8)]
    lines = [TextLine("12345678", chars)]
    (det,) = compute_regions(lines, [Span(0, 8, "PHONE", SOURCE_REGEX, 0.9)], IMAGE_MARGIN)
    p = np.array(det["polygon"])
    edge = p[1] - p[0]
    assert np.degrees(np.arctan2(edge[1], edge[0])) == pytest.approx(10, abs=1.0)


def test_RRN_뒷자리_parts_다각형():
    lines = [line_of("990101-1234567")]
    span = Span(0, 14, "RRN", SOURCE_REGEX, 0.95, {"back": (7, 14)})
    (det,) = compute_regions(lines, [span], IMAGE_MARGIN)
    back = det["parts"]["back"]
    assert min(p[0] for p in back) > min(p[0] for p in det["polygon"])
    assert max(p[0] for p in back) == pytest.approx(max(p[0] for p in det["polygon"]), abs=0.1)


def test_여러_줄에_걸친_구간은_줄마다_탐지():
    lines = [line_of("서울시", y0=10), line_of("가상구", y0=60)]
    spans = [Span(0, 7, "ADDRESS", "NER", 0.9)]  # "서울시\n가상구" 전체
    dets = compute_regions(lines, spans, IMAGE_MARGIN)
    assert len(dets) == 2
    assert dets[0]["polygon"][2][1] < dets[1]["polygon"][0][1]  # 줄 사이를 침범하지 않음


def test_글자_박스가_없는_구간은_건너뛴다():
    lines = [TextLine("abc", [None, None, None])]
    assert compute_regions(lines, [Span(0, 3, "NAME", "NER", 0.9)], IMAGE_MARGIN) == []


def test_text_boxes는_단어_다각형만_있고_텍스트가_없다():
    boxes = word_boxes([line_of("서울시 가상구 123")])
    assert len(boxes) == 3
    assert json.dumps(boxes).count("서울") == 0
    assert all(len(b) == 4 and all(len(pt) == 2 for pt in b) for b in boxes)


def test_문서_변환_오프셋():
    text, tb = document_from_lines([line_of("ab"), line_of("cd")])
    assert text == "ab\ncd" and [b.offset for b in tb] == [0, 3]


def test_얼굴_박스_10퍼센트_확장과_경계():
    poly = expand_box(100, 100, 100, 200, 0.10, 400, 400)
    assert poly == [[95.0, 90.0], [205.0, 90.0], [205.0, 310.0], [95.0, 310.0]]
    edge = expand_box(0, 0, 50, 50, 0.10, 400, 400)
    assert edge[0] == [0.0, 0.0]


def _synthetic_face():
    """도형으로 그린 가상 얼굴. 실제 사람 사진이 아니다."""
    img = np.full((400, 400, 3), 255, np.uint8)
    cv2.ellipse(img, (200, 200), (90, 115), 0, 0, 360, (150, 190, 235), -1)
    cv2.ellipse(img, (200, 200), (90, 115), 0, 0, 360, (60, 90, 140), 3)
    for dx in (-35, 35):
        cv2.ellipse(img, (200 + dx, 175), (16, 9), 0, 0, 360, (255, 255, 255), -1)
        cv2.circle(img, (200 + dx, 175), 6, (40, 30, 20), -1)
        cv2.line(img, (200 + dx - 22, 150), (200 + dx + 22, 148), (30, 40, 60), 5)
    cv2.line(img, (200, 180), (192, 230), (80, 110, 160), 3)
    cv2.line(img, (192, 230), (206, 232), (80, 110, 160), 3)
    cv2.ellipse(img, (200, 268), (30, 12), 0, 0, 180, (60, 40, 150), 4)
    return img


needs_face = pytest.mark.skipif(
    not (MODELS / "face" / MODEL_NAME).exists(), reason="YuNet 모델 없음: README의 다운로드 방법 참고"
)


@needs_face
def test_YuNet_얼굴_탐지(monkeypatch):
    monkeypatch.setenv("MODEL_DIR", str(MODELS))
    img = _synthetic_face()
    before = img.copy()
    faces = detect_faces(img)
    assert len(faces) == 1
    f = faces[0]
    assert (f["type"], f["source"]) == ("FACE", "FACE") and 0.7 <= f["score"] <= 1.0
    xs = [p[0] for p in f["polygon"]]
    ys = [p[1] for p in f["polygon"]]
    assert min(xs) < 120 and max(xs) > 280 and min(ys) < 100 and max(ys) > 300
    assert np.array_equal(img, before)  # 이미지를 수정하지 않는다


@needs_face
def test_얼굴_없는_이미지는_빈_결과(monkeypatch):
    monkeypatch.setenv("MODEL_DIR", str(MODELS))
    assert detect_faces(np.full((300, 300, 3), 255, np.uint8)) == []


def test_얼굴_모델이_없으면_FileNotFoundError(monkeypatch, tmp_path):
    import face_detector

    monkeypatch.setattr(face_detector, "_DETECTOR", None)
    monkeypatch.setenv("MODEL_DIR", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        face_detector.get_detector()


# --- 이미지 통합: 기울어진 송장 ---------------------------------------------------

FONT = find_font()
needs_models = pytest.mark.skipif(
    FONT is None or not (MODELS / "ner" / "model_int8.onnx").exists() or not (MODELS / "face" / MODEL_NAME).exists(),
    reason="폰트 또는 모델 없음",
)


@needs_models
@pytest.mark.parametrize("angle", [0, 5, 10])
def test_기울어진_송장에서_마스킹_다각형이_인접_줄을_침범하지_않는다(monkeypatch, angle):
    monkeypatch.setenv("MODEL_DIR", str(MODELS))
    from image_detector import detect_image

    image, gt = render_lines(INVOICE_LINES, FONT)
    image, gt = rotate(image, gt, angle)
    before = image.copy()
    result = detect_image(image)
    assert np.array_equal(image, before)

    phone = [d for d in result["detections"] if d["type"] == "PHONE"]
    assert len(phone) == 1
    poly = np.array(phone[0]["polygon"], np.float32)

    # 정답 글자 중심이 다각형 안에 있는 줄 번호를 센다. 전화번호 줄(2번째) 하나여야 한다.
    chars_per_line = [sum(1 for c in line if c != " ") for line in INVOICE_LINES]
    bounds = np.cumsum([0] + chars_per_line)
    hit_lines = set()
    for i, g in enumerate(gt):
        cx, cy = g.polygon.mean(axis=0)
        if cv2.pointPolygonTest(poly, (float(cx), float(cy)), False) >= 0:
            hit_lines.add(int(np.searchsorted(bounds, i, side="right") - 1))
    assert hit_lines == {2}
    # text_boxes에는 텍스트가 없다
    assert all(isinstance(b, list) and len(b) == 4 for b in result["text_boxes"])
    # 이미지 파이프라인 결과에 NAME·ADDRESS도 포함
    kinds = {d["type"] for d in result["detections"]}
    assert {"PHONE", "NAME", "ADDRESS"} <= kinds
