CREATE TABLE IF NOT EXISTS qd_us_market_daily_bars (
    symbol VARCHAR(32) NOT NULL,
    bar_date DATE NOT NULL,
    bar_time BIGINT NOT NULL,
    open_price DOUBLE PRECISION NOT NULL CHECK (open_price > 0),
    high_price DOUBLE PRECISION NOT NULL CHECK (high_price > 0),
    low_price DOUBLE PRECISION NOT NULL CHECK (low_price > 0),
    close_price DOUBLE PRECISION NOT NULL CHECK (close_price > 0),
    volume DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK (volume >= 0),
    source VARCHAR(80) NOT NULL,
    collected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (symbol, bar_date),
    CHECK (high_price >= low_price)
);
CREATE INDEX IF NOT EXISTS idx_us_market_daily_bars_time
    ON qd_us_market_daily_bars(symbol, bar_time);
