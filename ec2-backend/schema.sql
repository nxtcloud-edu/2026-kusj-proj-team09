CREATE TABLE IF NOT EXISTS jobs (
    job_id UUID PRIMARY KEY,
    client_id UUID NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'PROCESSING',
    file_type VARCHAR(20) NOT NULL,
    pipeline_mode VARCHAR(30),
    page_count INT NOT NULL DEFAULT 1,
    detected_count INT NOT NULL DEFAULT 0,
    by_type JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_saved BOOLEAN NOT NULL DEFAULT FALSE,
    result_s3_key VARCHAR(255),
    error_code VARCHAR(50),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '24 hours')
);

CREATE INDEX IF NOT EXISTS idx_jobs_client_created
    ON jobs (client_id, created_at DESC);