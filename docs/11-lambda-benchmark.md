# 11. Lambda 탐지 성능 측정

배포한 탐지 Lambda `kusj-dl-18-detect-worker`(us-east-1)에서 처리 시간과 메모리를 잰 결과입니다(이슈 #26). 목표치는 [01. 요구사항](./01-requirements.md) NFR-6입니다. 이 결과로 NFR-6을 갱신했습니다.

## 1. 측정 환경

| 항목 | 값 |
| :--- | :--- |
| 함수 | `kusj-dl-18-detect-worker`, `python3.12`, `arm64`, 3,008MB, 60초 |
| 환경 변수 | `MODEL_DIR=/var/task/models`, `ORT_NUM_THREADS=2` |
| 코드 | `dev`의 워커(#18~#23, #25, #27). `scripts/build_lambda_zip.ps1`로 빌드 |
| 패키지 | onnxruntime 1.27.0, opencv-python-headless 4.10.0.84, pypdfium2, tokenizers, rapidocr. 압축 해제 242.2MiB, zip 96.0MiB |
| 모델 | NER KoELECTRA INT8, RapidOCR PP-OCRv5 검출 mobile + 한국어 인식 mobile, YuNet |
| 측정 방법 | `scripts/bench_lambda.py`. 케이스마다 환경 변수 `BENCH_NONCE`를 바꿔 새 실행 환경을 만든 뒤 Cold 1회, 이어서 Warm 3회 호출. `aws lambda invoke --log-type Tail`의 `REPORT` 줄 사용. 끝나면 `BENCH_NONCE`를 지움 |
| 측정일 | 2026-12-10 |

### 데이터 (모두 가상)

| 케이스 | 내용 | 파일 / 페이로드 |
| :--- | :--- | ---: |
| 이미지 | #41 데이터셋 `01_shipping_label.png`(900x600, 이름·전화·주소·QR·바코드) | 15KB / 20KB |
| 4MB 페이로드 | 같은 송장을 3배로 키우고 잡음을 넣은 JPEG(2700x1800) | 3.4MB / 4.5MB |
| 전자 PDF | 텍스트 4줄(전화·이메일·카드) 1쪽 | 1.4KB / 1.9KB |
| 스캔 PDF 1쪽 | 송장 이미지를 넣은 텍스트 없는 쪽 1개 | 21KB / 29KB |
| 스캔 PDF 10쪽 | 같은 쪽 10개 | 25KB / 33KB |
| 혼합 PDF | #41 `05_hybrid_doc.pdf`(1쪽 전자, 2쪽 스캔 영수증) | 1.4MB / 1.9MB |
| 암호 PDF | AES-256 사용자 암호 | 1.4KB |
| 11쪽 PDF | 텍스트 1줄씩 11쪽 | 4.2KB |

## 2. 결과

`Duration`은 핸들러 실행 시간, `Init`은 Cold Start 초기화(모듈 로드와 모델 3종 미리 읽기) 시간입니다. Cold의 총 지연은 대략 Init + Duration입니다.

| 케이스 | Cold Init | Cold Duration | Warm Duration (3회) | Warm 중앙값 | Max Memory | 결과 |
| :--- | ---: | ---: | :--- | ---: | ---: | :--- |
| 이미지 900x600 | 2,972ms | 1,404ms | 1,288 / 1,284 / 1,316ms | 1,288ms | 478MB | NAME, PHONE, ADDRESS, CODE 2 |
| 4MB 페이로드 이미지 | 3,007ms | 3,268ms | 3,125 / 3,097 / 3,081ms | 3,097ms | 952MB | 같음 |
| 전자 PDF 1쪽 | 2,889ms | 182ms | 26 / 38 / 37ms | 37ms | 266MB | PHONE, EMAIL, CARD |
| 스캔 PDF 1쪽 | 2,848ms | 3,127ms | 2,881 / 2,886 / 2,930ms | 2,886ms | 931MB | NAME, PHONE, ADDRESS, CODE 2 |
| 스캔 PDF 10쪽 | 2,906ms | 27,822ms | 27,320 / 27,147 / 27,388ms | 27,320ms (쪽당 2,732ms) | 935MB | 쪽마다 같은 5건 |
| 혼합 PDF 2쪽 | 2,842ms | 3,171ms | 2,902 / 2,915 / 2,891ms | 2,902ms | 888MB | PHONE 2, CARD |
| 암호 PDF | 2,869ms | 129ms | 4 / 4 / 4ms | 4ms | 264MB | `ENCRYPTED_PDF` |
| 11쪽 PDF | 2,820ms | 122ms | 2 / 2 / 2ms | 2ms | 266MB | `TOO_MANY_PAGES` |

- 응답은 모두 `docs/06` 구조였습니다. 스캔 10쪽 응답이 22KB로 가장 컸습니다(6MB 한도와 거리가 멂).
- 혼합 PDF는 거의 전부 스캔 쪽 시간입니다(전자 쪽은 수십 ms).
- 같은 설정이라도 실행 환경마다 처리 시간이 달랐습니다. 4MB 이미지의 Warm 중앙값은 이전 측정(이미지 전용 빌드, 2.1절)에서 1.8~2.0초, 이번에는 3.1초였습니다.

### 2.1 이전 측정 (이미지 전용 빌드, 참고)

PDF 라이브러리를 넣기 전(#25 결정 전) 이미지 전용 빌드로 잰 값입니다. 같은 코드 경로(OCR, NER, YuNet)라 이미지 수치는 비교할 수 있습니다.

| 케이스 | Warm Duration | Max Memory |
| :--- | :--- | ---: |
| 이미지 900x600 | 1,297 / 1,266 / 1,217ms | 494MB |
| 4MB 페이로드 | 1,821 / 1,839 / 1,974ms | 917MB |
| 스캔 한 쪽 대용(200 DPI 래스터를 이미지로) | 2,883 / 2,792 / 2,791ms | 913MB |

### 2.2 NFR-6과 비교

| 항목 | 목표 | 측정(Warm) | 판단 |
| :--- | :--- | :--- | :--- |
| 이미지 1장 | 5초 | 1.3초(작은 이미지) ~ 3.1초(4MB) | 충족 |
| 전자 PDF 쪽 | 쪽당 3초 | 0.04초 | 충족, 큰 여유 |
| 스캔 PDF 쪽 | 쪽당 3초 | 2.73~2.89초 | 충족, 여유 작음(5~10%) |
| 스캔 PDF 10쪽 | 30초(쪽당 3초) | 27.3초 | 충족. 60초 타임아웃 대비 약 46% |
| Cold Start 추가 지연 | - | Init 2.8~3.0초 | 목표는 Warm 기준 |

### 2.3 `ORT_NUM_THREADS` 튜닝

같은 페이로드를 설정마다 새 실행 환경에서 6회 호출(첫 회는 Cold)하고 Warm 5회의 중앙값을 비교했습니다(이미지 전용 빌드).

| 페이로드 | 1 | 2 | 3 | 4 |
| :--- | ---: | ---: | ---: | ---: |
| 이미지(송장) | 859ms, 1,542ms | 1,270ms, 1,270ms | - | 1,639ms |
| 스캔 한 쪽 대용 | 1,935ms, 3,340ms, 3,293ms | 2,792ms, 2,752ms, 2,778ms | 3,375ms | - |

- 1스레드는 실행 환경에 따라 가장 빠르기도, 가장 느리기도 했습니다. 2스레드는 환경이 바뀌어도 값이 일정했습니다.
- 3~4스레드는 일관되게 느렸습니다(3,008MB에 배정되는 vCPU가 약 2개라 경합으로 보입니다).
- **결론: `ORT_NUM_THREADS=2`를 유지합니다.**

### 2.4 로그 점검

모든 호출에서 `--log-type Tail`로 받은 로그(최대 4KB)를 정규식으로 검사했습니다. 전화번호, 주민등록번호, 이메일, 카드번호 형태, 데이터셋의 가상 이름·주소, 200자 이상 Base64 문자열이 **한 건도 없었습니다**. 로그에 남는 것은 다음뿐입니다.

- onnxruntime의 cpuinfo 경고(Lambda ARM64에서 `/sys/devices/system/cpu/possible`을 읽지 못함. 1.27.0에서는 경고만 남음)
- RapidOCR의 모델 경로 로그(`Using /var/task/models/ocr/...`, 로컬 모델 사용 확인)
- 오류일 때 `detect_failed error_class=<클래스명> error_code=<코드>`
- `START`, `END`, `REPORT`

## 3. 제안 (변경하지 않음)

| 항목 | 제안 | 근거 |
| :--- | :--- | :--- |
| 메모리 | 3,008MB 유지 | 최대 사용 952MB. 메모리를 줄이면 vCPU도 줄어 OCR이 느려집니다. 계정 한도상 늘릴 수 없습니다 |
| 타임아웃 | 60초 유지 | 스캔 10쪽 Warm 27.3초, Cold 30.7초(Init 포함). 실행 환경 편차(이미지에서 최대 약 1.7배)를 감안해도 약 46초라 60초 안입니다. EC2의 boto3 `read_timeout` 75초(`docs/06`)도 그대로 둡니다 |
| 스캔 쪽 시간 여유 | 스캔 쪽 3초 목표의 여유가 5~10%뿐입니다. 느린 실행 환경에서는 넘을 수 있어, 넘는 사례가 나오면 스캔 래스터 DPI를 150으로 낮추는 안을 검토합니다(좌표 변환은 `×72/DPI`라 계약 변경 없음) | 2.2절 |
| `ORT_NUM_THREADS` | 2 유지 | 2.3절 |
| onnxruntime | 1.27.0 고정 | 1.25 이하는 Lambda ARM64에서 프로세스가 중단되고, 1.29 이상은 기본 텔레메트리가 켜집니다(#25) |

## 4. 재현

```powershell
# 빌드와 배포(#25, #8). pip 23 이상인 Python이 필요하다.
powershell -NoProfile -File scripts/build_lambda_zip.ps1 -Python <Python 3.12+ 경로>
powershell -NoProfile -File infra/scripts/deploy-lambda.ps1 -ZipPath lambda-worker/build/lambda-worker.zip
# 측정. 결과 JSON에는 유형별 개수와 시간만 들어간다.
.\.venv\Scripts\python scripts/bench_lambda.py --cases image,payload4mb,pdf_electronic,pdf_scanned1,pdf_scanned10,pdf_hybrid,pdf_encrypted,pdf_11pages --warm 3 --out bench.json
```

`bench_lambda.py`는 Cold Start를 만들려고 환경 변수 `BENCH_NONCE`를 추가하고, 측정이 끝나면 지웁니다.
