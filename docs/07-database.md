# 07. 데이터베이스

RDS PostgreSQL에는 작업 메타데이터만 저장합니다. 원본 파일명, OCR 텍스트, 탐지 좌표는 저장하지 않습니다 ([02. 개인정보 보호 설계](./02-privacy-compliance.md#2-데이터-보관-정책)).

## 1. `masking_jobs` 테이블

```sql
CREATE TABLE masking_jobs (
    job_id          UUID PRIMARY KEY,
    client_id       UUID NOT NULL,
    file_type       VARCHAR(16) NOT NULL,
    pipeline_mode   VARCHAR(24),
    page_count      INTEGER NOT NULL DEFAULT 1,
    pages_meta      JSONB,
    mask_types      TEXT[] NOT NULL,
    rrn_mode        VARCHAR(16) NOT NULL DEFAULT 'FULL',
    masked_count    INTEGER NOT NULL DEFAULT 0,
    masked_by_type  JSONB,
    edit_count      INTEGER NOT NULL DEFAULT 0,
    version         INTEGER NOT NULL DEFAULT 0,
    status          VARCHAR(16) NOT NULL,
    s3_object_key   VARCHAR(255),
    error_code      VARCHAR(64),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at    TIMESTAMPTZ,
    expires_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '24 hours'),
    deleted_at      TIMESTAMPTZ
);

CREATE INDEX idx_masking_jobs_client_created ON masking_jobs (client_id, created_at DESC);
CREATE INDEX idx_masking_jobs_status ON masking_jobs (status);
```

## 2. 컬럼 설명

| 컬럼 | 값 | 설명 |
| :--- | :--- | :--- |
| `client_id` | UUID | 브라우저가 만든 익명 ID (`X-Client-Id`) |
| `file_type` | `IMAGE`, `PDF` | |
| `pipeline_mode` | `ELECTRONIC_PDF`, `SCANNED_PDF`, `HYBRID_PDF`, `IMAGE` | Lambda가 판별 |
| `pages_meta` | `[{page, mode, width, height}]` | 이력에서 다시 열 때 좌표 변환에 사용 |
| `mask_types` | `{RRN,PHONE,...}` | 업로드 시 선택한 유형 |
| `masked_count` | 정수 | 자동 마스킹 건수 + 보정 적용 건수 |
| `masked_by_type` | `{"PHONE": 2, ...}` | 자동 마스킹의 유형별 건수 |
| `edit_count` | 정수 | 보정 제출 횟수 |
| `version` | 정수 | 최신 결과물 버전. 생성 시 0, 자동 마스킹 후 1, 보정마다 1씩 증가 |
| `s3_object_key` | `masked/{job_id}/v{n}.{ext}` | 최신 버전 키 |
| `error_code` | [05. REST API 오류 코드](./05-api.md#12-오류-코드) | 실패 시 |
| `expires_at` | 생성 + 24시간 | 이 시각 이후 URL 발급 거부 |

## 3. 상태 전이

```mermaid
stateDiagram-v2
    [*] --> PROCESSING: POST /jobs
    PROCESSING --> COMPLETED: Lambda 성공
    PROCESSING --> FAILED: Lambda 오류·시간 초과
    COMPLETED --> COMPLETED: POST /edits (version + 1)
    COMPLETED --> DELETED: DELETE /jobs/{id}
    FAILED --> DELETED: DELETE /jobs/{id}
```

- 만료는 별도 상태로 두지 않고 `expires_at < NOW()`로 판단합니다 (`is_expired`).
- 보정 요청은 `UPDATE ... WHERE job_id = $1 AND version = $2`로 갱신해, 동시에 들어온 요청 중 하나만 성공하게 합니다. 영향받은 행이 0이면 `409 VERSION_CONFLICT`입니다.

## 4. 주요 쿼리

| 용도 | 조건 |
| :--- | :--- |
| 이력 목록 | `client_id = $1 AND status <> 'DELETED' ORDER BY created_at DESC LIMIT $2` |
| 단건 조회 | `job_id = $1 AND client_id = $2` (불일치 시 404) |
| 보정 버전 갱신 | `job_id = $1 AND version = $2` |
