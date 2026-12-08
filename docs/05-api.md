# 05. REST API

브라우저와 EC2 백엔드 사이의 API입니다. EC2와 Lambda 사이 형식은 [06. Lambda 내부 계약](./06-lambda-contract.md)에 있습니다.

## 1. 공통 규칙

| 항목 | 규칙 |
| :--- | :--- |
| Base URL | `https://{도메인}/api/v1` |
| 전송 | HTTPS만 허용 |
| 사용자 식별 | 로그인 없음. 프론트엔드가 최초 접속 시 UUID v4를 만들어 `localStorage`에 저장하고 모든 요청에 `X-Client-Id` 헤더로 보냄. 서버는 UUID 형식이 아니면 400을 반환하고, 작업 조회·수정·삭제 시 `client_id` 일치 여부를 확인 |
| 응답 형식 | `application/json; charset=utf-8` |
| 시간 | ISO 8601 UTC (`2026-03-02T09:00:00Z`) |
| 파일명 | 원본 파일명은 저장하거나 로그에 남기지 않음. 다운로드 파일명은 `masked_{job_id 앞 8자리}.{확장자}` |

### 1.1 오류 응답 형식

```json
{
  "error": {
    "code": "FILE_TOO_LARGE",
    "message": "이미지는 10MB, PDF는 4MB까지 업로드할 수 있습니다."
  }
}
```

`message`와 서버 로그에는 파일 내용, OCR 텍스트, Base64 페이로드를 넣지 않습니다.

### 1.2 오류 코드

| HTTP | `code` | 상황 |
| :--- | :--- | :--- |
| 400 | `INVALID_CLIENT_ID` | `X-Client-Id` 누락 또는 UUID 형식 아님 |
| 400 | `INVALID_OPTIONS` | `mask_types`가 비었거나 알 수 없는 유형 포함 |
| 400 | `INVALID_EDITS` | 편집 영역 형식 오류, 페이지 범위 초과, 개수 초과 |
| 404 | `JOB_NOT_FOUND` | 작업이 없거나 다른 `client_id`의 작업 |
| 409 | `VERSION_CONFLICT` | `base_version`이 현재 버전과 다름 |
| 410 | `JOB_EXPIRED` | 24시간이 지났거나 삭제된 작업 |
| 413 | `FILE_TOO_LARGE` | 이미지 10MB 초과, PDF 4MB 초과 |
| 415 | `UNSUPPORTED_FILE_TYPE` | 매직 바이트가 PNG/JPEG/PDF가 아님 (확장자 위조 포함) |
| 422 | `CORRUPTED_FILE` | 디코딩할 수 없는 이미지, 손상된 PDF |
| 422 | `ENCRYPTED_PDF` | 암호가 걸린 PDF |
| 422 | `TOO_MANY_PAGES` | PDF 10페이지 초과 |
| 502 | `WORKER_ERROR` | Lambda 내부 오류 |
| 504 | `WORKER_TIMEOUT` | Lambda 처리 시간 초과 |

### 1.3 좌표계

| 파일 | 단위 | 원점 |
| :--- | :--- | :--- |
| 이미지 | 처리된 이미지 기준 픽셀. 4MB 초과로 축소된 경우 축소 후 크기 | 좌상단 |
| PDF | 페이지별 PDF 포인트 (1pt = 1/72인치). 스캔 페이지도 포인트로 변환 | 좌상단 (PyMuPDF 기준) |

- 모든 영역은 기울어진 문서를 표현하기 위해 4점 다각형 `polygon: [[x1,y1],[x2,y2],[x3,y3],[x4,y4]]`(시계 방향)으로 주고받습니다.
- 프론트엔드는 `pages[].width`, `pages[].height`와 화면 표시 크기의 비율로 좌표를 변환합니다.

## 2. 엔드포인트 목록

