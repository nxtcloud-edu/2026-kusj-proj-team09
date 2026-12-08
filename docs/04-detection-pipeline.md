# 04. 탐지·마스킹 파이프라인

Lambda 워커 안에서 일어나는 처리를 설명합니다. 입출력 형식은 [06. Lambda 내부 계약](./06-lambda-contract.md)을 따릅니다.

## 1. 전체 흐름

```mermaid
flowchart TD
    IN[입력 파일] --> T{파일 유형}
    T -- 이미지 --> IMG[이미지 파이프라인]
    T -- PDF --> P[페이지별 텍스트 길이 검사]
    P -- 20자 이상 --> EL[전자 페이지<br/>rawdict 글자 좌표]
    P -- 20자 미만 --> SC[스캔 페이지<br/>200 DPI 래스터화]
    SC --> IMG
    IMG --> OCR[RapidOCR 글자 박스]
    OCR --> DET[3단계 텍스트 탐지]
    EL --> DET
    IMG --> FACE[YuNet 얼굴 · QR/바코드]
    DET --> F{선택한 유형인가}
    FACE --> F
    F -- 예 --> M[마스킹 적용]
    F -- 아니오 --> C[후보로만 반환]
    M --> OUT[S3 저장 + 결과 반환]
    C --> OUT
```

## 2. 하이브리드 PDF 분기

한 PDF 안에 전자 페이지와 스캔 페이지가 섞여 있는 경우가 많아서 파일 단위가 아니라 **페이지 단위**로 판별합니다.

| 구분 | 판별 기준 | 처리 |
| :--- | :--- | :--- |
| 전자 페이지 | `page.get_text("text").strip()` 길이 20자 이상 | `rawdict`의 글자 좌표로 `add_redact_annot` 등록 후 `apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS)`. 텍스트와 겹치는 배경 이미지 픽셀도 지움 |
| 스캔 페이지 | 20자 미만 | 200 DPI로 래스터화 → 이미지 파이프라인으로 마스킹 → 마스킹된 이미지만 새 PDF 페이지에 삽입. 원본 이미지 오브젝트를 재사용하지 않음 |

`pipeline_mode`는 전 페이지가 전자면 `ELECTRONIC_PDF`, 전부 스캔이면 `SCANNED_PDF`, 섞여 있으면 `HYBRID_PDF`, 이미지 파일이면 `IMAGE`입니다.

PDF를 열기 전에 다음을 검사합니다.

| 상황 | 오류 코드 |
| :--- | :--- |
| 암호가 걸린 PDF | `ENCRYPTED_PDF` |
| 10페이지 초과 | `TOO_MANY_PAGES` |
| 열 수 없는 파일 | `CORRUPTED_FILE` |

## 3. 모델 스택

GPU가 없는 Lambda에서 PyTorch 없이 ONNX Runtime과 OpenCV만으로 추론합니다.

| 역할 | 모델 | 크기·속도 | 최적화 |
| :--- | :--- | :--- | :--- |
| OCR | RapidOCR 3.x + PP-OCRv5 한국어 모바일 | 약 10MB, 장당 0.5~2초 | Docker 빌드 시 모델을 미리 넣어 읽기 전용 파일시스템 오류 방지. `use_cls=False` |
| NER | KoELECTRA-small-v3-modu-ner (INT8 ONNX) | 약 15MB, 문장당 수 ms | 로컬에서 ONNX 변환과 `QUInt8` 동적 양자화를 1회 수행. Rust 기반 `tokenizers`만 탑재 |
| 얼굴 | YuNet (`face_detection_yunet_2023mar.onnx`) | 약 230KB, 장당 10~50ms | OpenCV `FaceDetectorYN` |
| QR·바코드 | OpenCV `QRCodeDetector`, `barcode_BarcodeDetector` | 추가 모델 없음 | 영역만 사용하고 디코딩 내용은 버림 |

### Lambda 런타임 설정

| 항목 | 값 | 이유 |
| :--- | :--- | :--- |
| 아키텍처 | ARM64 (Graviton2) | x86 대비 실행 비용 약 20% 절감, NEON 벡터 연산 |
| 메모리 | 3,008MB | 메모리에 비례해 vCPU가 늘어남 |
| 타임아웃 | 60초 | 10페이지 스캔 PDF 기준 |
| 스레드 | `ORT_NUM_THREADS=2`, `inter_op_num_threads=1` | 스레드 경합 방지 |

수치는 3주차 벤치마크 결과로 조정합니다 ([09. 테스트와 발표](./09-testing-and-demo.md)).

## 4. 3단계 텍스트 탐지

