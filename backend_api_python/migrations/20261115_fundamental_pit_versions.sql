-- Preserve every imported revision and its actual availability timestamp.
ALTER TABLE qd_fundamental_snapshots
    ADD COLUMN IF NOT EXISTS announced_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS available_time TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS collected_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS availability_status VARCHAR(40) NOT NULL DEFAULT 'legacy_date',
    ADD COLUMN IF NOT EXISTS revision_id VARCHAR(64) NOT NULL DEFAULT '';

DO $$
DECLARE legacy_constraint RECORD;
BEGIN
    FOR legacy_constraint IN
        SELECT conname FROM pg_constraint
        WHERE conrelid = 'qd_fundamental_snapshots'::regclass
          AND contype = 'u'
          AND pg_get_constraintdef(oid) = 'UNIQUE (market, symbol, period_end, available_at, source)'
    LOOP
        EXECUTE format('ALTER TABLE qd_fundamental_snapshots DROP CONSTRAINT %I', legacy_constraint.conname);
    END LOOP;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS idx_fundamental_snapshot_revision
    ON qd_fundamental_snapshots(market, symbol, period_end, available_at, source, revision_id);
CREATE INDEX IF NOT EXISTS idx_fundamental_snapshot_available_time
    ON qd_fundamental_snapshots(market, symbol, available_time, period_end);
