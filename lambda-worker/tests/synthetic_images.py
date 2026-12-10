"""합성 송장·영수증 이미지 생성. 모든 이름·번호·주소는 가상이며 이미지는 코드로 만든다.

글자별 정답 좌표를 함께 만들어 OCR 글자 박스가 실제 글자 위치와 맞는지 수치로 검증한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\malgun.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]

INVOICE_LINES = [
    "택배 송장 샘플",
    "받는분 가상철수",
    "연락처 010-1234-5678",
    "주소 서울시 예시구 가상로 12",
    "보내는분 예시영희",
]
RECEIPT_LINES = [
    "가상마트 영수증",
    "일시 2026-01-02 12:34",
    "초코우유 2개 3,000원",
    "합계 12,300원",
    "카드 1234-5678-9012-3456",
]


def find_font() -> str | None:
    """사용 가능한 한글 폰트 경로. 없으면 None (테스트에서 skip)."""
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return path
    return None


@dataclass(frozen=True)
class GtChar:
    """정답 글자와 4점 다각형(시계 방향, 좌상단 원점)."""

    char: str
    polygon: np.ndarray  # (4, 2) float


def render_lines(
    lines: list[str], font_path: str, font_size: int = 40, margin: int = 40, line_gap: int = 30
) -> tuple[np.ndarray, list[GtChar]]:
    """흰 배경에 줄을 그리고 BGR 이미지와 글자별 정답 박스를 반환한다."""
    font = ImageFont.truetype(font_path, font_size)
    ascent, descent = font.getmetrics()
    height_px = ascent + descent
    width = max(int(font.getlength(t)) for t in lines) + margin * 2
    height = margin * 2 + len(lines) * (height_px + line_gap)
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    gt: list[GtChar] = []
    for row, text in enumerate(lines):
        y0 = margin + row * (height_px + line_gap)
        draw.text((margin, y0), text, font=font, fill="black")
        for i, ch in enumerate(text):
            if ch == " ":
                continue
            x0 = margin + font.getlength(text[:i])
            x1 = margin + font.getlength(text[: i + 1])
            poly = np.array([[x0, y0], [x1, y0], [x1, y0 + height_px], [x0, y0 + height_px]], float)
            gt.append(GtChar(ch, poly))
    return np.array(img)[:, :, ::-1].copy(), gt


def rotate(image: np.ndarray, gt: list[GtChar], angle_deg: float) -> tuple[np.ndarray, list[GtChar]]:
    """이미지를 중심 기준으로 회전(캔버스 확장)하고 정답 좌표에도 같은 변환을 적용한다.

    `angle_deg`가 양수이면 시계 방향으로 기울어진다(화면 기준).
    """
    h, w = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), -angle_deg, 1.0)
    cos, sin = abs(matrix[0, 0]), abs(matrix[0, 1])
    new_w, new_h = int(h * sin + w * cos), int(h * cos + w * sin)
    matrix[0, 2] += new_w / 2 - w / 2
    matrix[1, 2] += new_h / 2 - h / 2
    out = cv2.warpAffine(
        image, matrix, (new_w, new_h), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255)
    )
    rotated = []
    for g in gt:
        pts = np.hstack([g.polygon, np.ones((4, 1))]) @ matrix.T
        rotated.append(GtChar(g.char, pts))
    return out, rotated


def evaluate_alignment(gt: list[GtChar], ocr_chars, max_dist_ratio: float = 0.6) -> dict:
    """정답 글자마다 같은 글자인 OCR 박스 중 가장 가까운 것의 중심 거리를 잰다.

    허용 거리는 정답 박스 높이 * `max_dist_ratio`. 반환: 매칭률, 중심 거리 중앙값·최대값(px).
    """
    ocr = [(c.char, np.asarray(c.polygon, float).mean(axis=0)) for c in ocr_chars]
    dists, hits = [], 0
    for g in gt:
        center = g.polygon.mean(axis=0)
        height = float(np.linalg.norm(g.polygon[3] - g.polygon[0]))
        cands = [np.linalg.norm(p - center) for ch, p in ocr if ch == g.char]
        if cands and min(cands) <= height * max_dist_ratio:
            hits += 1
            dists.append(min(cands))
    return {
        "total": len(gt),
        "hits": hits,
        "hit_rate": hits / len(gt) if gt else 0.0,
        "median_dist": float(np.median(dists)) if dists else float("inf"),
        "max_dist": float(max(dists)) if dists else float("inf"),
    }
