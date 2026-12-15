"""QR·바코드 탐지 테스트. 합성 QR·바코드 이미지를 코드로 만들어 쓴다(#41 문서셋 도착 전 대체).

QR/바코드 안의 값은 가상 문자열이며, 값이 반환·로그·출력에 남지 않는지도 확인한다.
"""

import logging
from pathlib import Path

import cv2
import numpy as np
import pytest
from code_detector import (
    CodeDetection,
    _extend_bars,
    _small_qr_boxes,
    _valid_qr,
    barcode_detector_available,
    detect_codes,
    expand_polygon,
    order_clockwise,
)

qrcode = pytest.importorskip("qrcode")
barcode = pytest.importorskip("barcode")
from barcode.writer import ImageWriter

PAYLOAD_QR = "SECRET-PAYLOAD-QR-0001"
PAYLOAD_BAR = "9876543210987"

pytestmark = pytest.mark.skipif(
    not barcode_detector_available(), reason="cv2.barcode_BarcodeDetector 없음"
)


def make_qr(payload: str = PAYLOAD_QR, box: int = 6) -> np.ndarray:
    qr = qrcode.QRCode(box_size=box, border=4)
    qr.add_data(payload)
    qr.make()
    return np.ascontiguousarray(np.array(qr.make_image().convert("RGB"))[:, :, ::-1])


def make_barcode(
    payload: str = PAYLOAD_BAR, width: int = 420, height: int = 130
) -> np.ndarray:
    img = barcode.get("code128", payload, writer=ImageWriter()).render(
        {"write_text": False, "quiet_zone": 8}
    )
    arr = np.ascontiguousarray(np.array(img.convert("RGB"))[:, :, ::-1])
    return cv2.resize(arr, (width, height), interpolation=cv2.INTER_NEAREST)


def place(canvas: np.ndarray, patch: np.ndarray, x: int, y: int) -> np.ndarray:
    """패치를 붙이고 어두운 픽셀의 외접 사각형(여백 제외 정답 영역)을 반환한다."""
    h, w = patch.shape[:2]
    canvas[y : y + h, x : x + w] = patch
    ys, xs = np.where(patch.min(axis=2) < 128)
    x0, x1, y0, y1 = x + xs.min(), x + xs.max() + 1, y + ys.min(), y + ys.max() + 1
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float32)


def transform(
    canvas: np.ndarray, regions: list[np.ndarray], angle: float, scale: float
):
    h, w = canvas.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), -angle, scale)
    out = cv2.warpAffine(
        canvas, m, (w, h), flags=cv2.INTER_AREA, borderValue=(255, 255, 255)
    )
    moved = [np.hstack([r, np.ones((4, 1), np.float32)]) @ m.T for r in regions]
    return out, moved


def cross2(a, b) -> float:
    return float(a[0] * b[1] - a[1] * b[0])


def blank(w: int = 800, h: int = 600) -> np.ndarray:
    return np.full((h, w, 3), 255, np.uint8)


def matches(det: CodeDetection, region: np.ndarray) -> bool:
    """탐지 중심이 정답 중심 가까이 있고 면적이 정답의 0.7~2.2배인지."""
    poly = np.array(det.polygon, np.float32)
    region = region.astype(np.float32)
    dc, rc = poly.mean(axis=0), region.mean(axis=0)
    size = np.sqrt(cv2.contourArea(region))
    area_ratio = cv2.contourArea(poly) / cv2.contourArea(region)
    return bool(np.linalg.norm(dc - rc) <= 0.2 * size and 0.7 <= area_ratio <= 2.2)


# --- 기하 함수 ----------------------------------------------------------------------
def test_시계_방향_정렬은_좌상단부터():
    shuffled = np.array([[10, 50], [50, 10], [10, 10], [50, 50]], np.float32)
    assert order_clockwise(shuffled).tolist() == [
        [10, 10],
        [50, 10],
        [50, 50],
        [10, 50],
    ]
    rotated = np.array([[30, 0], [60, 30], [30, 60], [0, 30]], np.float32)  # 마름모
    ordered = order_clockwise(rotated[::-1])
    cross = cross2(ordered[1] - ordered[0], ordered[2] - ordered[1])
    assert cross > 0  # y 아래 좌표계에서 양수 = 시계 방향


