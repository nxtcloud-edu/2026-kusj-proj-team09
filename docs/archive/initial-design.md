> **보관용 문서**: 프로젝트 초기에 작성한 기술 설계 원본입니다. 요구사항이 확정되면서 API, DB, IAM, 보정 방식 등이 바뀌었습니다. 현재 설계는 [설계 문서 목록](../README.md)을 따릅니다.

# 하이브리드 개인정보 자동 마스킹 서비스 기획 및 설계서

본 문서는 **AWS S3** , **EC2** , **RDS** , **Lambda** 네 가지 클라우드 서비스를 유기적으로 결합하여, 한국어 문서와 이미지 속 개인정보를 원본 저장 없이 안전하게 비식별화하는 웹 서비스의 전체 기획, 아키텍처 설계, 구현 방식, 팀 태스크 분할을 정의한다.

---

## 1. 서비스 기획 개요

### 1.1 프로젝트 배경 및 문제 정의
개인 사용자가 중고거래 영수증, 택배 송장, 부동산 계약서, 증명서, 신분증 사본을 타인에게 공유하거나 온라인에 올릴 때 개인정보 노출 위험이 크다. 그러나 기존 시장은 다음과 같은 공백을 가진다.

* **기업용 비식별화 솔루션** : 공공기관과 금융권의 대량 문서를 처리하는 고가의 엔터프라이즈 제품 위주로, 일반 개인이 가볍게 사용하기 어렵다.
* **기존 개인용 앱** : 갤러리 기본 편집이나 모자이크 앱은 얼굴만 자동 탐지하거나 사용자가 손가락으로 직접 문질러야 하며, 한국어 문서 내 주민등록번호, 주소, 이름, 전화번호를 자동으로 가려주는 가벼운 웹 서비스가 부재하다.
* **클라우드 보안 신뢰 문제** : 민감한 신분증이나 계약서를 외부 서버에 올릴 때 원본 파일이 서버 디스크에 남거나 해외 AI API 로 전송되어 유출될 수 있다는 우려가 크다.

### 1.2 핵심 가치 제안
* **원본 무저장 메모리 처리** : 사용자가 올린 원본 파일은 서버 디스크나 **S3** 에 단 1바이트도 기록하지 않고 **Lambda** 의 휘발성 메모리 (RAM) 내에서만 마스킹한 뒤 즉시 파기한다.
* **페이지 단위 하이브리드 정밀 마스킹** : 전자 PDF 는 내부 텍스트 스트림을 물리적으로 영구 삭제하고, 스캔 PDF 와 스마트폰 사진은 경량 한국어 OCR , 문맥 기반 개체명 인식 (NER) , 얼굴 탐지 모델을 결합해 복구 불가능한 단색 다각형으로 덮어쓴다.
* **사용자 수동 보정 지원** : AI 미탐 가능성을 보완하기 위해 마스킹 결과와 탐지 좌표를 프론트엔드 Canvas 에 제공하여 사용자가 누락 영역을 직접 드래그해 추가 가림 처리한 뒤 최종 다운로드하도록 설계한다.

### 1.3 타겟 사용자 및 주요 사용 시나리오
* **중고거래 및 커뮤니티 이용자** : 영수증, 보증서, 택배 송장의 성명, 전화번호, 상세 주소를 즉시 가려 업로드하려는 사용자
* **개인 서류 제출자** : 부동산 계약서, 주민등록등본, 통장 사본, 신분증 사본에서 불필요한 주민등록번호 뒷자리나 계좌번호, 증명사진을 가려 전송하려는 사용자

---

## 2. 법적 컴플라이언스 및 보안 설계 원리

개인정보를 다루는 서비스는 기능 구현보다 법적 리스크를 아키텍처 수준에서 원천 방어하는 설계가 평가의 핵심이다.

