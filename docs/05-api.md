# 05. REST API

브라우저와 EC2 백엔드 사이의 API입니다. EC2와 Lambda 사이 형식은 [06. Lambda 내부 계약](./06-lambda-contract.md)에 있습니다.

서버는 탐지 좌표만 반환하고 마스킹된 파일을 만들지 않습니다. 마스킹 합성은 브라우저가 합니다 ([08. 프론트엔드 UX](./08-frontend-ux.md)).

## 1. 공통 규칙

| 항목 | 규칙 |
| :--- | :--- |
| Base URL | `https://{api-id}.execute-api.us-east-1.amazonaws.com/api/v1` (API Gateway HTTP API 기본 도메인. 커스텀 도메인 없음) |
| 전송 | HTTPS만 허용 (API Gateway가 TLS 종단) |
| CORS | 허용 출처는 Amplify 앱 기본 도메인 하나(`*` 금지). 메서드 `GET, POST, DELETE, OPTIONS`, 헤더 `Content-Type, X-Client-Id` |
| 요청 시간 한도 | API Gateway 통합 타임아웃 30초. 초과하면 API Gateway가 약 30초에 `503 {"message":"Service Unavailable"}`를 반환하며(실측), 백엔드가 직접 반환하는 `WORKER_TIMEOUT`(504)과 다름 ([03. 4.1절](./03-architecture.md#41-알려진-한계)) |
| 사용자 식별 | 로그인 없음. 프론트엔드가 최초 접속 시 UUID v4를 만들어 `localStorage`에 저장하고 모든 요청에 `X-Client-Id` 헤더로 보냄. 서버는 UUID 형식이 아니면 400을 반환하고, 작업 조회·보관·삭제 시 `client_id` 일치 여부를 확인 |
| 응답 형식 | `application/json; charset=utf-8` |
| 시간 | ISO 8601 UTC (`2026-03-02T09:00:00Z`) |
| 파일명 | 브라우저는 `multipart`의 파일명을 고정값 `upload`로 보냄. 서버는 파일명을 저장하거나 로그에 남기지 않음. 다운로드 파일명은 `masked_{job_id 앞 8자리}.{확장자}` |

### 1.1 오류 응답 형식

```json
{
  "error": {
    "code": "FILE_TOO_LARGE",
    "message": "서버로 보내는 파일은 4MB까지 가능합니다."
  }
}
```

`message`와 서버 로그에는 파일 내용, OCR 텍스트, Base64 페이로드를 넣지 않습니다.

### 1.2 오류 코드

| HTTP | `code` | 상황 |
| :--- | :--- | :--- |
| 400 | `INVALID_CLIENT_ID` | `X-Client-Id` 누락 또는 UUID 형식 아님 |
| 400 | `INVALID_RESULT` | 보관 요청의 형식·크기가 허용 범위 밖 |
| 404 | `JOB_NOT_FOUND` | 작업이 없거나 다른 `client_id`의 작업 |
| 404 | `RESULT_NOT_FOUND` | 보관된 결과물이 없음 (업로드하지 않았거나 확인 전) |
| 409 | `RESULT_ALREADY_SAVED` | 이미 보관한 작업에 다시 보관 요청 |
| 410 | `JOB_EXPIRED` | 24시간이 지났거나 삭제된 작업 |
| 413 | `FILE_TOO_LARGE` | 분석용 파일 4MB 초과 |
| 415 | `UNSUPPORTED_FILE_TYPE` | 매직 바이트가 PNG/JPEG/PDF가 아님 (확장자 위조 포함) |
| 422 | `CORRUPTED_FILE` | 디코딩할 수 없는 이미지, 손상된 PDF |
| 422 | `ENCRYPTED_PDF` | 암호가 걸린 PDF |
| 422 | `TOO_MANY_PAGES` | PDF 10페이지 초과 |
| 502 | `WORKER_ERROR` | Lambda 내부 오류 |
| 504 | `WORKER_TIMEOUT` | Lambda 처리 시간 초과 |

### 1.3 좌표계

| 파일 | 단위 | 원점 |
| :--- | :--- | :--- |
| 이미지 | 서버로 보낸 분석용 사본 기준 픽셀. `pages[0].width/height`가 사본 크기 | 좌상단 |
| PDF | 페이지별 PDF 포인트 (1pt = 1/72인치). 페이지 회전이 적용된 화면 기준 | 좌상단 |

- 모든 영역은 4점 다각형 `[[x1,y1],[x2,y2],[x3,y3],[x4,y4]]`(시계 방향)입니다.
- 이미지는 브라우저가 `원본 너비 / pages[0].width` 비율로 원본 해상도 좌표로 바꿉니다.
- PDF는 PDF.js viewport의 `scale`(= 렌더링 DPI / 72)을 곱해 Canvas 픽셀로 바꿉니다.

## 2. 엔드포인트 목록

| 메서드·경로 | 설명 | 요구사항 |
| :--- | :--- | :--- |
| `GET /health` | 서버·DB 상태 | - |
| `GET /api/v1/mask-types` | 마스킹 유형 목록과 라벨 | FR-2 |
| `POST /api/v1/jobs` | 분석용 파일 업로드, 개인정보 탐지 (동기) | FR-1, FR-3 |
| `GET /api/v1/jobs` | 작업 이력 목록 | FR-9 |
| `POST /api/v1/jobs/{job_id}/result/upload-url` | 결과물 보관용 Presigned POST 발급 | FR-9 |
| `POST /api/v1/jobs/{job_id}/result/complete` | 결과물 업로드 확인 | FR-9 |
| `GET /api/v1/jobs/{job_id}/result` | 보관한 결과물 다운로드 URL 발급 | FR-9 |
| `DELETE /api/v1/jobs/{job_id}` | 보관 결과물과 작업 기록 삭제 | FR-10 |

## 3. 엔드포인트 상세

### 3.1 `GET /health`

```json
{ "status": "ok", "db_connected": true }
```

DB 연결에 실패하면 `503`과 `"status": "degraded"`를 반환합니다.

### 3.2 `GET /api/v1/mask-types`

아래 응답은 일부 유형만 보여 줍니다. 추가된 유형 중 `MEMBER_ID`와 `TRACKING`은 기본 선택하고, `ORGANIZATION`, `OCCUPATION`, `MONEY`, `AGE`, `BODY_INFO`, `SCHEDULE`은 사용자가 선택하거나 문서 추천을 적용할 때 가립니다.

```json
{
  "mask_types": [
    { "code": "RRN", "label": "주민등록번호", "default_selected": true },
    { "code": "PHONE", "label": "전화번호", "default_selected": true },
    { "code": "FACE", "label": "얼굴 사진", "default_selected": true }
  ],
  "options": {
    "rrn_mode": ["FULL", "BACK_ONLY"]
  }
}
```

전체 유형 목록은 [01. 요구사항](./01-requirements.md#3-마스킹-유형)을 참고하세요. 유형 선택은 브라우저에서만 쓰이고 서버로 보내지 않습니다.

### 3.3 `POST /api/v1/jobs`

분석용 파일을 받아 모든 유형의 개인정보를 탐지하고 좌표를 반환합니다.

**요청** `multipart/form-data`

| 필드 | 타입 | 필수 | 설명 |
| :--- | :--- | :--- | :--- |
| `file` | binary | O | 분석용 파일. PNG, JPEG, PDF, 4MB 이하. 파일명은 `upload` |

**서버 처리 순서**

1. `X-Client-Id` 검증
2. 매직 바이트 검사 (`%PDF-`, `\x89PNG`, `\xFF\xD8\xFF`), 크기 검사 (4MB)
3. RDS에 `PROCESSING` 행 생성
4. Lambda `DETECT` 호출, 호출 직후 파일 바이트 참조 해제
5. RDS를 `COMPLETED`(실패 시 `FAILED`와 `error_code`)로 갱신하고 유형별 탐지 건수 저장
6. 탐지 결과 응답

**응답** `201 Created`

```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "COMPLETED",
  "file_type": "PDF",
  "pipeline_mode": "HYBRID_PDF",
  "page_count": 2,
  "pages": [
    { "page": 1, "mode": "ELECTRONIC", "width": 595.0, "height": 842.0 },
    { "page": 2, "mode": "SCANNED", "width": 595.0, "height": 842.0 }
  ],
  "summary": {
    "detected_count": 9,
    "by_type": { "RRN": 1, "PHONE": 2, "NAME": 2, "ADDRESS": 1, "EMAIL": 1, "FACE": 1, "CODE": 1 }
  },
  "detections": [
    {
      "id": "d1",
      "page": 1,
      "type": "RRN",
      "source": "REGEX",
      "score": 1.0,
      "polygon": [[102.4, 210.0], [240.5, 210.0], [240.5, 226.2], [102.4, 226.2]],
      "parts": {
        "back": [[170.1, 210.0], [240.5, 210.0], [240.5, 226.2], [170.1, 226.2]]
      }
    },
    {
      "id": "d2",
      "page": 2,
      "type": "EMAIL",
      "source": "REGEX",
      "score": 1.0,
      "polygon": [[300.0, 500.0], [420.0, 500.0], [420.0, 515.0], [300.0, 515.0]]
    }
  ],
  "text_boxes": [
    { "id": "t1", "page": 1, "polygon": [[80.0, 100.0], [160.0, 100.0], [160.0, 114.0], [80.0, 114.0]] }
  ],
  "expires_at": "2026-03-03T09:00:00Z"
}
```

| 필드 | 설명 |
| :--- | :--- |
| `detections` | 모든 유형의 탐지 결과. 칠할지는 브라우저가 유형 선택에 따라 정함 |
| `pages[].preset` | 선택 필드. [페이지별 추천 코드](06-lambda-contract.md)를 전달하며 분류가 불확실한 페이지에서는 생략합니다. |
| `detections[].source` | `REGEX`, `ANCHOR`, `NER`, `FACE`, `CODE` |
| `detections[].kind` | `CODE`의 세부 종류는 `QR` 또는 `BARCODE`. 이전 응답에서 생략된 경우 통합 유형으로 표시 |
| `detections[].parts.back` | `RRN`에만 있음. 뒷자리 7자리 영역 (`BACK_ONLY` 옵션용) |
| `text_boxes` | 반자동 보정용 단어 단위 텍스트 박스 좌표. **텍스트 내용은 포함하지 않음** |

### 3.4 `GET /api/v1/jobs`

**쿼리**: `limit` (기본 20, 최대 50)

```json
{
  "jobs": [
    {
      "job_id": "550e8400-...",
      "status": "COMPLETED",
      "file_type": "PDF",
      "pipeline_mode": "HYBRID_PDF",
      "page_count": 2,
      "detected_count": 9,
      "result_saved": true,
      "created_at": "2026-03-02T09:00:00Z",
      "expires_at": "2026-03-03T09:00:00Z",
      "is_expired": false
    }
  ]
}
```

- 삭제된 작업은 목록에서 빠집니다.
- 탐지 좌표는 저장하지 않으므로 이력에서 작업을 다시 편집할 수 없습니다. 보관한 결과물(`result_saved: true`)만 다시 받을 수 있습니다.

### 3.5 `POST /api/v1/jobs/{job_id}/result/upload-url`

브라우저에서 합성한 결과물을 보관하기 위한 S3 Presigned POST를 발급합니다.

**요청**

```json
{ "content_type": "application/pdf", "size": 2483021 }
```

| 필드 | 허용 값 |
| :--- | :--- |
| `content_type` | `image/png`, `image/jpeg`, `application/pdf` |
| `size` | 1B ~ 20MB |

**응답** `200 OK`

```json
{
  "upload": {
    "url": "https://{bucket}.s3.us-east-1.amazonaws.com/",
    "fields": {
      "key": "results/550e8400-....pdf",
      "Content-Type": "application/pdf",
      "x-amz-server-side-encryption": "AES256",
      "policy": "...",
      "x-amz-signature": "..."
    }
  },
  "expires_in_seconds": 300
}
```

브라우저는 `fields`를 모두 넣고 마지막에 `file`을 붙인 `multipart/form-data`로 `url`에 POST 합니다. 정책 조건은 키, `Content-Type`, 암호화 헤더 고정과 `content-length-range` 1B~20MB입니다.

### 3.6 `POST /api/v1/jobs/{job_id}/result/complete`

업로드가 끝났음을 알립니다. 서버는 S3 `HeadObject`로 객체가 있고 크기가 범위 안인지 확인한 뒤 RDS에 기록합니다.

**응답** `200 OK`

```json
{ "job_id": "550e8400-...", "result_saved": true, "expires_at": "2026-03-03T09:00:00Z" }
```

객체가 없으면 `404 RESULT_NOT_FOUND`입니다.

### 3.7 `GET /api/v1/jobs/{job_id}/result`

보관한 결과물의 다운로드 URL을 발급합니다. `Content-Disposition: attachment; filename="masked_550e8400.pdf"`가 지정됩니다.

```json
{
  "job_id": "550e8400-...",
  "download_url": "https://...presigned...",
  "filename": "masked_550e8400.pdf",
  "expires_in_seconds": 300
}
```

### 3.8 `DELETE /api/v1/jobs/{job_id}`

보관한 결과물이 있으면 S3에서 삭제하고 RDS 상태를 `DELETED`로 바꿉니다. 응답은 `204 No Content`입니다.
