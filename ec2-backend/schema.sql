CREATE TABLE IF NOT EXISTS masking_jobs (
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

CREATE INDEX IF NOT EXISTS idx_masking_jobs_client_created
    ON masking_jobs (client_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_masking_jobs_status
    ON masking_jobs (status);