| 법적 리스크 | 관련 근거 및 원리 | 아키텍처 및 코드 방어 대책 |
| :--- | :--- | :--- |
| **주민등록번호 무단 수집 및 보관** | 개인정보 보호법 제24조의2에 따라 법령 근거 없이는 사용자 동의가 있어도 주민등록번호 수집과 보관이 금지된다. | 원본 파일을 **EC2** 디스크와 **S3** 에 저장하지 않고 **RAM** 에서만 처리 후 즉시 참조 해제한다. OCR 원문 텍스트는 **RDS** 와 CloudWatch 로그에 절대 기록하지 않는다. |
| **개인정보 국외 이전** | 원본 이미지를 해외 상용 AI API 로 전송하면 국외 이전 고지 및 동의 의무가 발생하고 외부 학습 유출 우려가 생긴다. | 모든 AWS 리소스를 **서울 리전 (ap-northeast-2)** 에 고정하고, 외부 API 호출 없이 **Lambda** 컨테이너 내부에서 오픈소스 **ONNX** 모델을 CPU 로 직접 추론한다. |
| **안전성 확보조치 의무** | 개인정보 보호법 제29조에 따라 전송 및 저장 구간 암호화와 접근 통제를 적용해야 한다. | 전 구간 HTTPS (TLS) 를 강제하고, **S3** 버킷은 퍼블릭 액세스 전체 차단, **SSE-S3 (AES256)** 암호화, 5분 만료 **Presigned URL** , 24시간 수명 주기 자동 파기를 적용한다. |
| **AI 미탐에 따른 손해배상 분쟁** | 저화질이나 구겨진 문서에서 OCR 이 글자를 놓쳤을 때 사용자가 그대로 배포해 피해가 발생할 수 있다. | 약관에 자동 마스킹 보조 도구 면책 조항을 명시하고, 다운로드 전 프론트엔드 Canvas 미리보기에서 사용자가 최종 검수 및 수동 마스킹을 거치도록 강제한다. |

### RAM 기반 처리 시 3대 기술적 함정 방어 원리
1. **Lambda Warm Start 메모리 잔류 방지** : ONNX 모델 세션 객체만 핸들러 밖의 전역 변수에 캐싱하고, 사용자 파일 바이트와 OCR 결과 객체는 반드시 핸들러 내부의 지역 변수로만 다루며 `finally` 블록에서 명시적으로 삭제한다.
2. **임시 디스크 및 스왑 유출 방지** : 파일 경로 기반 입출력 대신 `io.BytesIO` 와 `np.frombuffer` 같은 메모리 버퍼 기반 API 만 사용한다. **EC2** 인스턴스는 스왑 메모리를 비활성화하여 메모리 내용이 디스크로 내려가는 현상을 막는다.
3. **에러 로그 및 메타데이터 잔류 방지** : 예외 발생 시 스택 트레이스에 텍스트 원문이나 Base64 페이로드가 찍히지 않도록 에러 클래스명과 오류 코드만 로깅한다. 마스킹된 이미지는 새 PNG 로 재인코딩해 GPS 등 **EXIF** 메타데이터를 제거하고, PDF 는 `scrub` 과 `garbage=4` 옵션으로 숨김 텍스트와 삭제 이력을 완전 파기한다.

---

## 3. 전체 시스템 아키텍처

### 3.1 AWS 4대 서비스 역할 분리 원리
단순히 모든 기능을 **EC2** 한 대에 몰아넣지 않고, **상시 대기 웹 제어 영역** 과 **일시적 고부하 격리 연산 영역** 을 분리하여 비용 효율, 보안 격리, 확장성을 동시에 확보한다.

| 서비스 | 담당 역할 | 아키텍처 선정 및 분리 근거 |
| :--- | :--- | :--- |
| **EC2** | 웹 프론트엔드 정적 서빙 (Nginx) 및 FastAPI 백엔드 API 서버 | 사용자 인증, 파일 매직 바이트 검증, 4MB 초과 이미지 리사이징, 작업 상태 조회 등 상시 응답이 필요한 제어 계층을 담당한다. |
| **Lambda** | 컨테이너 기반 하이브리드 PDF/이미지 개인정보 탐지 및 마스킹 워커 | OCR 과 AI 추론은 요청 시점에만 CPU 와 메모리를 집중 소모한다. 무상태 컨테이너로 분리해 동시 요청 시 자동 확장하고 실행 종료 후 원본 메모리를 격리 소멸한다. |
| **S3** | 마스킹이 완료된 안전한 결과 파일 전용 암호화 저장소 | 원본은 저장하지 않고 비식별화된 결과물만 `masked/` 경로에 보관하며, **Presigned URL** 로 백엔드 대역폭 부하 없이 클라이언트에 직접 전송한다. |
| **RDS** | PostgreSQL 기반 작업 이력, 파이프라인 모드, 상태 및 결과 키 관리 | 사용자별 처리 이력, `PROCESSING` / `COMPLETED` / `FAILED` 상태 추적, 마스킹 건수 통계를 정형 관계형 데이터로 일관성 있게 저장한다. |

