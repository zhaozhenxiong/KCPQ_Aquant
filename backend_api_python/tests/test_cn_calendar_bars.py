"""Calendar chart aggregation preserves observed prices and availability."""

from datetime import datetime

import pytest

from app.data_sources.local_cn_stock import LocalCNStockStore
from app.services.strategy_v2.frequencies import normalize_frequency, periods_per_year


@pytest.mark.parametrize("timeframe,end,cutoff", [
    ("1mo", "2026-01-31", "2026-01-30T07:00:00+00:00"),
    ("3mo", "2026-03-31", "2026-03-31T07:00:00+00:00"),
    ("6mo", "2026-06-30", "2026-06-30T07:00:00+00:00"),
])
def test_completed_calendar_boundaries_and_ohlcv(tmp_path, timeframe, end, cutoff):
    store = LocalCNStockStore(tmp_path / "calendar.db")
    store.write_bars([
        {"day": "2026-01-05", "open": 10, "high": 12, "low": 9, "close": 11, "volume": 100, "amount": 1100, "previous_close": None},
        {"day": "2026-01-06", "open": 11, "high": 13, "low": 10, "close": 12, "volume": 200, "amount": 2400, "previous_close": 11},
    ], symbol="000001.SZ", source="akshare-test")
    stamp = int(datetime.fromisoformat(cutoff).timestamp())
    assert store.get_kline("000001.SZ", timeframe, before_time=stamp - 1, adjust="") == []
    rows = store.get_kline("000001.SZ", timeframe, before_time=stamp, adjust="")
    assert len(rows) == 1
    row = rows[0]
    assert [row[key] for key in ("open", "high", "low", "close", "volume", "amount")] == [10, 13, 9, 12, 300, 3500]
    assert row["period_start"] == "2026-01-01"
    assert row["period_end"] == end
    assert row["closed_at"] == stamp
    assert row["previous_close"] is None
    assert row["previous_close_basis"] == "unavailable"
    assert row["expected_sessions"] > row["observed_sessions"] == 2
    assert row["coverage_state"] == "gap_audit_required"
    assert store.get_kline("000001.SZ", timeframe, before_time=stamp, after_time=row["time"] + 1, adjust="") == []


def test_calendar_frequencies_do_not_change_minutes():
    assert normalize_frequency("1m") == "1m"
    assert normalize_frequency("monthly") == "1mo"
    assert [periods_per_year(period, ["CNStock"]) for period in ("1mo", "3mo", "6mo")] == [12, 4, 2]
