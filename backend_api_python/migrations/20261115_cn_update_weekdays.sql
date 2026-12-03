ALTER TABLE qd_cn_market_update_schedules
    ADD COLUMN IF NOT EXISTS weekdays INTEGER[] NOT NULL DEFAULT ARRAY[0,1,2,3,4];
