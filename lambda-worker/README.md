# lambda-worker

개인정보 탐지 Lambda 워커입니다. 이미지를 수정하지 않고 좌표만 반환합니다. 설계는 `docs/04-detection-pipeline.md`, 입출력은 `docs/06-lambda-contract.md`를 따릅니다.

## 개발 환경

Python 3.10 가상환경을 씁니다 (onnxruntime 휠 호환).

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python -m pip install -r lambda-worker/requirements.txt pytest ruff
.\.venv\Scripts\python -m pytest lambda-worker
```

## 모델 파일

모델 바이너리(`*.onnx`, OCR 모델 등)는 커밋하지 않습니다. `lambda-worker/models/`는 `.gitignore` 대상이고, 경로는 환경변수 `MODEL_DIR`(기본값 `lambda-worker/models`)로 바꿉니다. 모델을 레포에 둘지 빌드 시 받을지는 팀이 아직 정하지 않았습니다.

### NER (KoELECTRA-small-v3-modu-ner, INT8)

PyTorch는 변환 스크립트에서만 필요하므로 별도 가상환경을 씁니다.

```powershell
py -3.10 -m venv .venv-export
.\.venv-export\Scripts\python -m pip install -r scripts/requirements-export.txt --extra-index-url https://download.pytorch.org/whl/cpu
.\.venv-export\Scripts\python scripts/export_ner_onnx.py
```

`lambda-worker/models/ner/`에 `model_fp32.onnx`, `model_int8.onnx`(Lambda용, 약 15MB), `tokenizer.json`, `id2label.json`이 생깁니다. PyTorch 없이 동작하는지는 아래로 확인합니다.

```powershell
.\.venv\Scripts\python scripts/smoke_ner_onnx.py
```

### 얼굴 탐지 (YuNet)

`face_detection_yunet_2023mar.onnx`(약 230KB, OpenCV Zoo)를 `lambda-worker/models/face/`에 받습니다. 모델이 없으면 얼굴 탐지는 `FileNotFoundError`를 내고, 관련 테스트는 skip됩니다.

```powershell
New-Item -ItemType Directory -Force lambda-worker/models/face | Out-Null
Invoke-WebRequest -Uri "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx" -OutFile lambda-worker/models/face/face_detection_yunet_2023mar.onnx
```

SHA-256: `8F2383E4DD3CFBB4553EA8718107FC0423210DC964F9F4280604804ED2552FA4`

### NER 추론 시간 측정

```powershell
.\.venv\Scripts\python scripts/bench_ner.py
```
