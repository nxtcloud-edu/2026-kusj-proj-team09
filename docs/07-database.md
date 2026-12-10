# 07. 데이터베이스

RDS PostgreSQL에는 작업 메타데이터만 저장합니다. 원본 파일명, OCR 텍스트, 탐지 좌표는 저장하지 않습니다 ([02. 개인정보 보호 설계](./02-privacy-compliance.md#2-데이터-보관-정책)).

## 1. `masking_jobs` 테이블

```sql
CREATE TABLE masking_jobs (
    job_id            UUID PRIMARY KEY,
    client_id         UUID NOT NULL,
    file_type         VARCHAR(16) NOT NULL,
    pipeline_mode     VARCHAR(24),
    page_count        INTEGER NOT NULL DEFAULT 1,
    detected_count    INTEGER NOT NULL DEFAULT 0,
    detected_by_type  JSONB,
    status            VARCHAR(16) NOT NULL,
    error_code        VARCHAR(64),
    s3_object_key     VARCHAR(255),
    result_saved_at   TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at      TIMESTAMPTZ,
    expires_at        TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '24 hours'),
    deleted_at        TIMESTAMPTZ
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
| `detected_count` | 정수 | 전체 탐지 건수 |
| `detected_by_type` | `{"PHONE": 2, ...}` | 유형별 탐지 건수 (통계용) |
| `status` | `PROCESSING`, `COMPLETED`, `FAILED`, `DELETED` | 탐지 작업 상태 |
| `error_code` | [05. REST API 오류 코드](./05-api.md#12-오류-코드) | 실패 시 |
| `s3_object_key` | `results/{job_id}.{ext}` | 결과물을 보관한 경우만 |
| `result_saved_at` | 시각 | 업로드 확인 시각. `NULL`이면 보관하지 않음 |
| `expires_at` | 생성 + 24시간 | 이 시각 이후 보관 요청과 다운로드 URL 발급 거부 |

브라우저에서 실제로 몇 건을 칠했는지(유형 선택, 보정 결과)는 서버가 알 수 없으므로 저장하지 않습니다.

## 3. 상태 전이

```mermaid
stateDiagram-v2
    [*] --> PROCESSING: POST /jobs
    PROCESSING --> COMPLETED: Lambda 성공
    PROCESSING --> FAILED: Lambda 오류·시간 초과
    COMPLETED --> COMPLETED: 결과 보관 (result_saved_at 기록)
    COMPLETED --> DELETED: DELETE /jobs/{id}
    FAILED --> DELETED: DELETE /jobs/{id}
```

- 만료는 별도 상태로 두지 않고 `expires_at < NOW()`로 판단합니다 (`is_expired`).
- 결과 보관은 `COMPLETED`이고 만료 전이며 `result_saved_at IS NULL`인 작업에만 허용합니다. 이미 보관했으면 `409 RESULT_ALREADY_SAVED`입니다.

## 4. 주요 쿼리

| 용도 | 조건 |
| :--- | :--- |
| 이력 목록 | `client_id = $1 AND status <> 'DELETED' ORDER BY created_at DESC LIMIT $2` |
| 단건 조회 | `job_id = $1 AND client_id = $2` (불일치 시 404) |
| 보관 기록 | `UPDATE ... SET s3_object_key = $3, result_saved_at = NOW() WHERE job_id = $1 AND client_id = $2 AND result_saved_at IS NULL` |

## 5. 접속 정보 주입

해커톤 계정에서는 Secrets Manager와 SSM Parameter Store를 쓸 수 없습니다 ([10](./10-hackathon-aws-constraints.md#6-실측-결과)). DB 접속 정보(호스트, 포트, DB 이름, 사용자, 비밀번호)는 EC2의 `.env` 파일로 FastAPI에 주입합니다.

- `.env`는 저장소에 커밋하지 않고, 파일 권한을 실행 사용자만 읽도록 제한합니다.
- RDS는 퍼블릭 액세스로 생성되므로 보안 그룹의 5432 인바운드를 EC2 보안 그룹과 관리자 IP로 제한합니다 ([03. 4절](./03-architecture.md#4-네트워크)).
