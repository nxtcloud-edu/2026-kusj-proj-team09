"""RapidOCR(PP-OCRv5 한국어 모바일) CTC 글자 좌표 추출.

`return_word_box=True`, `return_single_char_box=True`로 글자별 4점 좌표를 얻고,
CTC 출력에서 공백이 빠진 경우 `text.find` 커서로 문자열 인덱스와 글자 박스를 맞춘다.
이후 이슈(좌표 매핑, 마스킹 다각형)가 재사용하도록 함수 단위로 나눈다.

개인정보 보호: 이미지와 OCR 결과는 호출자의 지역 변수로만 다룬다.
전역에는 ONNX 세션을 가진 엔진만 캐싱하고 로그에는 텍스트를 남기지 않는다.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

Polygon = list[list[float]]  # [[x, y] x 4], 시계 방향, 좌상단 원점

_ENGINE = None  # ONNX 세션을 가진 RapidOCR 엔진만 캐싱한다.
DET_MODEL = "ch_PP-OCRv5_det_mobile.onnx"
REC_MODEL = "korean_PP-OCRv5_rec_mobile.onnx"


@dataclass(frozen=True)
class CharBox:
    """CTC가 인식한 글자 하나와 4점 좌표."""

    char: str
    score: float
    polygon: Polygon


@dataclass(frozen=True)
class OcrWord:
    """RapidOCR 단어 단위 결과. `text`는 원문(공백 포함), `chars`는 CTC 글자 박스."""

    text: str
    score: float
    chars: list[CharBox]
    polygon: Polygon | None = None  # 줄 전체 4점 박스(검출기 출력). 없으면 None


def get_engine():
    """RapidOCR 엔진을 만든다(최초 1회). 모델 경로는 `MODEL_DIR/ocr`(없으면 패키지 기본 경로)."""
    global _ENGINE
    if _ENGINE is None:
        from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

        params = {
            "Global.use_cls": False,
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.model_type": ModelType.MOBILE,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.lang_type": LangRec.KOREAN,
            "Rec.model_type": ModelType.MOBILE,
        }
        model_dir = Path(os.environ.get("MODEL_DIR", "lambda-worker/models")) / "ocr"
        threads = int(os.environ.get("ORT_NUM_THREADS", "2"))
        params["EngineConfig.onnxruntime.intra_op_num_threads"] = threads
        params["EngineConfig.onnxruntime.inter_op_num_threads"] = 1
        if model_dir.is_dir():
            # 로컬 모델 경로를 직접 지정해 런타임에 내려받거나 쓰지 않게 한다(Lambda `/var/task`는 읽기 전용).
            det = model_dir / DET_MODEL
            rec = model_dir / REC_MODEL
            if not det.is_file() or not rec.is_file():
                raise FileNotFoundError("OCR_MODEL_MISSING")
            params["Det.model_path"] = str(det)
            params["Rec.model_path"] = str(rec)
            params["Global.model_root_dir"] = str(model_dir)
        engine = RapidOCR(params=params)
        # RapidOCR는 첫 호출 때 모델을 읽는다. 콜드 스타트 초기화 구간에서 미리 읽어 첫 요청이 느려지지 않게 한다.
        for loader in ("_load_det_model", "_load_rec_model"):
            getattr(engine, loader, lambda: None)()
        _ENGINE = engine
    return _ENGINE


def run_ocr(image_bgr: np.ndarray, engine=None) -> list[OcrWord]:
    """BGR 이미지에서 단어와 글자 박스를 얻는다. 글자가 없으면 빈 리스트."""
    engine = engine or get_engine()
    result = engine(image_bgr, return_word_box=True, return_single_char_box=True)
    if result.txts is None or result.word_results is None:
        return []
    words: list[OcrWord] = []
    boxes = result.boxes if result.boxes is not None else [None] * len(result.txts)
    for text, score, chars, box in zip(result.txts, result.scores, result.word_results, boxes):
        char_boxes = [
            CharBox(c, float(s), [[float(x), float(y)] for x, y in box_]) for c, s, box_ in chars
        ]
        polygon = None if box is None else [[float(x), float(y)] for x, y in box]
        words.append(OcrWord(text=text, score=float(score), chars=char_boxes, polygon=polygon))
    return words


def map_chars_to_text(text: str, chars: list[CharBox]) -> list[CharBox | None]:
    """`text`의 각 문자 위치에 대응하는 글자 박스를 반환한다. 길이는 `len(text)`.

    CTC 결과에는 공백이 없을 수 있으므로 `text.find(char, cursor)`로 커서를 앞으로만 움직이며
    맞춘다. 공백이나 찾지 못한 위치는 `None`이다. 찾지 못한 글자 박스는 건너뛰고 커서를 유지한다.
    """
    mapped: list[CharBox | None] = [None] * len(text)
    cursor = 0
    for box in chars:
        pos = text.find(box.char, cursor)
        if pos < 0:
            continue
        mapped[pos] = box
        cursor = pos + len(box.char)
    return mapped


def boxes_for_span(
    mapped: list[CharBox | None], start: int, end: int
) -> list[Polygon]:
    """`[start, end)` 문자 구간에 속한 글자 박스 다각형 목록(공백·누락 제외)."""
    return [b.polygon for b in mapped[start:end] if b is not None]


def polygon_center(polygon: Polygon) -> tuple[float, float]:
    """4점 다각형의 중심."""
    pts = np.asarray(polygon, dtype=float)
    cx, cy = pts.mean(axis=0)
    return float(cx), float(cy)
