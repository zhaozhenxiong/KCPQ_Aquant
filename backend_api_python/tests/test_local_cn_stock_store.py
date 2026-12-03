"""Offline China A-share warehouse tests."""

import csv

import pytest

from app.data_sources.local_cn_stock import LocalCNStockStore


@pytest.mark.parametrize("configured", ["", "  "])
def test_blank_configured_warehouse_path_uses_default(monkeypatch, configured):
    from app.data_sources.local_cn_stock import DEFAULT_DB_PATH, default_cn_db_path

    monkeypatch.setenv("KCPQ_CN_DATA_DB", configured)
    assert default_cn_db_path() == DEFAULT_DB_PATH.resolve()


def bar(day, close=10.0, **overrides):
    row = {
        "day": day,
        "open": close,
        "high": close * 1.02,
        "low": close * 0.98,
        "close": close,
        "volume": 100_000,
        "amount": close * 100_000,
        "previous_close": 10.0,
    }
    row.update(overrides)
    return row


def test_offline_bars_filters_and_idempotent_upsert(tmp_path):
    store = LocalCNStockStore(tmp_path / "cn.db")
    rows = [bar("2026-01-05"), bar("2026-01-06", close=10.2)]
    assert store.write_bars(rows, symbol="000001.SZ", source="test") == 2
    assert store.write_bars(rows, symbol="000001.SZ", source="test") == 2
    klines = store.get_kline("CNStock:000001.SZ", limit=1, adjust="")
    assert len(klines) == 1
    assert klines[0]["date"] == "2026-01-06"
    assert klines[0]["close"] == 10.2
    assert store.coverage()["bar_count"] == 2


def test_qfq_does_not_use_adjustment_factor_after_request_cutoff(tmp_path):
    store = LocalCNStockStore(tmp_path / "cn.db")
    store.write_bars([
        bar("2026-01-05", adjustment_factor=1.0),
        bar("2026-01-06", adjustment_factor=1.0),
        bar("2026-01-07", adjustment_factor=2.0),
    ], symbol="600519.SH")
    cutoff = store.get_kline("600519.SH", adjust="")[1]["time"]
    historical = store.get_kline("600519.SH", before_time=cutoff, adjust="qfq")
    assert historical[0]["close"] == 10.0


def test_suspension_st_and_limit_flags_reach_strategy_schema(tmp_path):
    store = LocalCNStockStore(tmp_path / "cn.db")
    store.write_bars([
        bar("2026-01-05", open=11.0, high=11.0, low=11.0, close=11.0),
        bar("2026-01-06", suspended=True, volume=0, amount=0, previous_close=None),
        bar("2026-01-07", open=9.5, high=9.8, low=9.5, close=9.6, is_st=True, previous_close=None),
    ], symbol="600519.SH")
    rows = store.get_kline("600519.SH", adjust="")
    assert rows[0]["limit_up"] is True
    assert rows[1]["suspended"] is True
    assert rows[1]["close"] == 11.0
    assert rows[2]["limit_up_price"] == 11.55
    assert rows[2]["limit_down_price"] == 10.45
    assert rows[2]["limit_down"] is True


def test_chinese_csv_import_and_coverage(tmp_path):
    path = tmp_path / "bars.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["日期", "开盘", "最高", "最低", "收盘", "成交量", "成交额", "昨收"])
        writer.writeheader()
        writer.writerow({"日期": "20260105", "开盘": 8, "最高": 8.5, "最低": 7.9, "收盘": 8.2, "成交量": 1000, "成交额": 8200, "昨收": 8})
    store = LocalCNStockStore(tmp_path / "cn.db")
    result = store.import_csv(path, symbol="300750.SZ")
    assert result["rows_written"] == 1
    assert result["coverage"]["symbols"][0]["board"] == "ChiNext"
    assert store.get_kline("300750", adjust="")[0]["close"] == 8.2


def test_invalid_ohlc_is_rejected(tmp_path):
    store = LocalCNStockStore(tmp_path / "cn.db")
    with pytest.raises(ValueError):
        store.write_bars([bar("2026-01-05", open=0)], symbol="000001.SZ")


def test_minute_gap_audit_respects_page_edges_and_lunch():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    def observed(clock):
        stamp = datetime.fromisoformat(f"2026-11-13T{clock}:00").replace(tzinfo=ZoneInfo("Asia/Shanghai"))
        return {"date": "2026-11-13", "time": int(stamp.timestamp())}

    rows = [observed("11:28"), observed("13:00"), observed("13:01")]
    gaps = list(LocalCNStockStore._missing_minute_times(rows, "1m", within_page=True))
    assert gaps == [observed("11:29")["time"]]
    assert LocalCNStockStore._missing_minute_bars(rows, "1m") == 237


def test_paginated_coverage_includes_native_minute_counts(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    store = LocalCNStockStore(tmp_path / "cn.db")
    stamp = int(datetime(2026, 11, 13, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp())
    store.write_minute_bars([
        {"time": stamp, "open": 10, "high": 10, "low": 10, "close": 10, "volume": 100, "amount": 1000}
    ], symbol="000001.SZ", timeframe="1m", source="test")
    detail = store.coverage_page()["symbols"][0]["timeframes"]["1m"]
    assert detail["bars"] == 1 and detail["first_time"] == stamp and detail["source"] == "test"