### 3.2 End-to-End 데이터 처리 흐름
1. **업로드 및 1차 검증** : 클라이언트가 HTTPS 로 PDF 또는 이미지를 **EC2** 의 `POST /api/v1/mask` 엔드포인트에 업로드한다. **EC2** 는 디스크에 쓰지 않고 **RAM** 에서 파일 선두 매직 바이트 (`%PDF-` , PNG, JPEG) 를 검사한다.
2. **페이로드 상한 대응 리사이징** : AWS **Lambda** 동기 호출 요청 페이로드 상한은 6MB 이며 Base64 인코딩 시 약 33퍼센트 팽창한다. 따라서 바이너리 상한을 4MB 로 제한하고, 4MB 를 초과하는 고해상도 이미지는 **EC2** 메모리 내에서 장변 2,400px 이하 JPEG 로 즉시 축소한다.
3. **작업 상태 초기화** : **EC2** 가 고유 UUID 를 발급해 **RDS** 의 `masking_jobs` 테이블에 `PROCESSING` 상태로 행을 생성한다.
4. **Lambda 동기 호출 및 EC2 메모리 해제** : **EC2** 가 AWS 내부 암호화 통신으로 **Lambda** 를 동기 호출 (`RequestResponse`) 하고, 호출 직후 **EC2** 의 원본 바이트 변수 참조를 즉시 해제한다.
5. **하이브리드 분기 및 마스킹 수행** : **Lambda** 는 파일 유형과 PDF 페이지별 텍스트 밀도를 판별해 전자 PDF 경로 또는 이미지 OCR 경로로 분기 처리한다.
6. **결과물 S3 암호화 저장** : 마스킹이 완료된 안전한 결과 파일만 **S3** 버킷의 `masked/{job_id}.png` 또는 `.pdf` 경로에 `AES256` 암호화로 저장하고, 원본 메모리 변수를 파기한 뒤 메타데이터와 탐지 좌표 JSON 만 **EC2** 로 반환한다.
7. **RDS 완료 갱신 및 다운로드** : **EC2** 가 **RDS** 상태를 `COMPLETED` 로 갱신하고, 5분 만료 **S3 Presigned URL** 과 좌표 JSON 을 클라이언트에 응답한다.

### 3.3 네트워크 및 IAM 최소 권한 설계

| 리소스 | 네트워크 배치 및 보안 그룹 | IAM Role 최소 권한 |
| :--- | :--- | :--- |
| **EC2** | Public Subnet 배치. 인바운드 `443` (HTTPS) 및 관리자 IP 한정 `22` 만 개방. | 대상 **Lambda** 에 대한 `lambda:InvokeFunction` , 결과 **S3** 버킷 `masked/*` 에 대한 `s3:GetObject` (Presigned URL 서명용) 만 허용. |
| **RDS** | Private Subnet 배치. 인바운드 `5432` 포트를 **EC2** 보안 그룹에 대해서만 허용하여 외부 인터넷 접근 원천 차단. | 별도 IAM Role 불필요. DB 접속 정보는 **EC2** 환경 변수 또는 Secrets Manager 로 주입. |
| **Lambda** | AWS 관리형 VPC (기본) 에서 실행하여 NAT Gateway 비용 제거 및 Cold Start 최소화. **RDS** 직접 접속 없이 **EC2** 가 DB 갱신을 전담. | 결과 **S3** 버킷 `masked/*` 경로에 대한 `s3:PutObject` 및 CloudWatch 로그 쓰기 권한만 허용 (`s3:GetObject` 및 `s3:DeleteObject` 차단). |
| **S3** | 퍼블릭 액세스 4개 항목 전체 차단, 버킷 정책으로 TLS 미사용 요청 거부 (`aws:SecureTransport: false` Deny). | Lifecycle Rule 설정: `masked/` 접두사 객체 생성 후 1일 경과 시 영구 삭제. |

