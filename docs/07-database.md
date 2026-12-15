# 07. 데이터베이스

공유 RDS의 MySQL 8.4(전용 DB `kusj_dl_18`)에는 작업 메타데이터만 저장합니다. 원본 파일명, OCR 텍스트, 탐지 좌표는 저장하지 않습니다 ([02. 개인정보 보호 설계](./02-privacy-compliance.md#2-데이터-보관-정책)).

## 1. `masking_jobs` 테이블

```sql
CREATE TABLE masking_jobs (
    job_id            CHAR(36) PRIMARY KEY,
    client_id         CHAR(36) NOT NULL,
    file_type         VARCHAR(16) NOT NULL,
    pipeline_mode     VARCHAR(24),
    page_count        INT NOT NULL DEFAULT 1,
    detected_count    INT NOT NULL DEFAULT 0,
    detected_by_type  JSON,
    status            VARCHAR(16) NOT NULL,
    error_code        VARCHAR(64),
    s3_object_key     VARCHAR(255),
    result_saved_at   DATETIME(6),
    created_at        DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at        DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    completed_at      DATETIME(6),
    expires_at        DATETIME(6) NOT NULL DEFAULT (CURRENT_TIMESTAMP(6) + INTERVAL 24 HOUR),
    deleted_at        DATETIME(6),
    INDEX idx_masking_jobs_client_created (client_id, created_at DESC),
    INDEX idx_masking_jobs_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

MySQL 8 변환 기준은 다음과 같고, 컬럼 이름과 의미는 PostgreSQL 때와 같습니다.

| PostgreSQL (폐기) | MySQL 8 |
| :--- | :--- |
| `UUID` | `CHAR(36)` (소문자 하이픈 형식) |
| `JSONB` | `JSON` |
| `TIMESTAMPTZ`, `NOW()` | `DATETIME(6)`, `CURRENT_TIMESTAMP(6)`. 모든 시각은 UTC로 저장하고 연결 시 `time_zone='+00:00'`을 설정 |
| `DEFAULT (NOW() + INTERVAL '24 hours')` | `DEFAULT (CURRENT_TIMESTAMP(6) + INTERVAL 24 HOUR)` (표현식 기본값, MySQL 8.0.13 이상) |
| `CREATE INDEX` | `CREATE TABLE` 안에 정의 |
| `%s` 파라미터, `RETURNING` | `%s` 파라미터, `RETURNING` 사용 안 함 |

## 2. 컬럼 설명

| 컬럼 | 값 | 설명 |
| :--- | :--- | :--- |
| `client_id` | UUID 문자열 | 브라우저가 만든 익명 ID (`X-Client-Id`) |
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

- 만료는 별도 상태로 두지 않고 `expires_at < CURRENT_TIMESTAMP(6)`로 판단합니다 (`is_expired`).
- 결과 보관은 `COMPLETED`이고 만료 전이며 `result_saved_at IS NULL`인 작업에만 허용합니다. 이미 보관했으면 `409 RESULT_ALREADY_SAVED`입니다.

## 4. 주요 쿼리

쿼리는 모두 `%s` 파라미터로 실행하고 SQL 문자열을 연결하지 않습니다. 파라미터 순서는 SQL의 `%s` 순서를 따릅니다.

| 용도 | 조건 |
| :--- | :--- |
| 이력 목록 | `client_id = %s AND status <> 'DELETED' ORDER BY created_at DESC LIMIT %s` |
| 단건 조회 | `job_id = %s AND client_id = %s` (불일치 시 404) |
| 보관 기록 | `UPDATE ... SET s3_object_key = %s, result_saved_at = CURRENT_TIMESTAMP(6) WHERE job_id = %s AND client_id = %s AND result_saved_at IS NULL` |

## 5. 공유 MySQL 인스턴스와 접속 정보

해커톤 계정은 RDS 인스턴스를 만들 수 없습니다(`rds:CreateDBInstance` 허용 정책 없음). 그래서 운영자가 안내한 공유 인스턴스 `nxt-kusj-dl-3tier`(MySQL 8.4, `db.t4g.micro`, 포트 3306, 퍼블릭 액세스, `us-east-1`)를 씁니다. 이전의 "RDS PostgreSQL을 직접 만든다"는 설계는 이 제한 때문에 폐기했습니다 ([10](./10-hackathon-aws-constraints.md#6-실측-결과)).

- 이 인스턴스 안에 전용 DB `kusj_dl_18`과 전용 사용자만 만듭니다. 전용 사용자는 그 DB에만 권한을 갖고 TLS 접속을 요구합니다(`REQUIRE SSL`).
- 인스턴스 설정, 다른 팀의 DB와 사용자 계정은 건드리지 않습니다. 쿼리도 `kusj_dl_18` 안에서만 실행합니다.
- 연결할 때 SSL을 켜고 세션 `time_zone='+00:00'`을 설정합니다.
- Secrets Manager와 SSM Parameter Store를 쓸 수 없으므로 접속 정보(호스트, 포트, DB 이름, 사용자, 비밀번호)는 EC2의 `.env`로 FastAPI에 주입합니다. `.env`는 저장소에 커밋하지 않고 실행 사용자만 읽도록 권한을 제한합니다.
- 한계: 3306이 인터넷에 열려 있어 DB 사용자 비밀번호가 유일한 방어선입니다. 같은 인스턴스를 다른 팀도 쓰므로 다른 팀이 접근할 수 있는 위험이 있습니다 ([03. 4.1절](./03-architecture.md#41-알려진-한계)).
