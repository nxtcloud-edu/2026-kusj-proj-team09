-- ============================================================================
-- masking_jobs 테이블 (공유 RDS MySQL 8.4 / 전용 DB: kusj_dl_18)
-- - 개인정보 보호 원칙: 원본 파일명, OCR 텍스트, 탐지 좌표는 절대 저장하지 않고
--   작업 메타데이터와 유형별 탐지 건수(통계용)만 기록합니다.
-- - 모든 시각은 UTC 기준 DATETIME(6)로 저장하며 연결 시 time_zone='+00:00'을 강제합니다.
-- ============================================================================
CREATE TABLE IF NOT EXISTS masking_jobs (
    job_id            CHAR(36) PRIMARY KEY,               -- 작업 UUID (소문자 하이픈 형식)
    client_id         CHAR(36) NOT NULL,                  -- 브라우저 익명 사용자 ID (X-Client-Id)
    file_type         VARCHAR(16) NOT NULL,               -- 파일 유형 ('IMAGE', 'PDF')
    pipeline_mode     VARCHAR(24),                        -- Lambda 판별 모드 ('ELECTRONIC_PDF', 'SCANNED_PDF', 'HYBRID_PDF', 'IMAGE')
    page_count        INT NOT NULL DEFAULT 1,             -- 문서 페이지 수
    detected_count    INT NOT NULL DEFAULT 0,             -- 전체 탐지 건수
    detected_by_type  JSON,                               -- 유형별 탐지 건수 통계 (예: {"PHONE": 2})
    status            VARCHAR(16) NOT NULL,               -- 작업 상태 ('PROCESSING', 'COMPLETED', 'FAILED', 'DELETED')
    error_code        VARCHAR(64),                        -- 실패 시 표준 오류 코드
    s3_object_key     VARCHAR(255),                       -- 24시간 보관 선택 시 S3 결과 객체 키
    result_saved_at   DATETIME(6),                        -- 결과물 보관 완료 시각 (NULL이면 미보관)
    created_at        DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at        DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    completed_at      DATETIME(6),                        -- 탐지 완료 또는 실패 시각
    expires_at        DATETIME(6) NOT NULL DEFAULT (CURRENT_TIMESTAMP(6) + INTERVAL 24 HOUR), -- 생성 후 24시간 만료 시각
    deleted_at        DATETIME(6),                        -- 논리 삭제 시각
    INDEX idx_masking_jobs_client_created (client_id, created_at DESC), -- 사용자별 최신 이력 조회용 인덱스
    INDEX idx_masking_jobs_status (status)                              -- 상태별 조회/정리용 인덱스
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;