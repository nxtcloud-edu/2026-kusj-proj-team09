# 11. Lambda 탐지 성능 측정

배포한 탐지 Lambda `kusj-dl-18-detect-worker`(us-east-1)에서 처리 시간과 메모리를 잰 결과입니다(이슈 #26). 목표치는 [01. 요구사항](./01-requirements.md) NFR-6(Warm 기준 이미지 1장 5초, PDF 페이지당 3초)입니다.

> **이번 측정은 부분 측정입니다.** PDF 라이브러리(PyMuPDF)를 넣으면 zip 압축 해제 크기가 250MB 한도를 넘어(#25, PR #93) PDF 처리 코드를 배포하지 못했습니다. 그래서 PDF 라이브러리를 뺀 **이미지 전용 빌드**로 이미지를 재고, 스캔 PDF 쪽당 비용은 200 DPI로 래스터한 한 쪽을 이미지로 보내 대신 쟀습니다. 전자 PDF, 스캔 PDF 10쪽, 혼합 PDF의 실측은 #25가 결정된 뒤 다시 합니다.

## 1. 측정 환경

| 항목 | 값 |
| :--- | :--- |
| 함수 | `kusj-dl-18-detect-worker`, `python3.12`, `arm64`, 3,008MB, 60초 |
| 환경 변수 | `MODEL_DIR=/var/task/models`, `ORT_NUM_THREADS=2` |
| 코드 | `dev`의 워커(#18~#23) + PR #93의 빌드 스크립트·모델 경로 설정 |
| 패키지 | onnxruntime 1.27.0, opencv-python-headless 5.1, numpy 2.x, tokenizers, rapidocr 3.10. **PyMuPDF 제외**. 압축 해제 243.6MiB, zip 98MiB |
| 모델 | NER KoELECTRA INT8, RapidOCR PP-OCRv5 검출 mobile + 한국어 인식 mobile, YuNet |
| 측정 방법 | `scripts/bench_lambda.py`. 케이스마다 환경 변수 `BENCH_NONCE`를 바꿔 새 실행 환경을 만든 뒤 Cold 1회, 이어서 Warm 3회 호출. `aws lambda invoke --log-type Tail`의 `REPORT` 줄 사용 |
| 데이터 | 가상 데이터만. #41 데이터셋 `01_shipping_label.png`(900x600), 같은 이미지를 3배로 키우고 잡음을 넣은 JPEG(3.4MB), 스캔 PDF 한 쪽의 200 DPI 래스터(1654x2339 PNG) |
| 측정일 | 2026-12-10 |

## 2. 결과

`Duration`은 핸들러 실행 시간, `Init`은 Cold Start 초기화(모듈 로드와 모델 3종 미리 읽기) 시간입니다. Cold의 총 지연은 대략 Init + Duration입니다.

| 케이스 | 파일 | Cold Init | Cold Duration | Warm Duration (3회) | Max Memory |
| :--- | ---: | ---: | ---: | :--- | ---: |
| 이미지(송장 900x600) | 15KB | 3,035ms | 1,438ms | 1,297 / 1,266 / 1,217ms | 494MB |
| 4MB 페이로드(JPEG 2700x1800) | 3.4MB (페이로드 4.5MB) | 2,481ms | 2,155ms | 1,821 / 1,839 / 1,974ms | 917MB |
| 스캔 PDF 한 쪽 대용(200 DPI 래스터) | 85KB | 3,116ms | 3,014ms | 2,883 / 2,792 / 2,791ms | 913MB |
| 전자 PDF | 1.4KB | 2,996ms | 6ms | 4 / 5 / 4ms | 260MB |

- 전자 PDF는 PDF 라이브러리가 없어 `WORKER_ERROR`로 끝난 시간입니다(측정값 아님). 로그에는 `detect_failed error_class=ModuleNotFoundError error_code=WORKER_ERROR`만 남았습니다.
- 이미지 응답은 `docs/06` 구조와 같았습니다: `pipeline_mode=IMAGE`, `by_type={NAME:1, PHONE:1, ADDRESS:1, CODE:2}`, 텍스트 박스 12개, 응답 2.4KB.
- 같은 설정이라도 실행 환경마다 처리 시간이 크게 달랐습니다. 같은 이미지의 Warm 중앙값이 환경에 따라 0.86초~1.6초였습니다.

### 2.1 NFR-6과 비교

| 항목 | 목표 | 측정 | 판단 |
| :--- | :--- | :--- | :--- |
| 이미지 1장 (Warm) | 5초 | 1.2~2.0초 (4MB 포함) | 충족 |
| 이미지 1장 (Cold, Init 포함) | - | 약 4.5초 | 목표는 Warm 기준. Cold도 5초 안 |
| 스캔 PDF 페이지당 (Warm) | 3초 | 약 2.8초 (래스터 비용 제외 추정) | 경계선. 래스터(쪽당 수십 ms)를 더하면 거의 3초 |
| 스캔 PDF 10쪽 | 60초 타임아웃 | 약 28~34초 추정 | 타임아웃 안이지만 여유 절반 |
| 전자 PDF 페이지당 | 3초 | 미측정 | #25 결정 후 측정 |

### 2.2 `ORT_NUM_THREADS` 튜닝

같은 페이로드를 설정마다 새 실행 환경에서 6회 호출(첫 회는 Cold)하고 Warm 5회의 중앙값을 비교했습니다.

| 페이로드 | 1 | 2 | 3 | 4 |
| :--- | ---: | ---: | ---: | ---: |
| 이미지(송장) | 859ms, 1,542ms | 1,270ms, 1,270ms | - | 1,639ms |
| 스캔 한 쪽 대용 | 1,935ms, 3,340ms, 3,293ms | 2,792ms, 2,752ms, 2,778ms | 3,375ms | - |

- 1스레드는 실행 환경에 따라 가장 빠르기도, 가장 느리기도 했습니다. 2스레드는 환경이 바뀌어도 값이 일정했습니다.
- 3~4스레드는 일관되게 느렸습니다(3,008MB에 배정되는 vCPU가 약 2개라 경합으로 보입니다).
- **결론: `ORT_NUM_THREADS=2`를 유지합니다.** 바꾸지 않았습니다.

### 2.3 로그 점검

모든 호출에서 `--log-type Tail`로 받은 로그(최대 4KB)를 정규식으로 검사했습니다. 전화번호, 주민등록번호, 이메일, 카드번호 형태, 데이터셋의 가상 이름·주소, 200자 이상 Base64 문자열이 **한 건도 없었습니다**. 로그에 남는 것은 다음뿐입니다.

- onnxruntime의 cpuinfo 경고(Lambda ARM64에서 `/sys/devices/system/cpu/possible`을 읽지 못함. 1.27.0에서는 경고만 남음)
- RapidOCR의 모델 경로 로그(`Using /var/task/models/ocr/...`, 로컬 모델 사용 확인)
- 오류일 때 `detect_failed error_class=<클래스명> error_code=<코드>`
- `START`, `END`, `REPORT`

## 3. 제안 (변경하지 않음)

| 항목 | 제안 | 근거 |
| :--- | :--- | :--- |
| 메모리 | 3,008MB 유지 | 최대 사용 917MB. 메모리를 줄이면 vCPU도 줄어 OCR이 느려집니다. 계정 한도상 늘릴 수 없습니다 |
| 타임아웃 | 60초 유지, 스캔 10쪽 실측 후 재검토 | 스캔 10쪽 추정 28~34초. 실행 환경 편차(최대 약 1.7배)를 감안하면 최악 약 55초라 여유가 작습니다. 넘는다면 스캔 쪽 래스터 DPI를 150으로 낮추는 안을 검토합니다 |
| NFR-6 | 이미지 5초는 유지. PDF는 "전자 페이지 1초, 스캔 페이지 3초"로 나누는 안 | 스캔 쪽은 OCR 때문에 3초에 붙어 있습니다. 전자 쪽은 OCR이 없어 훨씬 빠를 것으로 봅니다(로컬 Windows 측정: 전자 PDF 1쪽 약 0.4초, 첫 호출 포함) |
| `ORT_NUM_THREADS` | 2 유지 | 2.2 참고 |
| onnxruntime | 1.27.0 고정 | 1.25 이하는 Lambda ARM64에서 프로세스가 중단되고, 1.29 이상은 기본 텔레메트리가 켜집니다(#25) |

`docs/01`의 NFR-6 수치는 PDF 실측 전이라 바꾸지 않았습니다.

## 4. 재현

```powershell
# 빌드와 배포(#25, #8). pip 23 이상인 Python이 필요하다.
powershell -NoProfile -File scripts/build_lambda_zip.ps1 -Python <Python 3.12+ 경로>
powershell -NoProfile -File infra/scripts/deploy-lambda.ps1 -ZipPath lambda-worker/build/lambda-worker.zip
# 측정. 결과 JSON에는 유형별 개수와 시간만 들어간다.
.\.venv\Scripts\python scripts/bench_lambda.py --cases image,payload4mb,scan_page_proxy,pdf_electronic,pdf_scanned10,pdf_hybrid --warm 3 --out bench.json
```

`bench_lambda.py`는 Cold Start를 만들려고 환경 변수 `BENCH_NONCE`를 추가합니다. 측정이 끝나면 `MODEL_DIR`, `ORT_NUM_THREADS`만 남기고 지웁니다.