---

## 4. 핵심 기술 및 상세 구현 방식

### 4.1 하이브리드 문서 분기 원리
단일 PDF 파일 안에 디지털 텍스트 페이지와 스캔 이미지 페이지가 섞여 있는 경우가 많으므로, 파일 전체가 아닌 **페이지 단위** 로 텍스트 밀도를 검사한다.

* **분기 기준** : `PyMuPDF` (`fitz`) 의 `page.get_text("text").strip()` 길이가 **20자 이상** 이면 전자 PDF 페이지, **20자 미만** 이면 스캔 PDF 페이지로 분류한다.
* **전자 PDF 페이지 처리** : OCR 오차 없이 `page.get_text("rawdict")` 에서 개별 글자의 정확한 소수점 좌표를 직접 읽어 개인정보 영역에 `add_redact_annot` 을 등록한다. 이후 `apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS)` 를 실행해 텍스트 오브젝트와 겹치는 배경 이미지 픽셀까지 물리적으로 파괴한다. 단순 검은 사각형을 위에 덧그리면 PDF 복사하기로 원문이 그대로 노출되므로 반드시 Redaction API 로 원본 스트림을 삭제해야 한다.
* **스캔 PDF 페이지 처리** : 페이지를 200 DPI 래스터 이미지로 변환해 이미지 마스킹 파이프라인을 통과시킨 뒤, 원본 스캔 페이지를 재사용하지 않고 마스킹된 래스터 이미지만 새 PDF 페이지에 삽입해 원본 이미지 오브젝트 잔류를 차단한다.

### 4.2 CPU 전용 경량 AI 모델 스택 및 최적화 원리
GPU 가 없는 **AWS Lambda** 환경에서 PyTorch 없이 **ONNX Runtime** 기반으로만 추론하도록 모델을 구성한다.

| 역할 | 선정 모델 및 라이브러리 | 용량 및 연산 특성 | CPU 최적화 포인트 |
| :--- | :--- | :--- | :--- |
| **텍스트 OCR** | **RapidOCR 3.x** + **PP-OCRv5** 한국어 모바일 모델 | 약 10MB 내외, 이미지 1장당 약 0.5초에서 2초 | Docker 빌드 시점에 모델을 미리 다운로드해 Lambda 읽기 전용 파일시스템 오류를 방지하고 `use_cls=False` 로 속도 확보 |
| **문맥 개체명 탐지** | **KoELECTRA-small-v3-modu-ner** (INT8 동적 양자화 ONNX) | 약 15MB 수준, 문장 1줄당 수 밀리초 내외 | 로컬에서 1회 ONNX 변환 및 `QUInt8` 양자화 후 Rust 기반 `tokenizers` 만 탑재해 PyTorch 및 Transformers 의존성 완전 제거 |
| **얼굴 탐지** | **YuNet** (`face_detection_yunet_2023mar.onnx`) | 약 230KB, 이미지 1장당 10밀리초에서 50밀리초 | OpenCV 내장 `FaceDetectorYN` 으로 실행해 추가 프레임워크 부담 없이 신분증 증명사진과 인물 얼굴 탐지 |

* **Lambda 런타임 최적화 설정** : 아키텍처는 **ARM64 (Graviton2)** 를 사용하여 실행 비용을 약 20퍼센트 절감하고 ARM NEON 벡터 연산을 활용한다. 메모리는 **3,008MB** 로 설정해 멀티 코어 vCPU 를 확보하며, 스레드 경합을 막기 위해 `ORT_NUM_THREADS=2` 와 `inter_op_num_threads=1` 로 고정한다.

### 4.3 3단계 민감정보 탐지 및 CTC 정밀 좌표 매핑 원리
OCR 이 추출한 문자열과 좌표 목록을 아래 3단계로 검사하여 개인정보 구간을 식별한다.