def test_10퍼센트_확장과_경계_자르기():
    box = np.array([[100, 100], [200, 100], [200, 200], [100, 200]], np.float32)
    out = expand_polygon(box, 0.10, 1000, 1000)
    assert out[0].tolist() == pytest.approx([95, 95]) and out[
        2
    ].tolist() == pytest.approx([205, 205])
    edge = expand_polygon(
        np.array([[0, 0], [100, 0], [100, 100], [0, 100]], np.float32), 0.10, 102, 102
    )
    assert edge.min() >= 0 and edge.max() <= 102


# --- 탐지 ---------------------------------------------------------------------------
@pytest.mark.parametrize("quality", [None, 92, 85])
def test_waybill_jpeg_bounds(quality):
    path = Path(__file__).resolve().parents[2] / "samples" / "일반 a4.jpg"
    if not path.exists():
        pytest.skip("로컬 송장 샘플 미설치")
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if quality:
        ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
        assert ok
        image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    detections = detect_codes(image)
    (qr,) = [np.float32(d.polygon) for d in detections if d.kind == "QR"]
    assert cv2.contourArea(qr) < 50 * 50
    assert cv2.pointPolygonTest(qr, (404, 44), False) >= 0
    bars = [np.float32(d.polygon) for d in detections if d.kind == "BARCODE"]
    assert len(bars) == 3
    for x, y, right, bottom in [(17, 58, 163, 118), (20, 344, 160, 389), (557, 268, 745, 322)]:
        points = [(x, y), (right, y), (right, bottom), (x, bottom)]
        assert any(all(cv2.pointPolygonTest(bar, p, False) >= 0 for p in points) for bar in bars)


def test_small_low_contrast_qr_across_tile_boundary():
    qr = qrcode.QRCode(version=2, box_size=8, border=0)
    qr.add_data("test")
    qr.make()
    image = np.array(qr.make_image().convert("L"))
    tiny = cv2.resize(image, (39, 39), interpolation=cv2.INTER_AREA)
    canvas = np.full((120, 1140), 255, np.uint8)
    canvas[20:59, 1000:1039] = 160 + tiny // 3
    ok, data = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 92])
    assert ok
    (box,) = _small_qr_boxes(cv2.imdecode(data, cv2.IMREAD_GRAYSCALE))
    assert box.mean(axis=0) == pytest.approx([1019.5, 39.5], abs=2)


def test_code_boundary_validation():
    gray = np.full((200, 300), 255, np.uint8)
    gray[45:145, 40:250:4] = 0
    false_qr = np.float32([[0, 0], [195, 2], [199, 170], [45, 195]])
    assert not _valid_qr(gray, false_qr)
    center = np.float32([[40, 80], [250, 80], [250, 110], [40, 110]])
    extended = _extend_bars(gray, center)
    assert extended[:, 1].min() == pytest.approx(45)
    assert extended[:, 1].max() == pytest.approx(145)


def test_large_real_qr_is_kept():
    (qr,) = [d for d in detect_codes(make_qr()) if d.kind == "QR"]
    assert cv2.contourArea(np.float32(qr.polygon)) > 10000


def test_송장_형태_이미지에서_QR과_바코드_모두_탐지():
    canvas = blank()
    qr_region = place(canvas, make_qr(), 60, 60)
    bar_region = place(canvas, make_barcode(), 300, 380)
    dets = detect_codes(canvas)
    qrs = [d for d in dets if d.kind == "QR"]
    bars = [d for d in dets if d.kind == "BARCODE"]
    assert len(qrs) == 1 and len(bars) == 1
    assert matches(qrs[0], qr_region) and matches(bars[0], bar_region)
    for d in dets:
        assert d.type == "CODE"
        assert len(d.polygon) == 4 and all(len(p) == 2 for p in d.polygon)


@pytest.mark.parametrize("angle", [0, 15, 30, 45])
def test_QR_회전(angle):
    canvas = blank()
    region = place(canvas, make_qr(box=8), 250, 150)
    img, (moved,) = transform(canvas, [region], angle, 1.0)
    qrs = [d for d in detect_codes(img) if d.kind == "QR"]
    assert len(qrs) == 1 and matches(qrs[0], moved)


