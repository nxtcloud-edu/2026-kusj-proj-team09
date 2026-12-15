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

## Lambda zip 패키지 (이슈 #25)

ECR을 쓸 수 없어 zip으로 배포합니다. ARM64, `python3.12`, 압축 해제 한도 250MB(262,144,000바이트)입니다. Layer는 만들지 않습니다.

```powershell
# 모델 준비: OCR와 YuNet은 아래 스크립트, NER은 위의 export 스크립트
.\.venv\Scripts\python scripts/fetch_models.py
# 빌드: ARM64 휠 설치 → 정리 → 코드·모델 포함 → 크기 내역 → 250MB 검사 → zip
powershell -NoProfile -File scripts/build_lambda_zip.ps1
# 배포(#8)
powershell -NoProfile -File infra/scripts/deploy-lambda.ps1 -ZipPath lambda-worker/build/lambda-worker.zip
```

- 결과는 `lambda-worker/build/`(커밋하지 않음)에 만들어집니다. 250MB를 넘으면 zip을 만들지 않고 패키지별 크기 내역과 함께 실패합니다.
- 모델은 zip의 `models/`(`MODEL_DIR=/var/task/models`)에 들어갑니다: `ner/`(INT8만), `face/`, `ocr/`(검출·인식). RapidOCR는 로컬 모델 경로를 직접 받아 런타임에 내려받거나 쓰지 않습니다(`/var/task`는 읽기 전용).
- 정리 대상: 추론에 필요 없는 패키지(sympy, huggingface_hub 등), 테스트, `__pycache__`, `*.pyi`, 헤더, RapidOCR 기본 모델(미사용).
- 정리 규칙은 `-PruneOnly <site-packages 사본>`으로 적용해 로컬 테스트가 그대로 통과하는지 확인할 수 있습니다.
- Lambda 환경(`AWS_LAMBDA_FUNCTION_NAME`)에서는 모듈 로드 시 NER, OCR, YuNet 모델을 미리 읽습니다(Init 구간).

### onnxruntime 버전 (Lambda ARM64)

`requirements.txt`는 Python 3.11 이상(Lambda `python3.12`)에서 `onnxruntime==1.27.0`을 고정합니다.

- 1.17~1.25: Lambda ARM64에서 `/sys/devices/system/cpu/possible`을 읽지 못해 cpuinfo 초기화가 실패하고 `DefaultLogger` 예외로 프로세스가 중단됩니다(1.17.3, 1.18.1, 1.19.2, 1.20.1, 1.22.1, 1.23.2, 1.24.3, 1.25.1 실측). 관련 이슈: [microsoft/onnxruntime#10038](https://github.com/microsoft/onnxruntime/issues/10038).
- 1.27.0: 경고만 남기고 정상 동작(실측).
- 1.29 이상: 기본 텔레메트리가 켜져 있어(실행 로그에 텔레메트리 기기 ID 저장 시도) 개인정보 서비스에는 쓰지 않습니다.
- 로컬 Python 3.10 환경은 1.27을 설치할 수 없어 호환되는 최신 버전을 씁니다.

빌드에는 pip 23 이상이 필요합니다(pip 22는 `--target` 설치에서 Requires-Python을 실행 중인 Python으로 검사함). 예: `-Python C:\...\Python312\python.exe`.

### PDF 라이브러리 (pypdfium2)

PDF 글자 좌표, 래스터(200 DPI), 암호·쪽수 검사는 pypdfium2(pdfium, Apache-2.0/BSD)로 합니다. 예전에 쓰던 PyMuPDF는 Lambda zip 압축 해제 한도(250MB)를 넘겨(#25: PyMuPDF 포함 298.2MiB) 뺐습니다. PyMuPDF는 `requirements-dev.txt`에만 남아 테스트용 PDF를 만들고 좌표 기준값을 독립적으로 계산하는 데 씁니다(워커 코드와 배포 패키지에는 없음).

좌표 검증은 `tests/test_pdf_coords.py`가 PDF.js(`getTextContent` + `viewport.transform`)와 비교합니다. node가 있으면 아래로 준비합니다.

```powershell
npm ci --prefix lambda-worker/tests/pdfjs_check
```

### opencv-python-headless 버전

`opencv-python-headless==4.10.0.84`로 고정합니다. 5.x는 압축 해제 크기가 약 10MiB 더 커서(5.1.0: `cv2` 36.4 + libs 45.7MiB, 4.10: 39.0 + 33.2MiB) 패키지가 250MB를 넘습니다(252.1MiB). 4.10에도 `FaceDetectorYN`, `barcode_BarcodeDetector`가 있고 전체 테스트가 같게 통과합니다.

탐지 결과를 화면으로 확인하는 로컬 데모는 [scripts/detect_demo/README.md](../scripts/detect_demo/README.md)를 봅니다.