1. **1단계 정형 데이터 탐지 (정규표현식 + 형식 검증)** : 주민등록번호 (생년월일 월 01-12, 일 01-31, 성별 코드 1-4 검증 포함), 전화번호, 이메일, 카드번호, 계좌번호 패턴을 탐지한다.
2. **2단계 비정형 구조 탐지 (앵커 키워드 공간 탐색)** : `성명` , `받는분` , `수령인` , `주소` , `배송지` , `계좌번호` , `연락처` 같은 라벨 키워드를 찾는다. 같은 박스 안에 콜론 뒤에 값이 붙은 경우 값 구간만 추출하고, 라벨과 값이 별도 박스로 분리된 표나 송장에서는 앵커 박스 중심 Y 좌표와 차이가 `0.6 * 높이` 이내이면서 오른쪽에 가장 인접한 박스를 마스킹 대상으로 선정한다.
3. **3단계 문맥 기반 탐지 (KoELECTRA NER)** : 앵커 키워드가 없는 자유 문장이나 메신저 캡처에서 인명 (`PS`) 과 지명 (`LC`) 토큰을 신뢰도 임계값 0.78 이상 기준으로 추출하고, 토크나이저의 `offsets` 를 이용해 원본 문자열 내 문자 인덱스 구간 `[start, end)` 를 산출한다.

#### 자간 불균형과 기울어짐 해결: CTC 글자 좌표 매핑 및 다각형 단색 덮어쓰기
* **CTC 글자 좌표 원리** : 단순 문자 비율 선형 보간은 자간, 띄어쓰기, 폰트 크기 변화에 취약하다. **RapidOCR** 호출 시 `return_word_box=True` 와 `return_single_char_box=True` 옵션을 활성화하면, 인식 모델 내부의 CTC 디코더가 각 글자 확률이 발화한 가로 특징 열 인덱스를 원래 4점 좌표계로 역투영한 글자별 좌표를 반환한다.
* **공백 누락 보정** : CTC 출력에서 공백 토큰이 생략되더라도 인덱스가 밀리지 않도록 원문 문자열 기준 커서 탐색 (`line_text.find`) 으로 1차원 구간과 글자 박스를 매핑한다.
* **단색 다각형 마스킹** : 가우시안 블러나 모자이크는 AI 복원 (Deblurring) 공격에 취약하므로 복구 불가능한 검은색 단색 채우기 (`cv2.fillPoly`) 를 적용한다. 수집된 글자 좌표를 `cv2.minAreaRect` 로 기울어진 최소 외접 사각형으로 합치고, CTC 스파이크 경계 오차를 보완하기 위해 단변 (추정 폰트 높이) 의 12퍼센트만큼 여백을 확장해 비스듬히 찍힌 문서에서도 인접 줄 침범 없이 깔끔하게 가린다.

---

## 5. 데이터베이스 스키마 및 API 명세

### 5.1 RDS PostgreSQL 테이블 설계 (`masking_jobs`)
개인정보 원문 저장을 금지하기 위해 작업 메타데이터와 마스킹 완료 결과물 키만 보관한다.

```sql
CREATE TABLE masking_jobs (
    job_id          UUID PRIMARY KEY,
    user_id         VARCHAR(64) NOT NULL,
    file_type       VARCHAR(16) NOT NULL,   -- 'IMAGE', 'PDF'
    pipeline_mode   VARCHAR(24),            -- 'ELECTRONIC_PDF', 'SCANNED_PDF', 'HYBRID_PDF', 'IMAGE'
    page_count      INTEGER DEFAULT 1,
    masked_count    INTEGER DEFAULT 0,
    status          VARCHAR(16) NOT NULL,   -- 'PROCESSING', 'COMPLETED', 'FAILED'
    s3_object_key   VARCHAR(255),           -- 마스킹 완료된 결과물 키만 저장
    error_code      VARCHAR(64),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at    TIMESTAMPTZ,
    expires_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '24 hours')
);

CREATE INDEX idx_masking_jobs_user_created ON masking_jobs (user_id, created_at DESC);
CREATE INDEX idx_masking_jobs_status ON masking_jobs (status);
```

### 5.2 백엔드 REST API 인터페이스 계약