@pytest.mark.parametrize("scale", [1.0, 0.7, 0.5])
def test_QR_축소(scale):
    canvas = blank()
    region = place(canvas, make_qr(box=8), 250, 150)
    img, (moved,) = transform(canvas, [region], 0, scale)
    qrs = [d for d in detect_codes(img) if d.kind == "QR"]
    assert len(qrs) == 1 and matches(qrs[0], moved)


@pytest.mark.parametrize("angle", [0, 5, 10, 15])
def test_바코드_회전(angle):
    canvas = blank()
    region = place(canvas, make_barcode(), 190, 240)
    img, (moved,) = transform(canvas, [region], angle, 1.0)
    bars = [d for d in detect_codes(img) if d.kind == "BARCODE"]
    assert len(bars) == 1 and matches(bars[0], moved)


@pytest.mark.parametrize("scale", [1.0, 0.7, 0.5])
def test_바코드_축소(scale):
    canvas = blank()
    region = place(canvas, make_barcode(), 190, 240)
    img, (moved,) = transform(canvas, [region], 0, scale)
    bars = [d for d in detect_codes(img) if d.kind == "BARCODE"]
    assert len(bars) == 1 and matches(bars[0], moved)


def test_회전_후_다각형은_시계_방향_4점():
    canvas = blank()
    region = place(canvas, make_qr(box=8), 250, 150)
    img, _ = transform(canvas, [region], 20, 1.0)
    (det,) = [d for d in detect_codes(img) if d.kind == "QR"]
    poly = np.array(det.polygon)
    cross = cross2(poly[1] - poly[0], poly[2] - poly[1])
    assert poly.shape == (4, 2) and cross > 0


def test_코드가_없는_이미지는_빈_결과():
    rng = np.random.default_rng(0)
    assert detect_codes(blank()) == []
    noise = rng.integers(0, 255, (300, 300, 3), dtype=np.uint8)
    assert detect_codes(noise) == []


def test_회색조_입력도_처리():
    canvas = blank()
    place(canvas, make_qr(box=8), 100, 100)
    gray = cv2.cvtColor(canvas, cv2.COLOR_BGR2GRAY)
    assert any(d.kind == "QR" for d in detect_codes(gray))


# --- 디코딩 내용을 남기지 않음 -----------------------------------------------------------
class _NoDecodeSpy:
    """실제 탐지기를 감싸고 decode 계열 호출이 있으면 실패시킨다."""

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        if "decode" in name.lower():
            raise AssertionError("decode 계열 메서드 호출 금지")
        return getattr(self._inner, name)


@pytest.fixture
def no_decode(monkeypatch):
    real_qr, real_bar = cv2.QRCodeDetector, cv2.barcode_BarcodeDetector
    monkeypatch.setattr(cv2, "QRCodeDetector", lambda: _NoDecodeSpy(real_qr()))
    monkeypatch.setattr(
        cv2, "barcode_BarcodeDetector", lambda: _NoDecodeSpy(real_bar())
    )


def _invoice():
    canvas = blank()
    place(canvas, make_qr(), 60, 60)
    place(canvas, make_barcode(), 300, 380)
    return canvas


def test_decode_메서드를_호출하지_않는다(no_decode):
    assert len(detect_codes(_invoice())) == 2


def test_반환값_로그_출력에_디코딩_내용이_없다(capsys, caplog):
    caplog.set_level(logging.DEBUG)
    dets = detect_codes(_invoice())
    text = repr(dets) + capsys.readouterr().out + capsys.readouterr().err + caplog.text
    assert PAYLOAD_QR not in text and PAYLOAD_BAR not in text
    # 반환 필드는 숫자·고정 문자열뿐이다.
    for d in dets:
        assert set(vars(d)) == {"type", "kind", "confidence", "polygon"}


def test_탐지기_예외에도_내용이_메시지에_없다(monkeypatch):
    class Boom:
        def detectMulti(self, *_a, **_k):
            raise cv2.error("detector failure")

    monkeypatch.setattr(cv2, "QRCodeDetector", Boom)
    with pytest.raises(cv2.error) as exc:
        detect_codes(_invoice())
    assert PAYLOAD_QR not in str(exc.value) and PAYLOAD_BAR not in str(exc.value)