OCR 결과(또는 전자 PDF 텍스트)의 문자열과 좌표를 세 단계로 검사합니다. 세 단계 결과는 문자 구간 기준으로 병합하고, 겹치면 하나로 합칩니다.

### 4.1 1단계: 정규식과 형식 검증

| 유형 | 검증 |
| :--- | :--- |
| `RRN` | 생년월일 월 01~12, 일 01~31, 성별 코드 1~8 (외국인등록번호 포함). `rrn_mode=BACK_ONLY`면 뒷자리 7자리 구간만 반환 |
| `PHONE` | 휴대폰, 지역번호, 대표번호 형식 |
| `EMAIL` | 이메일 형식 |
| `CARD` | 16자리 + Luhn 검사 |
| `ACCOUNT` | 숫자·하이픈 패턴. 2단계 앵커와 결합해 오탐을 줄임 |
| `BIRTH_DATE` | 날짜 패턴. `생년월일`, `생일`, `출생` 앵커가 있을 때만 |

### 4.2 2단계: 앵커 키워드 공간 탐색

`성명`, `받는분`, `수령인`, `주소`, `배송지`, `계좌번호`, `연락처` 같은 라벨을 찾고 라벨에 연결된 값을 대상 유형으로 분류합니다.

- 같은 박스 안에 `라벨: 값` 형태로 붙어 있으면 콜론 뒤 값 구간만 추출합니다.
- 표나 송장처럼 라벨과 값이 다른 박스에 있으면, 앵커 박스와 Y 중심 차이가 `0.6 × 높이` 이내이면서 오른쪽에 가장 가까운 박스를 선택합니다.

### 4.3 3단계: KoELECTRA NER

앵커가 없는 자유 문장(메신저 캡처 등)에서 인명 `PS` → `NAME`, 지명 `LC` → `ADDRESS`를 추출합니다.

- 신뢰도 0.78 이상만 사용합니다.
- 토크나이저 `offsets`로 원본 문자열의 `[start, end)` 구간을 계산합니다.

## 5. 좌표 매핑과 마스킹

### 5.1 CTC 글자 좌표

문자 수 비율로 선형 보간하면 자간, 띄어쓰기, 폰트 크기 변화에 취약합니다. RapidOCR을 `return_word_box=True`, `return_single_char_box=True`로 호출하면, CTC 디코더가 글자별로 발화한 특징 열 위치를 원래 4점 좌표계로 역투영한 글자 박스를 줍니다.

CTC 출력에서 공백이 빠져 인덱스가 밀리는 문제는 원문 문자열 기준 커서 탐색(`line_text.find`)으로 구간과 글자 박스를 맞춥니다.

### 5.2 다각형 단색 채우기

1. 탐지 구간에 속한 글자 박스를 모읍니다.
2. `cv2.minAreaRect`로 기울어진 최소 외접 사각형으로 합칩니다.
3. CTC 경계 오차를 보완하기 위해 단변(추정 폰트 높이)의 12%만큼 여백을 넓힙니다.
4. `cv2.fillPoly`로 검은색 단색 채우기를 합니다.

비스듬히 찍힌 문서에서도 인접 줄을 침범하지 않고 가릴 수 있습니다.

### 5.3 결과 저장

- 이미지: 새 PNG로 재인코딩해 EXIF 제거
- PDF: `garbage=4`, 메타데이터 제거 후 저장
- 스캔 페이지 좌표는 PDF 포인트로 변환해 반환 ([05. REST API 좌표계](./05-api.md#13-좌표계))

## 6. 유형 필터링과 후보

모든 유형을 탐지한 뒤 `mask_types`에 포함된 유형만 마스킹합니다. 나머지는 `masked: false`인 후보로 좌표만 반환합니다. 반자동 보정을 위해 단어 단위 텍스트 박스 좌표(`text_boxes`)도 함께 반환하되 텍스트 내용은 넣지 않습니다.

## 7. 보정 적용 (`APPLY_EDITS`)

| 파일 | 도형 | 적용 방식 |
| :--- | :--- | :--- |
| 이미지 | `POLYGON`, `RECT` | `cv2.fillPoly` 검은색 |
| 이미지 | `STROKE` | `cv2.polylines(thickness=width)` 검은색 |
| PDF | `POLYGON`, `RECT` | `fitz.Quad`로 변환해 `add_redact_annot` |
| PDF | `STROKE` | 선분마다 폭 `width`의 Quad로 나눠 `add_redact_annot` |

PDF는 모든 Quad를 등록한 뒤 `apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS)`를 실행하고 `garbage=4`로 저장합니다. 전자 페이지는 텍스트가, 스캔 페이지는 이미지 픽셀이 지워집니다.