| 메서드 및 경로 | 설명 | 요청 형식 | 주요 응답 필드 |
| :--- | :--- | :--- | :--- |
| `POST /api/v1/mask` | 문서/이미지 업로드 및 동기 마스킹 실행 | `multipart/form-data` (`file`), 헤더 `X-User-Id` | `job_id` , `pipeline_mode` , `page_count` , `masked_count` , `regions` , `download_url` |
| `GET /api/v1/jobs` | 사용자별 최근 마스킹 작업 이력 목록 조회 | 헤더 `X-User-Id`, 쿼리 `limit` | 작업 이력 배열 (`job_id` , `file_type` , `pipeline_mode` , `masked_count` , `status` , `created_at` , `is_expired`) |
| `GET /api/v1/jobs/{job_id}/download` | 만료되지 않은 작업 결과물의 5분짜리 Presigned URL 재발급 | 경로 `job_id`, 헤더 `X-User-Id` | `job_id` , `download_url` , `expires_in_seconds` |
| `GET /health` | EC2 서버 및 RDS 연결 상태 헬스체크 | 없음 | `status` , `db_connected` |

### 5.3 EC2 - Lambda 내부 JSON 계약
1주차에 아래 페이로드 형식을 동결하여 백엔드 팀원과 AI 워커 팀원이 서로 대기 없이 병렬 개발할 수 있도록 한다.

* **EC2 요청 페이로드**
```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "file_type": "PDF",
  "file_base64": "<BASE64_ENCODED_FILE_BYTES>"
}
```

* **Lambda 응답 본문 (`body` 내 JSON)**
```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "pipeline_mode": "HYBRID_PDF",
  "page_count": 2,
  "masked_count": 7,
  "s3_object_key": "masked/550e8400-e29b-41d4-a716-446655440000.pdf",
  "regions": {
    "1": { "mode": "ELECTRONIC", "regions": [[102.4, 210.0, 240.5, 226.2]] },
    "2": { "mode": "SCANNED", "regions": [[410, 110, 535, 270]] }
  }
}
```

---

## 6. 프로젝트 디렉토리 구조 및 프론트엔드 UX 설계

### 6.1 모노레포 디렉토리 구조
```text
pii-masking-service/
├── docs/
│   └── service_plan.md              # 본 기획 및 설계 문서
├── scripts/
│   └── export_ner_onnx.py           # 로컬 1회 실행: KoELECTRA ONNX 변환 및 INT8 양자화
├── lambda-worker/
│   ├── Dockerfile                   # ARM64 Graviton2 기반 Lambda 컨테이너 이미지
│   ├── models/
│   │   └── ner/                     # model_int8.onnx, tokenizer.json, id2label.json
│   ├── pii_detector.py              # 정규식 + 앵커 탐색 + KoELECTRA ONNX 추론 모듈
│   ├── lambda_function.py           # 하이브리드 PDF/이미지 라우터 및 S3 업로더
│   └── tests/                       # 로컬 샘플 이미지/PDF 단위 테스트
├── ec2-backend/
│   ├── requirements.txt
│   ├── main.py                      # FastAPI 업로드 검증, RAM 리사이징, RDS/Lambda/S3 연동
│   ├── db.py                        # PostgreSQL 커넥션 풀 및 쿼리 모듈
│   └── schema.sql                   # RDS 초기 마이그레이션 스크립트
└── frontend/
    ├── index.html                   # 파일 업로드, 상태 표시, Canvas 수동 보정, 이력 대시보드
    ├── app.js                       # API 통신 및 Canvas 수동 드래그 마스킹/로컬 내보내기
    └── styles.css
```

### 6.2 프론트엔드 Human-in-the-Loop 수동 보정 UX
* **자동 마스킹 결과 검수** : 백엔드에서 받은 `download_url` 의 마스킹된 이미지를 HTML5 Canvas 에 로드하고, `regions` 좌표를 반투명 가이드 테두리로 표시해 어디가 자동 가림 처리되었는지 직관적으로 확인시킨다.
* **누락 영역 추가 마스킹** : 사용자가 마우스나 터치 드래그로 누락된 개인정보 영역을 선택하면 Canvas 위에서 즉시 검은색 단색 사각형으로 덮어쓰고 실행 취소 (Undo) 기능을 제공한다.
* **클라이언트 로컬 저장** : 추가 보정 작업은 서버로 다시 전송하지 않고 브라우저 내 `canvas.toBlob` 으로 즉시 다운로드하여 추가적인 서버 부하와 파일 전송을 없앤다. PDF 파일의 경우 `PDF.js` 로 페이지별 미리보기를 제공하고 바로 다운로드할 수 있게 구성한다.

