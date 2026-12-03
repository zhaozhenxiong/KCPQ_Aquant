-- Original public disclosures and their local, content-addressed copies.
CREATE TABLE IF NOT EXISTS qd_cn_filing_announcements (
    id BIGSERIAL PRIMARY KEY,
    source VARCHAR(80) NOT NULL,
    announcement_id VARCHAR(120) NOT NULL,
    symbol VARCHAR(80) NOT NULL,
    title TEXT NOT NULL,
    announced_at TIMESTAMPTZ,
    announced_date DATE NOT NULL,
    available_time TIMESTAMPTZ NOT NULL,
    original_url TEXT NOT NULL,
    document_url TEXT NOT NULL,
    document_type VARCHAR(40) NOT NULL,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status VARCHAR(30) NOT NULL DEFAULT 'listed',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_attempt_at TIMESTAMPTZ,
    last_error TEXT NOT NULL DEFAULT '',
    claim_token VARCHAR(40),
    lease_until TIMESTAMPTZ,
    UNIQUE(source, announcement_id)
);
CREATE INDEX IF NOT EXISTS idx_cn_filing_announcement_symbol
    ON qd_cn_filing_announcements(symbol, announced_date DESC);

CREATE TABLE IF NOT EXISTS qd_cn_filing_documents (
    id BIGSERIAL PRIMARY KEY,
    announcement_id BIGINT NOT NULL REFERENCES qd_cn_filing_announcements(id),
    content_hash VARCHAR(64) NOT NULL,
    object_key TEXT NOT NULL,
    byte_size BIGINT NOT NULL CHECK(byte_size > 0),
    retrieved_url TEXT NOT NULL,
    content_type VARCHAR(80) NOT NULL DEFAULT 'application/pdf',
    available_time TIMESTAMPTZ NOT NULL,
    availability_status VARCHAR(40) NOT NULL,
    collected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE(announcement_id, content_hash)
);

CREATE TABLE IF NOT EXISTS qd_cn_filing_extractions (
    id BIGSERIAL PRIMARY KEY,
    document_id BIGINT NOT NULL REFERENCES qd_cn_filing_documents(id),
    parser_version VARCHAR(120) NOT NULL,
    extraction_hash VARCHAR(64) NOT NULL,
    status VARCHAR(30) NOT NULL,
    period_end DATE,
    facts_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(document_id, parser_version, extraction_hash)
);

CREATE TABLE IF NOT EXISTS qd_cn_share_observations (
    id BIGSERIAL PRIMARY KEY,
    symbol VARCHAR(80) NOT NULL,
    effective_date DATE NOT NULL,
    announced_at TIMESTAMPTZ,
    announced_date DATE,
    available_time TIMESTAMPTZ NOT NULL,
    total_shares DOUBLE PRECISION CHECK(total_shares > 0),
    source VARCHAR(80) NOT NULL,
    source_record_id VARCHAR(160) NOT NULL,
    revision_id VARCHAR(64) NOT NULL UNIQUE,
    availability_status VARCHAR(40) NOT NULL,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_cn_share_pit
    ON qd_cn_share_observations(symbol, effective_date, available_time);

ALTER TABLE qd_fundamental_sync_jobs
    ADD COLUMN IF NOT EXISTS options_json JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE qd_fundamental_sync_items
    ADD COLUMN IF NOT EXISTS result_json JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE qd_fundamental_sync_schedules
    ADD COLUMN IF NOT EXISTS options_json JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE qd_fundamental_sync_jobs
    DROP CONSTRAINT IF EXISTS qd_fundamental_sync_jobs_mode_check;
ALTER TABLE qd_fundamental_sync_jobs
    ADD CONSTRAINT qd_fundamental_sync_jobs_mode_check CHECK(mode IN ('history', 'current', 'archive'));
