"""기울어진 합성 송장·영수증에서 RapidOCR 글자 박스를 그려 확인하고 처리 시간을 잰다.

사용법: python scripts/visualize_ocr_chars.py [--out-dir DIR] [--repeat N]

- 결과 이미지는 커밋하지 않는 임시 폴더(기본: 시스템 임시 폴더/ocr_char_viz)에 저장한다.
- 시간은 이 컴퓨터에서 잰 로컬 측정값이다. Lambda의 Cold/Warm Start 시간이 아니다.
  `엔진 초기화`는 모델 로드 시간이고 `추론`은 이미지 1장당 처리 시간이다.
- 출력에는 글자 수, 매칭률, 시간만 찍고 인식한 텍스트는 찍지 않는다.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent / "lambda-worker"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from ocr_chars import get_engine, run_ocr
from synthetic_images import (
    INVOICE_LINES,
    RECEIPT_LINES,
    evaluate_alignment,
    find_font,
    render_lines,
    rotate,
)


def draw_boxes(image: np.ndarray, words, gt) -> np.ndarray:
    """OCR 글자 박스는 초록, 정답 글자 박스는 빨강 얇은 선으로 그린다."""
    canvas = image.copy()
    for g in gt:
        cv2.polylines(canvas, [g.polygon.astype(np.int32)], True, (0, 0, 255), 1)
    for w in words:
        for c in w.chars:
            cv2.polylines(canvas, [np.asarray(c.polygon, np.int32)], True, (0, 160, 0), 1)
    return canvas


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", type=Path, default=Path(tempfile.gettempdir()) / "ocr_char_viz")
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()

    font = find_font()
    if font is None:
        print("한글 폰트를 찾지 못했다.")
        return 1
    args.out_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    engine = get_engine()
    print(f"엔진 초기화: {time.perf_counter() - t0:.2f}s")

    times: list[float] = []
    for name, lines in (("invoice", INVOICE_LINES), ("receipt", RECEIPT_LINES)):
        for angle in (5, 10, 15):
            image, gt = render_lines(lines, font)
            image, gt = rotate(image, gt, angle)
            words = []
            for _ in range(args.repeat):
                t = time.perf_counter()
                words = run_ocr(image, engine)
                times.append(time.perf_counter() - t)
            stat = evaluate_alignment(gt, [c for w in words for c in w.chars])
            out = args.out_dir / f"{name}_{angle}deg.png"
            cv2.imencode(".png", draw_boxes(image, words, gt))[1].tofile(str(out))
            print(
                f"{name} {angle}도: 글자 {stat['hits']}/{stat['total']} 매칭, "
                f"중심 오차 중앙값 {stat['median_dist']:.1f}px, 최대 {stat['max_dist']:.1f}px, "
                f"이미지 {image.shape[1]}x{image.shape[0]}"
            )
    print(
        f"추론 시간(장당, 로컬 측정): 평균 {statistics.mean(times):.2f}s, "
        f"최소 {min(times):.2f}s, 최대 {max(times):.2f}s (n={len(times)})"
    )
    print(f"시각화 저장 위치: {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