---

## 7. 팀 태스크 분할 및 역할 할당 (4인 기준)

인터페이스 계약 (API 명세 및 Lambda JSON 포맷) 을 1주차에 먼저 확정한 뒤 4개 파트를 병렬로 진행한다. 팀원이 3인일 경우 Role A 와 Role C 를 통합하고, 5인일 경우 Role B 를 PDF/OCR 담당과 NER/성능 튜닝 담당으로 분리한다.

### 7.1 역할별 책임 범위 (R&R)

| 역할 | 담당 영역 | 핵심 산출물 |
| :--- | :--- | :--- |
| **Role A: Cloud Infra & Security** | AWS VPC, Subnet, 보안 그룹, S3, RDS, IAM Role, ECR, Lambda 배포, EC2 Nginx HTTPS 설정 | 인프라 구성도, IAM 최소 권한 정책, S3 암호화 및 수명 주기 설정, ECR/Lambda 배포 스크립트 |
| **Role B: AI & Document Worker** | KoELECTRA ONNX 양자화, RapidOCR CTC 매핑, PyMuPDF 전자/스캔 PDF 분기, YuNet 얼굴 탐지, Lambda 컨테이너 | `export_ner_onnx.py` , `pii_detector.py` , `lambda_function.py` , `Dockerfile` , 모델별 정확도 및 레이턴시 벤치마크 |
| **Role C: Backend & Database** | FastAPI 서버, 매직 바이트 검증, 4MB 메모리 리사이징, RDS 스키마 및 CRUD, Lambda 호출, Presigned URL 발급 | `ec2-backend/` 전체 코드, `schema.sql` , API Swagger 문서, 무민감 로깅 설정 |
| **Role D: Frontend & QA / Demo** | 웹 UI, HTML5 Canvas 수동 추가 마스킹 기능, 작업 이력 화면, 면책 약관 UI, 테스트 데이터셋 제작 및 발표 자료 | `frontend/` 전체 코드, 가상 개인정보 테스트 문서셋 (송장/영수증/계약서 PDF/신분증 샘플), 최종 발표 데모 시나리오 |

### 7.2 주차별 상세 WBS 및 마일스톤 (4주 기준)

| 주차 | 마일스톤 | Role A (인프라) | Role B (AI 워커) | Role C (백엔드) | Role D (프론트/QA) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1주차** | 설계 동결 및 기반 구축 | 서울 리전 VPC, Subnet, 보안 그룹 생성. S3 버킷 (암호화, 퍼블릭 차단, 1일 Lifecycle) 및 RDS PostgreSQL 프로비저닝. | `export_ner_onnx.py` 실행해 KoELECTRA INT8 ONNX 추출. 로컬에서 RapidOCR CTC 좌표 및 PyMuPDF `rawdict` 프로토타입 검증. | `schema.sql` 적용. API 명세 및 Lambda JSON 계약 확정. FastAPI 기본 프로젝트와 `GET /health` 구현. | 와이어프레임 확정. 실제 개인정보가 없는 가상 테스트 문서셋 (택배 송장, 영수증, 전자 PDF, 스캔 PDF, 혼합 PDF) 제작. |
| **2주차** | 핵심 모듈 병렬 구현 | IAM Role (EC2 용, Lambda 용 최소 권한) 구성. ECR 리포지토리 생성 및 ARM64 빌드/푸시 파이프라인 검증. | `pii_detector.py` 및 `lambda_function.py` 하이브리드 분기 완성. `Dockerfile` 작성 및 로컬 컨테이너 테스트. | `POST /api/v1/mask` (매직 바이트 검사, 4MB RAM 리사이징, RDS 상태 갱신, Mock Lambda 호출) 및 이력/재발급 API 구현. | 파일 드래그 앤 드롭 업로드 UI, 처리 중 상태 표시, 면책 동의 체크박스, 이력 목록 UI 구현. |
| **3주차** | AWS 통합 연동 및 보정 UI | Lambda ARM64 (3,008MB, 타임아웃 60초) 배포. EC2 인스턴스에 Nginx 리버스 프록시 및 Let's Encrypt HTTPS 적용. | 배포된 Lambda 에서 실제 문서셋 기준 Cold/Warm Start 속도 및 메모리 사용량 측정 후 스레드/임계값 튜닝. | Mock Lambda 를 실제 `boto3` Lambda 호출 및 S3 Presigned URL 발급 로직으로 교체해 전 구간 연동 테스트. | Presigned URL 이미지 로드 및 HTML5 Canvas 수동 드래그 추가 마스킹, Undo, 로컬 다운로드 기능 연동. |
| **4주차** | 보안 검증 및 발표 준비 | CloudWatch 로그 민감정보 미노출 점검, S3 퍼블릭 접근 차단 및 RDS 외부 차단 검증, 스왑 비활성화 확인. | 오탐/미탐 케이스 분석, 정규식 및 앵커 키워드 예외 케이스 보완, 파이프라인 성능 수치표 정리. | 4MB 초과 파일, 손상 파일, 위조 확장자, Lambda 타임아웃 예외 처리 및 부하 테스트 마무리. | 전 구간 통합 QA 수행, 발표 자료 (법적 이슈-아키텍처 매핑) 작성 및 스마트폰 라이브 데모 리허설. |

