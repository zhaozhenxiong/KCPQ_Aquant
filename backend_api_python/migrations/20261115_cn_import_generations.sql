ALTER TABLE qd_cn_market_import_items
    ADD COLUMN IF NOT EXISTS retry_generation INTEGER NOT NULL DEFAULT 0;
ALTER TABLE qd_cn_market_import_items
    ADD COLUMN IF NOT EXISTS work_request_json JSONB NOT NULL DEFAULT '{}';
