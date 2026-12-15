"""Lambda 패키지에 넣을 모델을 `lambda-worker/models/`에 받는다. 모델 바이너리는 커밋하지 않는다.

- OCR: RapidOCR PP-OCRv5 검출(중국어/다국어 mobile)과 한국어 인식(mobile) → `models/ocr/`
- 얼굴: YuNet `face_detection_yunet_2023mar.onnx` → `models/face/` (SHA-256 검증)
- NER는 PyTorch가 필요한 변환 스크립트(`scripts/export_ner_onnx.py`)로 만든다.

사용법: python scripts/fetch_models.py [--models-dir lambda-worker/models]
이미 있는 파일은 다시 받지 않는다.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YUNET_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
YUNET_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
OCR_FILES = ("ch_PP-OCRv5_det_mobile.onnx", "korean_PP-OCRv5_rec_mobile.onnx")


def fetch_yunet(models_dir: Path) -> None:
    target = models_dir / "face" / "face_detection_yunet_2023mar.onnx"
    if target.is_file():
        print("YuNet: 이미 있음")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(YUNET_URL, target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    if digest != YUNET_SHA256:
        target.unlink()
        raise SystemExit("YuNet 모델 해시가 다르다. 받은 파일을 지웠다.")
    print(f"YuNet: {target.stat().st_size:,}바이트, 해시 확인")


def fetch_ocr(models_dir: Path) -> None:
    ocr_dir = models_dir / "ocr"
    if all((ocr_dir / name).is_file() for name in OCR_FILES):
        print("OCR: 이미 있음")
        return
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    ocr_dir.mkdir(parents=True, exist_ok=True)
    # 모델 경로를 지정하지 않고 `model_root_dir`만 주면 RapidOCR가 이 폴더로 내려받는다.
    engine = RapidOCR(
        params={
            "Global.use_cls": False,
            "Global.model_root_dir": str(ocr_dir),
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.model_type": ModelType.MOBILE,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.lang_type": LangRec.KOREAN,
            "Rec.model_type": ModelType.MOBILE,
        }
    )
    # 모델은 첫 호출 때 내려받으므로 검출·인식 모델을 미리 읽게 한다.
    engine._load_det_model()
    engine._load_rec_model()
    missing = [n for n in OCR_FILES if not (ocr_dir / n).is_file()]
    if missing:
        raise SystemExit(f"OCR 모델 받기 실패: {missing}")
    for name in OCR_FILES:
        print(f"OCR: {name} {(ocr_dir / name).stat().st_size:,}바이트")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models-dir", type=Path, default=ROOT / "lambda-worker" / "models")
    args = parser.parse_args()
    fetch_yunet(args.models_dir)
    fetch_ocr(args.models_dir)
    ner = args.models_dir / "ner" / "model_int8.onnx"
    print("NER:", "있음" if ner.is_file() else "없음. scripts/export_ner_onnx.py로 만든다")
    return 0


if __name__ == "__main__":
    sys.exit(main())
