CREATE TABLE IF NOT EXISTS qd_cn_market_update_schedules (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES qd_users(id),
    name VARCHAR(80) NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    request_json JSONB NOT NULL,
    local_time VARCHAR(5) NOT NULL,
    next_at TIMESTAMPTZ NOT NULL,
    last_job_id BIGINT REFERENCES qd_cn_market_import_jobs(id),
    last_error VARCHAR(160) NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(user_id,name)
);
