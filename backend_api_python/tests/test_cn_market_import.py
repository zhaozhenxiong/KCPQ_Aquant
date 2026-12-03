"""Incremental market imports and complete local timeframe regressions."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from app.data_sources.local_cn_stock import LocalCNStockStore
from app.services.cn_market_import import import_symbol, validate_request


def daily(day, close=10):
    return {
        "day": day,
        "open": 10,
        "high": max(11, close),
        "low": 9,
        "close": close,
        "volume": 100,
        "amount": 1000,
        "previous_close": 10,
    }


def provider(day="2025-11-03", close=10):
    return {
        "日期": day,
        "开盘": 10,
        "最高": max(11, close),
        "最低": 9,
        "收盘": close,
        "成交量": 3,
        "成交额": 3000,
        "涨跌额": close - 10,
    }


def test_import_replay_overlap_correction_and_units(tmp_path):
    store = LocalCNStockStore(tmp_path / "data.db")
    args = dict(
        symbol="600000.SH",
        timeframe="1d",
        start_date="2025-11-03",
        end_date="2025-11-04",
        attempts=1,
    )
    fetch = lambda *args: pd.DataFrame([provider(), provider("2025-11-04")])
    first = import_symbol(store, **args, batch_key="first", fetcher=fetch)
    assert first["status"] == "complete"
    assert first["inserted"] == 2
    assert store.get_kline("600000.SH", adjust="")[0]["volume"] == 300
    replay = import_symbol(
        store,
        **args,
        batch_key="first",
        fetcher=lambda *args: pytest.fail("replay fetched"),
    )
    assert replay == first
    overlap = import_symbol(store, **args, batch_key="overlap", fetcher=fetch)
    assert overlap["skipped"] == 2
    changed = import_symbol(
        store,
        **args,
        batch_key="correction",
        fetcher=lambda *args: pd.DataFrame([provider(close=10.5)]),
    )
    assert changed["updated"] == 1
    assert store.coverage()["bar_count"] == 2


def test_source_conflict_bad_rows_and_retry(tmp_path):
    store = LocalCNStockStore(tmp_path / "data.db")
    store.write_bars([daily("2025-11-03")], symbol="600000.SH", source="synthetic-demo")
    args = dict(
        symbol="600000.SH",
        timeframe="1d",
        start_date="2025-11-03",
        end_date="2025-11-04",
        attempts=1,
    )
    conflict = import_symbol(
        store,
        **args,
        batch_key="conflict",
        fetcher=lambda *args: pd.DataFrame([provider()]),
    )
    assert conflict["status"] == "failed"
    assert "Source conflict" in conflict["error"]
    assert store.get_kline("600000.SH", adjust="")[0]["source"] == "synthetic-demo"
    with pytest.raises(ValueError, match="different request"):
        import_symbol(store, **{**args, "symbol": "600519.SH"}, batch_key="conflict")
    bad = provider("2025-11-04")
    bad["开盘"] = float("nan")
    report = import_symbol(
        store,
        **{**args, "symbol": "600519.SH"},
        batch_key="bad",
        fetcher=lambda *args: pd.DataFrame([provider(), bad]),
    )
    assert report["status"] == "partial"
    assert len(report["rejected"]) == 1
    assert store.coverage()["bar_count"] == 2


def test_calendar_validation_gaps_and_invalid_ohlc_are_atomic(tmp_path):
    store = LocalCNStockStore(tmp_path / "data.db")
    with pytest.raises(ValueError, match="exchange session"):
        store.write_bars([daily("2025-11-03"), daily("2025-11-08")], symbol="600000.SH")
    assert store.coverage()["bar_count"] == 0
    for overrides in ({"high": 9}, {"volume": float("inf")}, {"adjustment_factor": 0}):
        with pytest.raises(ValueError):
            store.write_bars([{**daily("2025-11-03"), **overrides}], symbol="600000.SH")
    store.write_bars([daily("2025-11-03"), daily("2025-11-05")], symbol="600000.SH")
    coverage = store.coverage()["symbols"][0]
    assert coverage["missing_sessions"] == ["2025-11-04"]
    assert len(coverage["intervals"]) == 2


def test_weekly_requires_complete_week_and_historical_cutoff(tmp_path):
    store = LocalCNStockStore(tmp_path / "data.db")
    store.write_bars(
        [daily(f"2025-11-0{day}", close=10 + day / 10) for day in range(3, 8)],
        symbol="600000.SH",
    )
    friday_noon = int(
        datetime(2025, 11, 7, 12, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
    )
    assert store.get_kline("600000.SH", "1w", before_time=friday_noon, adjust="") == []
    rows = store.get_kline(
        "600000.SH", "1w", before_time=friday_noon + 4 * 3600, adjust=""
    )
    assert len(rows) == 1
    assert rows[0]["volume"] == 500
    assert rows[0]["amount"] == 5000
    assert rows[0]["source"] == "local"
    assert rows[0]["close"] == pytest.approx(10.7)
    assert rows[0]["closed_at"] <= friday_noon + 4 * 3600


def minute_rows(start, count):
    return [
        {
            "time": int((start + timedelta(minutes=index)).timestamp()),
            "open": 10,
            "high": 11,
            "low": 9,
            "close": 10.1,
            "volume": 100,
            "amount": 1000,
        }
        for index in range(count)
    ]


def test_minute_aggregation_respects_lunch_missing_bars_and_cutoff(tmp_path):
    store = LocalCNStockStore(tmp_path / "data.db")
    morning = datetime(2025, 11, 3, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    afternoon = morning.replace(hour=13, minute=0)
    store.write_minute_bars(
        minute_rows(morning, 120) + minute_rows(afternoon, 120), symbol="600000.SH"
    )
    hours = store.get_kline("600000.SH", "1h", adjust="")
    assert [
        datetime.fromtimestamp(row["time"], ZoneInfo("Asia/Shanghai")).strftime("%H:%M")
        for row in hours
    ] == ["09:30", "10:30", "13:00", "14:00"]
    assert all(row["volume"] == 6000 and row["amount"] == 60000 for row in hours)
    cutoff = int((morning + timedelta(minutes=4, seconds=59)).timestamp())
    assert store.get_kline("600000.SH", "5m", before_time=cutoff, adjust="") == []
    assert (
        len(store.get_kline("600000.SH", "5m", before_time=cutoff + 1, adjust="")) == 1
    )
    with store._connect() as connection:
        connection.execute(
            "DELETE FROM minute_bars WHERE time=?", (int(morning.timestamp()),)
        )
    assert len(store.get_kline("600000.SH", "1h", adjust="")) == 3
    with pytest.raises(ValueError, match="trading segment"):
        store.write_minute_bars(
            minute_rows(morning.replace(hour=12), 1), symbol="600000.SH"
        )


def test_minute_provider_end_labels_and_invalid_open_are_reported(tmp_path):
    store = LocalCNStockStore(tmp_path / "data.db")
    rows = [
        {
            "时间": "2025-11-03 09:35:00",
            "开盘": 10,
            "收盘": 10,
            "最高": 11,
            "最低": 9,
            "成交量": 3,
            "成交额": 3000,
        },
        {
            "时间": "2025-11-03 09:40:00",
            "开盘": 0,
            "收盘": 10,
            "最高": 11,
            "最低": 9,
            "成交量": 3,
            "成交额": 3000,
        },
    ]
    report = import_symbol(
        store,
        symbol="600000.SH",
        timeframe="5m",
        start_date="2025-11-03",
        end_date="2025-11-03",
        batch_key="minute",
        fetcher=lambda *args: pd.DataFrame(rows),
        attempts=1,
    )
    assert report["status"] == "partial"
    bars = store.get_kline("600000.SH", "5m", adjust="")
    assert len(bars) == 1
    assert (
        datetime.fromtimestamp(bars[0]["time"], ZoneInfo("Asia/Shanghai")).strftime(
            "%H:%M"
        )
        == "09:30"
    )


def test_import_validation_and_finite_retry(tmp_path):
    for payload in (
        {},
        {
            "symbols": ["600000.SH"],
            "start_date": "2025-11-05",
            "end_date": "2025-11-03",
        },
    ):
        with pytest.raises(ValueError):
            validate_request(payload)
    attempts = []

    def fetch(*args):
        attempts.append(1)
        if len(attempts) < 2:
            raise TimeoutError("provider timeout")
        return pd.DataFrame([provider()])

    report = import_symbol(
        LocalCNStockStore(tmp_path / "data.db"),
        symbol="600000.SH",
        timeframe="1d",
        start_date="2025-11-03",
        end_date="2025-11-03",
        batch_key="retry",
        fetcher=fetch,
        delay_seconds=0,
    )
    assert report["status"] == "complete"
    assert len(attempts) == 2


def test_incremental_cursor_retains_overlap_and_backfills_gaps(tmp_path):
    store = LocalCNStockStore(tmp_path / "data.db")
    days = ["2025-11-03", "2025-11-04", "2025-11-05", "2025-11-06", "2025-11-07"]
    store.write_bars(
        [daily(day) for day in days], symbol="600000.SH", source="akshare-eastmoney"
    )
    calls = []

    def fetch(symbol, timeframe, start, end):
        calls.append(start)
        return pd.DataFrame([provider(day) for day in days if day >= start])

    args = dict(
        symbol="600000.SH",
        timeframe="1d",
        start_date=days[0],
        end_date=days[-1],
        fetcher=fetch,
        attempts=1,
        overlap_sessions=2,
    )
    report = import_symbol(store, **args, batch_key="overlap")
    assert report["effective_start"] == "2025-11-06"
    with store._connect() as connection:
        connection.execute("DELETE FROM daily_bars WHERE day='2025-11-04'")
    report = import_symbol(store, **args, batch_key="backfill")
    assert report["effective_start"] == "2025-11-04"
    assert report["inserted"] == 1
    assert not store.coverage()["symbols"][0]["missing_sessions"]


def test_raw_online_import_rejects_unverified_adjustment(tmp_path):
    store = LocalCNStockStore(tmp_path / "data.db")
    store.write_bars(
        [daily("2025-11-03")], symbol="600000.SH", source="akshare-eastmoney"
    )
    assert (
        store.get_kline("600000.SH", adjust="")[0]["adjustment_factors_available"]
        is False
    )
    with pytest.raises(ValueError, match="verified adjustment factors"):
        store.get_kline("600000.SH", adjust="qfq")


@pytest.mark.parametrize("timeframe", ["1d", "1m"])
def test_concurrent_different_sources_cannot_overwrite_each_other(
    tmp_path, monkeypatch, timeframe
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    import time
    from app.data_sources import local_cn_stock as module

    store = LocalCNStockStore(tmp_path / "source-race.db")
    barrier = Barrier(2)
    original = module._validate_source

    def delayed_validation(existing, source):
        if existing is None:
            time.sleep(0.1)
        original(existing, source)

    monkeypatch.setattr(module, "_validate_source", delayed_validation)
    start = datetime(2025, 11, 3, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))

    def write(source):
        barrier.wait(timeout=5)
        try:
            if timeframe == "1d":
                store.write_bars(
                    [daily("2025-11-03")], symbol="600000.SH", source=source
                )
            else:
                store.write_minute_bars(
                    minute_rows(start, 1), symbol="600000.SH", source=source
                )
            return "written", source
        except ValueError as exc:
            assert "Source conflict" in str(exc)
            return "rejected", source

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, ["synthetic-demo", "akshare-eastmoney"]))
    written = [source for status, source in results if status == "written"]
    assert len(written) == 1
    rows = store.get_kline("600000.SH", timeframe, adjust="")
    assert len(rows) == 1
    assert rows[0]["source"] == written[0]


def test_native_minute_history_survives_unrelated_finer_imports(tmp_path):
    store = LocalCNStockStore(tmp_path / "frequencies.db")
    monday = datetime(2025, 11, 3, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    tuesday = monday + timedelta(days=1)
    native = minute_rows(monday, 1)
    store.write_minute_bars(native, symbol="600000.SH", timeframe="5m")
    cutoff = int(monday.replace(hour=15).timestamp())
    before = store.get_kline("600000.SH", "5m", before_time=cutoff, adjust="")
    assert len(before) == 1
    store.write_minute_bars(minute_rows(tuesday, 1), symbol="600000.SH")
    assert store.get_kline("600000.SH", "5m", before_time=cutoff, adjust="") == before
    assert len(store.get_kline("600000.SH", "5m", adjust="")) == 1
    store.write_minute_bars(
        minute_rows(tuesday + timedelta(minutes=1), 4), symbol="600000.SH"
    )
    combined = store.get_kline("600000.SH", "5m", adjust="")
    assert len(combined) == 2
    assert combined[0] == before[0]
    assert combined[1]["volume"] == 500
    native_tuesday = [{**minute_rows(tuesday, 1)[0], "volume": 2000}]
    store.write_minute_bars(native_tuesday, symbol="600000.SH", timeframe="5m")
    assert store.get_kline("600000.SH", "5m", adjust="")[-1]["volume"] == 2000


def test_finer_native_precedence_is_selected_per_complete_bucket(tmp_path):
    store = LocalCNStockStore(tmp_path / "buckets.db")
    monday = datetime(2025, 11, 3, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    native_five = [
        minute_rows(monday + timedelta(minutes=offset), 1)[0] for offset in (0, 5, 10)
    ]
    store.write_minute_bars(native_five, symbol="600000.SH", timeframe="5m")
    store.write_minute_bars(
        minute_rows(monday + timedelta(minutes=15), 15), symbol="600000.SH"
    )
    result = store.get_kline("600000.SH", "15m", adjust="")
    assert len(result) == 2
    assert result[0]["volume"] == 300
    assert result[1]["volume"] == 1500


def sina_process_response():
    import json
    from types import SimpleNamespace

    rows = [
        {
            "day": "2026-11-12 09:35:00",
            "open": "10.140",
            "high": "10.170",
            "low": "10.080",
            "close": "10.110",
            "volume": "3419500",
            "amount": "34586314.9756",
        },
        {
            "day": "2026-11-11 09:35:00",
            "open": "0",
            "high": "0",
            "low": "0",
            "close": "0",
            "volume": "0",
            "amount": "0",
        },
    ]
    return SimpleNamespace(
        returncode=0,
        stdout=json.dumps(
            {"rows": rows, "method": "stock_zh_a_minute", "provider_version": "1.19.1"}
        ),
    )


def eastmoney_process_response(rows=None, error_type=None):
    import json
    from types import SimpleNamespace

    payload = {
        "rows": rows or [],
        "method": "stock_zh_a_hist_min_em",
        "provider_version": "1.19.1",
    }
    if error_type:
        payload = {"error_type": error_type}
    return SimpleNamespace(
        returncode=2 if error_type else 0, stdout=json.dumps(payload)
    )


@pytest.mark.parametrize("primary_result", ["failed", "empty", "timeout"])
def test_sina_fallback_preserves_shares_timestamps_and_source(
    tmp_path, monkeypatch, primary_result
):
    from app.services import cn_market_import as importer

    process_calls = []

    def run(args, **kwargs):
        process_calls.append((args, kwargs))
        if args[3] == importer.SOURCE:
            if primary_result == "timeout":
                raise importer.subprocess.TimeoutExpired(
                    cmd="private primary arguments", timeout=30
                )
            return eastmoney_process_response(
                error_type="ConnectionError" if primary_result == "failed" else None
            )
        return sina_process_response()

    monkeypatch.setattr(importer.subprocess, "run", run)
    store = LocalCNStockStore(tmp_path / "sina.db")
    report = import_symbol(
        store,
        symbol="600000.SH",
        timeframe="5m",
        start_date="2026-11-12",
        end_date="2026-11-13",
        batch_key="sina",
        attempts=1,
    )
    assert report["status"] == "complete"
    assert report["source"] == "akshare-sina"
    assert report["provider_method"] == "stock_zh_a_minute"
    assert report["provider_version"] == "1.19.1"
    assert report["input_volume_unit"] == "share"
    assert report["timestamp_label"] == "end"
    assert (
        report["fallback_reason"]
        == {
            "failed": "eastmoney:ConnectionError",
            "empty": "eastmoney:empty_response",
            "timeout": "eastmoney:TimeoutExpired",
        }[primary_result]
    )
    assert "private" not in str(report)
    rows = store.get_kline("600000.SH", "5m", adjust="")
    assert len(rows) == 1
    assert rows[0]["volume"] == 3419500
    assert rows[0]["amount"] == pytest.approx(34586314.9756)
    assert rows[0]["source"] == "akshare-sina"
    assert (
        datetime.fromtimestamp(rows[0]["time"], ZoneInfo("Asia/Shanghai")).strftime(
            "%H:%M"
        )
        == "09:30"
    )
    assert [call[0][3] for call in process_calls] == [
        "akshare-eastmoney",
        "akshare-sina",
    ]
    assert process_calls[0][0][4:6] == ["600000", "5"]
    assert process_calls[1][0][4:6] == ["sh600000", "5"]
    assert all(call[1]["timeout"] == 30 for call in process_calls)
    with store._connect() as connection:
        assert (
            connection.execute("SELECT source FROM market_import_batches").fetchone()[
                "source"
            ]
            == "akshare-sina"
        )
    with pytest.raises(ValueError, match="raw prices"):
        store.get_kline("600000.SH", "5m", adjust="qfq")


def test_sina_fallback_cannot_replace_overlapping_eastmoney_bars(tmp_path, monkeypatch):
    from app.services import cn_market_import as importer

    store = LocalCNStockStore(tmp_path / "sources.db")
    start = datetime(2026, 11, 12, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    store.write_minute_bars(
        minute_rows(start, 1),
        symbol="600000.SH",
        timeframe="5m",
        source="akshare-eastmoney",
    )
    monkeypatch.setattr(
        importer.subprocess,
        "run",
        lambda args, **kwargs: (
            eastmoney_process_response()
            if args[3] == importer.SOURCE
            else sina_process_response()
        ),
    )
    report = import_symbol(
        store,
        symbol="600000.SH",
        timeframe="5m",
        start_date="2026-11-12",
        end_date="2026-11-13",
        batch_key="conflicting-sina",
        attempts=1,
    )
    assert report["status"] == "failed"
    assert report["source"] == "akshare-sina"
    assert "Source conflict" in report["error"]
    rows = store.get_kline("600000.SH", "5m", adjust="")
    assert len(rows) == 1
    assert rows[0]["volume"] == 100
    assert rows[0]["source"] == "akshare-eastmoney"


def test_sina_subprocess_timeout_preserves_failure_provenance(tmp_path, monkeypatch):
    from app.services import cn_market_import as importer

    def timeout(args, **kwargs):
        if args[3] == importer.SOURCE:
            return eastmoney_process_response()
        raise importer.subprocess.TimeoutExpired(
            cmd="private process arguments", timeout=30
        )

    monkeypatch.setattr(importer.subprocess, "run", timeout)
    store = LocalCNStockStore(tmp_path / "timeout.db")
    report = import_symbol(
        store,
        symbol="600000.SH",
        timeframe="5m",
        start_date="2026-11-12",
        end_date="2026-11-13",
        batch_key="sina-timeout",
        attempts=1,
    )
    assert report["status"] == "failed"
    assert report["source"] == "akshare-sina"
    assert report["fallback_reason"] == "eastmoney:empty_response"
    assert report["error_type"] == "TimeoutExpired"
    assert "private" not in report["error"]
    assert store.coverage()["bar_count"] == 0


def test_healthy_eastmoney_minutes_never_invoke_sina(tmp_path, monkeypatch):
    from app.services import cn_market_import as importer

    def primary(args, **kwargs):
        assert args[3] == importer.SOURCE, "unexpected Sina fallback"
        assert kwargs["timeout"] == 30
        return eastmoney_process_response(
            [
                {
                    "时间": "2026-11-12 09:35:00",
                    "开盘": 10,
                    "最高": 11,
                    "最低": 9,
                    "收盘": 10,
                    "成交量": 3,
                    "成交额": 3000,
                }
            ]
        )

    monkeypatch.setattr(importer.subprocess, "run", primary)
    store = LocalCNStockStore(tmp_path / "eastmoney.db")
    report = import_symbol(
        store,
        symbol="600000.SH",
        timeframe="5m",
        start_date="2026-11-12",
        end_date="2026-11-13",
        batch_key="primary",
        attempts=1,
    )
    assert report["status"] == "complete"
    assert report["source"] == "akshare-eastmoney"
    assert "fallback_reason" not in report
    assert store.get_kline("600000.SH", "5m", adjust="")[0]["volume"] == 300


def test_coverage_exposes_daily_and_minute_sources_per_timeframe(tmp_path):
    store = LocalCNStockStore(tmp_path / "coverage-provenance.db")
    store.write_bars(
        [daily("2025-11-03")], symbol="600000.SH", source="akshare-eastmoney"
    )
    start = datetime(2025, 11, 3, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    store.write_minute_bars(
        minute_rows(start, 1), symbol="600000.SH", timeframe="5m", source="akshare-sina"
    )
    row = store.coverage()["symbols"][0]
    assert row["sources"] == ["akshare-eastmoney", "akshare-sina"]
    assert row["timeframes"]["1d"]["sources"] == ["akshare-eastmoney"]
    assert row["timeframes"]["5m"]["sources"] == ["akshare-sina"]
    assert "akshare-sina" in row["source"]


def test_aggregates_preserve_mixed_synthetic_data_flags(tmp_path):
    store = LocalCNStockStore(tmp_path / "mixed-provenance.db")
    store.write_bars(
        [daily("2025-11-03"), daily("2025-11-04")],
        symbol="600000.SH",
        source="synthetic-demo",
    )
    store.write_bars(
        [daily(f"2025-11-0{day}") for day in (5, 6, 7)],
        symbol="600000.SH",
        source="akshare-eastmoney",
    )
    week = store.get_kline("600000.SH", "1w", adjust="")[0]
    assert week["data_kind"] == "mixed"
    assert week["contains_synthetic"] is True
    assert week["sources"] == ["akshare-eastmoney", "synthetic-demo"]
    start = datetime(2025, 11, 3, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
    store.write_minute_bars(
        minute_rows(start, 1), symbol="600000.SH", source="synthetic-demo"
    )
    store.write_minute_bars(
        minute_rows(start + timedelta(minutes=1), 4),
        symbol="600000.SH",
        source="akshare-sina",
    )
    minute = store.get_kline("600000.SH", "5m", adjust="")[0]
    assert minute["data_kind"] == "mixed"
    assert minute["contains_synthetic"] is True
    assert minute["sources"] == ["akshare-sina", "synthetic-demo"]


def test_concurrent_batches_count_committed_changes_and_keep_revisions(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    store = LocalCNStockStore(tmp_path / "atomic.db")
    request = dict(symbol="600000.SH", timeframe="1d", start_date="2025-11-03", end_date="2025-11-03", attempts=1)
    def execute(key, close=10):
        return import_symbol(store, **request, batch_key=key, fetcher=lambda *args: pd.DataFrame([provider(close=close)]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(execute, ["concurrent-a", "concurrent-b"]))
    assert sum(row["inserted"] for row in results) == 1
    assert sum(row["skipped"] for row in results) == 1
    with ThreadPoolExecutor(max_workers=2) as pool:
        replay = list(pool.map(lambda _: execute("same-revision", 10.5), range(2)))
    assert replay[0] == replay[1] and replay[0]["updated"] == 1
    with store._connect() as connection:
        revisions = connection.execute("SELECT * FROM market_bar_revisions").fetchall()
    assert len(revisions) == 1
    import json
    assert json.loads(revisions[0]["before_json"])["close"] == 10
    assert json.loads(revisions[0]["after_json"])["close"] == 10.5


def test_old_issuer_outside_target_requires_positive_provider_history(tmp_path):
    store = LocalCNStockStore(tmp_path / "old.db")
    frame = pd.DataFrame([provider("2004-04-28")])
    frame.attrs.update(source="akshare-tencent", provider_available_start="1992-05-06", provider_available_end="2004-04-28")
    result = import_symbol(store, symbol="000013.SZ", timeframe="1d", start_date="2015-01-01", end_date="2026-11-13", batch_key="old", fetcher=lambda *args: frame, attempts=1)
    assert result["status"] == "complete"
    assert result["availability_state"] == "provider_history_outside_requested_interval"
    assert result["rows_written"] == 0 and result["coverage_verified"] is False


def test_future_updates_prefer_the_stored_minute_provider(monkeypatch):
    from app.services import cn_market_import as importer
    calls = []
    def fetch(source, *args):
        calls.append(source)
        frame = pd.DataFrame([{'close': 10}])
        frame.attrs['source'] = source
        return frame
    monkeypatch.setattr(importer, '_fetch_minute_provider', fetch)
    result = importer._fetch('600000.SH', '5m', '2026-11-12', '2026-11-13', preferred_source=importer.SINA_SOURCE)
    assert calls == [importer.SINA_SOURCE] and result.attrs['source'] == importer.SINA_SOURCE


def test_minute_history_outside_window_retains_positive_source_evidence(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from app.services import cn_market_import as importer

    calls = []
    def fetch(args, **kwargs):
        calls.append(args[3])
        return SimpleNamespace(returncode=0, stdout=json.dumps({
            'rows': [{'day':'2026-10-30 15:00:00','open':10,'high':10,'low':10,'close':10,'volume':100,'amount':1000}],
            'method':'stock_zh_a_minute','provider_version':'1.19.1',
        }))
    monkeypatch.setattr(importer.subprocess, 'run', fetch)
    frame = importer._fetch('600000.SH','5m','2026-11-09','2026-11-13',preferred_source=importer.SINA_SOURCE)
    assert frame.empty and calls == [importer.SINA_SOURCE]
    store = LocalCNStockStore(tmp_path/'old-minute.db')
    report = importer.import_symbol(store,symbol='600000.SH',timeframe='5m',start_date='2026-11-09',
        end_date='2026-11-13',batch_key='old-minute',fetcher=lambda *args:frame)
    assert report['status']=='complete' and report['rows_written']==0
    assert report['provider_available_end']=='2026-10-30' and report['coverage_verified'] is False


def test_valid_provider_bar_without_previous_close_is_preserved_as_unknown(tmp_path):
    store=LocalCNStockStore(tmp_path/'nullable.db')
    frame=pd.DataFrame([{key:value for key,value in provider().items() if key!='涨跌额'}])
    result=import_symbol(store,symbol='600000.SH',timeframe='1d',start_date='2025-11-03',end_date='2025-11-03',batch_key='unknown-reference',fetcher=lambda *args:frame)
    assert result['status']=='complete' and result['inserted']==1
    row=store.get_kline('600000.SH',adjust='')[0]
    assert row['close']==10 and row['previous_close'] is None and row['previous_close_basis']=='unavailable'


def test_missing_incoming_reference_retains_existing_known_provider_context(tmp_path):
    store=LocalCNStockStore(tmp_path/'reference-context.db')
    arguments=dict(symbol='600000.SH',timeframe='1d',start_date='2025-11-03',end_date='2025-11-03')
    import_symbol(store,**arguments,batch_key='known',fetcher=lambda *args:pd.DataFrame([provider()]))
    missing={key:value for key,value in provider().items() if key!='涨跌额'}
    result=import_symbol(store,**arguments,batch_key='missing-context',fetcher=lambda *args:pd.DataFrame([missing]))
    assert result['updated']==0 and result['skipped']==1 and result['retained_reference_count']==1
    assert store.get_kline('600000.SH',adjust='')[0]['previous_close']==10


@pytest.mark.parametrize('multiplier', [1,100])
def test_tencent_sz000_mixed_historical_volume_units_are_reconciled(multiplier):
    from app.services.cn_market_import import _tencent_volume_multiplier
    frame=pd.DataFrame([{'成交量':10000/multiplier,'成交额':100000,'最低':9,'最高':11}])
    assert _tencent_volume_multiplier(frame)==multiplier


def test_tencent_volume_rejects_inconsistent_units_within_one_frame():
    from app.services.cn_market_import import _tencent_volume_multiplier
    frame=pd.DataFrame([
        {'成交量':10000,'成交额':100000,'最低':9,'最高':11},
        {'成交量':100,'成交额':100000,'最低':9,'最高':11},
    ])
    with pytest.raises(ValueError,match='ambiguous or inconsistent'):
        _tencent_volume_multiplier(frame)


@pytest.mark.parametrize(('symbol','sdk_volume','multiplier'), [('000001.SZ',100,100),('000022.SZ',10000,1)])
def test_tencent_provider_adapter_preserves_share_contract_and_unit_evidence(monkeypatch,symbol,sdk_volume,multiplier):
    import json
    from types import SimpleNamespace
    from app.services import cn_market_import as importer
    result={'rows':[{'日期':'2025-11-03','开盘':10,'最高':11,'最低':9,'收盘':10,
        '成交量':sdk_volume,'成交额':100000,'前收盘':10}],
        'method':'stock_zh_a_hist_tx','provider_version':'1.19.1'}
    monkeypatch.setattr(importer.subprocess,'run',lambda *args,**kwargs:SimpleNamespace(returncode=0,stdout=json.dumps(result)))
    frame=importer._fetch_daily_provider(importer.TENCENT_SOURCE,symbol,'2025-11-03','2025-11-03')
    rows,rejected=importer._normalize(frame,'1d','2025-11-03','2025-11-03')
    assert not rejected and rows[0]['volume']==10000
    assert frame.attrs['volume_correction']['sdk_volume_multiplier']==multiplier


def test_explicit_full_repair_retains_request_window():
    from app.services.cn_market_import import validate_request
    request={'symbols':['600000.SH'],'start_date':'2015-01-01','end_date':'2026-11-13','mode':'repair','incremental':False}
    assert validate_request(request)['incremental'] is False
    assert validate_request({key:value for key,value in request.items() if key!='incremental'})['incremental'] is True


def test_tencent_normalization_rejects_gross_unit_mismatch_across_sdk_versions():
    from app.services import cn_market_import as importer
    frame=pd.DataFrame([{'日期':'2025-11-03','开盘':10,'最高':11,'最低':9,'收盘':10,
        '成交量':1000000,'成交额':100000,'前收盘':10}])
    frame.attrs['source']=importer.TENCENT_SOURCE
    rows,rejected=importer._normalize(frame,'1d','2025-11-03','2025-11-03')
    assert rows==[] and rejected[0]['reason']=='Tencent volume/amount units cannot be reconciled'


def test_daily_sina_price_payload_fallback_uses_shares_and_keeps_sdk_dependency_separate(tmp_path,monkeypatch):
    import json
    from types import SimpleNamespace
    from app.services import cn_market_import as importer
    calls=[]
    def run(args,**kwargs):
        calls.append((args[3],kwargs['timeout']))
        if args[3]==importer.TENCENT_SOURCE:
            return SimpleNamespace(returncode=2,stdout=json.dumps({'error_type':'IndexError'}))
        result={'rows':[{'日期':'2015-01-05','开盘':10,'最高':11,'最低':9,'收盘':10,
            '成交量':10000,'成交额':100000,'前收盘':10}],
            'method':'stock_zh_a_daily:price_payload','provider_version':'1.19.1',
            'provider_available_start':'2012-01-16','provider_available_end':'2018-02-14'}
        return SimpleNamespace(returncode=0,stdout=json.dumps(result))
    monkeypatch.setattr(importer.subprocess,'run',run)
    store=LocalCNStockStore(tmp_path/'sina-daily.db')
    report=importer.import_symbol(store,symbol='601313.SH',timeframe='1d',start_date='2015-01-05',end_date='2015-01-05',batch_key='sina-daily',attempts=1)
    assert report['status']=='complete' and report['source']==importer.SINA_SOURCE
    assert calls==[(importer.TENCENT_SOURCE,40),(importer.SINA_SOURCE,20)]
    row=store.get_kline('601313.SH',adjust='')[0]
    assert row['volume']==10000 and row['amount']==100000
    assert row['previous_close_basis']=='provider_reference_or_previous_observed_raw_close'