---

## 8. 테스트 전략 및 발표 평가 어필 포인트

### 8.1 필수 보안 및 기능 검증 체크리스트 (Definition of Done)
* **전자 PDF 물리 삭제 검증** : 마스킹 완료된 전자 PDF 를 열었을 때 가려진 영역을 마우스로 드래그 복사하거나 `pdftotext` 로 추출해도 원문 개인정보가 단 한 글자도 나오지 않아야 한다.
* **이미지 메타데이터 삭제 검증** : GPS 위치 정보가 담긴 스마트폰 원본 사진을 처리한 뒤 결과 PNG 에 `exiftool` 을 실행했을 때 촬영 위치와 기기 정보가 모두 제거되어 있어야 한다.
* **원본 무저장 검증** : 처리 직후 **S3** 버킷, **EC2** `/tmp` 디렉토리, **RDS** `masking_jobs` 테이블, CloudWatch Logs 어디에도 원본 이미지나 추출된 주민등록번호, 전화번호 문자열이 남아 있지 않아야 한다.
* **접근 통제 검증** : **S3** 객체 URL 로 직접 접속 시 `403 Access Denied` 가 반환되고, Presigned URL 은 발급 후 5분이 지나면 만료되어야 한다.
* **페이로드 제한 검증** : 8MB 고해상도 스마트폰 사진을 업로드해도 **EC2** 메모리 리사이징을 거쳐 오류 없이 정상 마스킹되어야 한다.

### 8.2 발표 및 채점 가산점 어필 포인트
1. **컴플라이언스 주도 아키텍처** : 단순 기능 구현이 아니라 개인정보 보호법의 주민등록번호 보관 금지와 국외 이전 규제를 먼저 분석하고, 이를 해결하기 위해 서울 리전 고정, 로컬 ONNX 추론, RAM 무저장 처리 구조를 채택했다는 인과 관계를 강조한다.
2. **4대 AWS 서비스 역할 분리 근거** : EC2 상시 웹 제어, Lambda 무상태 격리 연산, S3 암호화 단기 저장 및 Presigned URL 전송, RDS 메타데이터 상태 관리가 각각 왜 대체 불가능한지 설명한다.
3. **엔지니어링 디테일 증명** : 단순 선형 보간 대신 RapidOCR CTC 글자 좌표와 기울어진 다각형 채우기를 쓴 이유, 단순 사각형 덧그리기 대신 PyMuPDF Redaction 물리 삭제를 쓴 이유, 4MB 메모리 리사이징으로 Lambda 6MB 제약을 회피한 설계를 수치와 함께 제시한다.
4. **직관적인 라이브 데모** : 발표 현장에서 가상 개인정보가 적힌 영수증 사진과 전자/스캔 혼합 PDF 를 즉시 업로드하여 자동 마스킹, 전자 PDF 텍스트 복사 불가 확인, Canvas 수동 보정 다운로드까지 1분 내로 시연한다.