| 메서드·경로 | 설명 | 요구사항 |
| :--- | :--- | :--- |
| `GET /health` | 서버·DB 상태 | - |
| `GET /api/v1/mask-types` | 선택 가능한 마스킹 유형 목록 | FR-2 |
| `POST /api/v1/jobs` | 업로드 및 자동 마스킹 (동기) | FR-1~3 |
| `GET /api/v1/jobs` | 작업 이력 목록 | FR-9 |
| `GET /api/v1/jobs/{job_id}` | 작업 상세, 미리보기 URL 재발급 | FR-4 |
| `POST /api/v1/jobs/{job_id}/edits` | 반자동·수동 보정 영역 적용 | FR-5, FR-6 |
| `GET /api/v1/jobs/{job_id}/download` | 최신 버전 다운로드 URL 발급 | FR-7 |
| `DELETE /api/v1/jobs/{job_id}` | 결과물 즉시 삭제 | FR-10 |

## 3. 엔드포인트 상세

### 3.1 `GET /health`

```json
{ "status": "ok", "db_connected": true }
```

DB 연결에 실패하면 `503`과 `"status": "degraded"`를 반환합니다.

### 3.2 `GET /api/v1/mask-types`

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

전체 유형 목록은 [01. 요구사항](./01-requirements.md#2-마스킹-유형)을 참고하세요.

### 3.3 `POST /api/v1/jobs`

파일을 업로드하면 선택한 유형을 자동 마스킹하고, 선택하지 않은 유형도 탐지 후보로 함께 반환합니다.

**요청** `multipart/form-data`

| 필드 | 타입 | 필수 | 설명 |
| :--- | :--- | :--- | :--- |
| `file` | binary | O | PNG, JPEG (10MB 이하), PDF (4MB, 10페이지 이하) |
| `mask_types` | string | O | 쉼표 구분 코드. 예: `RRN,PHONE,NAME,FACE` |
| `rrn_mode` | string | | `FULL`(기본) 또는 `BACK_ONLY` |

**서버 처리 순서**

1. `X-Client-Id`, `mask_types` 검증
2. 매직 바이트 검사 (`%PDF-`, `\x89PNG`, `\xFF\xD8\xFF`)
3. 4MB를 넘는 이미지는 EXIF 회전을 반영한 뒤 장변 2,400px 이하 JPEG로 메모리에서 축소
4. RDS에 `PROCESSING` 행 생성
5. Lambda `DETECT_AND_MASK` 호출, 호출 직후 원본 바이트 참조 해제
6. RDS를 `COMPLETED`(실패 시 `FAILED`와 `error_code`)로 갱신
7. 미리보기 Presigned URL을 붙여 응답

**응답** `201 Created`

```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "COMPLETED",
  "file_type": "PDF",
  "pipeline_mode": "HYBRID_PDF",
  "version": 1,
  "page_count": 2,
  "pages": [
    { "page": 1, "mode": "ELECTRONIC", "width": 595.0, "height": 842.0 },
    { "page": 2, "mode": "SCANNED", "width": 595.0, "height": 842.0 }
  ],
  "mask_types": ["RRN", "PHONE", "NAME", "ADDRESS", "FACE"],
  "summary": {
    "masked_count": 7,
    "candidate_count": 2,
    "by_type": { "RRN": 1, "PHONE": 2, "NAME": 2, "ADDRESS": 1, "FACE": 1 }
  },
  "detections": [
    {
      "id": "d1",
      "page": 1,
      "type": "PHONE",
      "source": "REGEX",
      "score": 1.0,
      "masked": true,
      "polygon": [[102.4, 210.0], [240.5, 210.0], [240.5, 226.2], [102.4, 226.2]]
    },
    {
      "id": "d8",
      "page": 2,
      "type": "EMAIL",
      "source": "REGEX",
      "score": 1.0,
      "masked": false,
      "polygon": [[300.0, 500.0], [420.0, 500.0], [420.0, 515.0], [300.0, 515.0]]
    }
  ],
  "text_boxes": [
    { "id": "t1", "page": 1, "polygon": [[80.0, 100.0], [160.0, 100.0], [160.0, 114.0], [80.0, 114.0]] }
  ],
  "preview_url": "https://...presigned...",
  "preview_expires_in_seconds": 300,
  "expires_at": "2026-03-03T09:00:00Z"
}
```

| 필드 | 설명 |
| :--- | :--- |
| `detections[].masked` | `true`면 이미 마스킹됨. `false`면 선택하지 않은 유형의 후보로, 미리보기에서 클릭해 추가할 수 있음 |
| `detections[].source` | `REGEX`, `ANCHOR`, `NER`, `FACE`, `CODE` |
| `text_boxes` | 반자동 보정용 단어 단위 텍스트 박스 좌표. **텍스트 내용은 포함하지 않음** |
| `preview_url` | `inline`으로 열리는 5분 Presigned URL |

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
      "masked_count": 9,
      "version": 2,
      "created_at": "2026-03-02T09:00:00Z",
      "expires_at": "2026-03-03T09:00:00Z",
      "is_expired": false
    }
  ]
}
```

삭제된 작업은 목록에서 빠집니다.

### 3.5 `GET /api/v1/jobs/{job_id}`

작업 메타데이터와 새 `preview_url`을 반환합니다.

```json
{
  "job_id": "550e8400-...",
  "status": "COMPLETED",
  "file_type": "PDF",
  "version": 2,
  "page_count": 2,
  "pages": [{ "page": 1, "mode": "ELECTRONIC", "width": 595.0, "height": 842.0 }],
  "masked_count": 9,
  "preview_url": "https://...presigned...",
  "preview_expires_in_seconds": 300,
  "expires_at": "2026-03-03T09:00:00Z"
}
```

`detections`와 `text_boxes`는 DB에 저장하지 않으므로 이 응답에 없습니다. 이력에서 다시 열거나 새로고침하면 반자동 후보는 사라지고 수동 보정과 다운로드만 할 수 있습니다.

### 3.6 `POST /api/v1/jobs/{job_id}/edits`

사용자가 미리보기에서 지정한 영역을 서버에서 결과물에 적용하고 새 버전을 만듭니다. Undo/Redo는 제출 전까지 프론트엔드에서 관리합니다.

브라우저 Canvas에서 칠해서 저장하면 전자 PDF의 텍스트 레이어가 그대로 남습니다. 서버에서 Redaction으로 적용해야 이미지와 PDF 모두 같은 수준으로 지워집니다.

**요청** `application/json`

```json
{
  "base_version": 1,
  "edits": [
    { "page": 2, "shape": "POLYGON", "points": [[300.0, 500.0], [420.0, 500.0], [420.0, 515.0], [300.0, 515.0]] },
    { "page": 1, "shape": "RECT", "points": [[50.0, 60.0], [200.0, 90.0]] },
    { "page": 1, "shape": "STROKE", "width": 12.0, "points": [[10.0, 10.0], [15.0, 12.0], [22.0, 15.0]] }
  ]
}
```

| `shape` | `points` | 용도 |
| :--- | :--- | :--- |
| `POLYGON` | 4점 | 반자동: 탐지 후보 또는 텍스트 박스 클릭 |
| `RECT` | 좌상단, 우하단 2점 | 수동 박스 |
| `STROKE` | 2점 이상 경로, `width` 필수 | 수동 브러시 |

**제한**: 요청당 `edits` 500개, `STROKE`당 점 2,000개 이하.

**응답** `200 OK`

```json
{
  "job_id": "550e8400-...",
  "version": 2,
  "applied_count": 3,
  "masked_count": 10,
  "preview_url": "https://...presigned...",
  "preview_expires_in_seconds": 300
}
```

### 3.7 `GET /api/v1/jobs/{job_id}/download`

최신 버전의 다운로드용 Presigned URL을 발급합니다. `Content-Disposition: attachment; filename="masked_550e8400.pdf"`가 지정됩니다.

```json
{
  "job_id": "550e8400-...",
  "version": 2,
  "download_url": "https://...presigned...",
  "filename": "masked_550e8400.pdf",
  "expires_in_seconds": 300
}
```

### 3.8 `DELETE /api/v1/jobs/{job_id}`

`masked/{job_id}/` 아래 모든 버전을 S3에서 삭제하고 RDS 상태를 `DELETED`로 바꿉니다. 응답은 `204 No Content`입니다.
