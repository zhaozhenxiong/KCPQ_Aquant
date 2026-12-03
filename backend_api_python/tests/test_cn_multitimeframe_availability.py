"""Local bar availability survives normal loading, snapshots and strategy reads."""

from datetime import datetime, timezone
import gzip
import hashlib

import pandas as pd
import pytest

from app.data_sources.local_cn_stock import LocalCNStockStore
from app.services.strategy_v2 import market_data
from app.services.strategy_v2.data import MultiAssetDataPortal
from app.services.strategy_v2.runtime import StrategyV2BacktestRunner, StrategyV2LiveSession
from app.services.strategy_v2.snapshot import MarketDataSnapshotStore, canonical_frame_bytes


SYMBOL = "CNStock:600002.SH"


def as_frame(rows):
    frame = pd.DataFrame(rows)
    frame.index = pd.to_datetime(frame.pop("time"), unit="s", utc=True).dt.tz_convert(None)
    return frame


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("KCPQ_CN_DATA_MODE", "local")
    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(tmp_path / "market.db"))
    local = LocalCNStockStore()
    rows = []
    for index, day in enumerate(pd.date_range("2026-11-02", "2026-11-13", freq="B")):
        price = 10 + index
        rows.append({
            "day": day.date().isoformat(), "open": price, "high": price + 0.2,
            "low": price - 0.2, "close": price, "volume": 1000, "amount": price * 1000,
            "previous_close": max(10, price - 1),
        })
    local.write_bars(rows, symbol="600002.SH", source="synthetic-availability-test")
    return local


def daily_weekly(store):
    return {
        "1d": {SYMBOL: as_frame(store.get_kline("600002.SH", "1d", adjust=""))},
        "1w": {SYMBOL: as_frame(store.get_kline("600002.SH", "1w", adjust=""))},
    }


def test_weekly_bar_is_hidden_before_friday_close_and_visible_at_close(store):
    bundles = daily_weekly(store)
    portal = MultiAssetDataPortal(bundles["1d"], frequency_frames=bundles, driving_frequency="1d")
    portal.set_clock(pd.Timestamp("2026-11-09T01:30:00"), include_current=True)
    assert portal.history(SYMBOL, count=10, fields="close", frequency="1w")["close"].tolist() == [14]
    portal.set_clock(pd.Timestamp("2026-11-13T01:30:00"), include_current=False)
    assert portal.visible_frame(SYMBOL, frequency="1w")["close"].tolist() == [14]
    portal.set_clock(pd.Timestamp("2026-11-13T01:30:00"), include_current=True)
    assert portal.visible_frame(SYMBOL, frequency="1w")["close"].tolist() == [14, 19]
    assert portal.current(SYMBOL, frequency="1w") == 19


def test_normal_loader_and_backtest_use_weekly_availability(store, monkeypatch):
    class NoCache:
        def get(self, *_args):
            return None

        def put(self, *_args):
            pass

    monkeypatch.setattr(market_data, "_cache", NoCache())
    bundles = {}
    for frequency in ("1d", "1w"):
        frame = market_data._load_strategy_frame_uncached(
            "CNStock", "600002.SH", frequency,
            datetime(2026, 11, 1, tzinfo=timezone.utc),
            datetime(2026, 11, 13, 23, 59, tzinfo=timezone.utc),
        )
        assert {"closed_at", "available_at"}.issubset(frame.columns)
        bundles[frequency] = {SYMBOL: frame}
    code = '''
def initialize(context):
    context.set_universe(["CNStock:600002.SH"])
    context.subscribe(frequency="1d")
    context.subscribe(frequency="1w")
def handle_data(context, data):
    weekly = get_history(10, "1w", "close", "CNStock:600002.SH")
    latest = float(weekly.close.iloc[-1]) if len(weekly) else 0.0
    log.info(f"weekly={context.current_dt.date()}:{latest}")
'''
    result = StrategyV2BacktestRunner(code=code, frames=bundles["1d"], frequency_frames=bundles, initial_capital=10000).run()
    assert "[info] weekly=2026-11-06:14.0" in result["logs"]
    assert "[info] weekly=2026-11-09:14.0" in result["logs"]
    assert "[info] weekly=2026-11-12:14.0" in result["logs"]
    assert "[info] weekly=2026-11-13:19.0" in result["logs"]


def minute_bundles(store):
    rows = []
    for start in ("2026-11-13T11:25:00+08:00", "2026-11-13T13:00:00+08:00"):
        for offset in range(5):
            price = 100 + len(rows)
            rows.append({
                "time": int(pd.Timestamp(start).timestamp()) + offset * 60,
                "open": price, "high": price, "low": price, "close": price,
                "volume": 10, "amount": price * 10,
            })
    store.write_minute_bars(rows, symbol="600002.SH", timeframe="1m", source="synthetic-availability-test")
    return {frequency: {SYMBOL: as_frame(store.get_kline("600002.SH", frequency, adjust=""))} for frequency in ("1m", "5m")}


@pytest.mark.parametrize("clock,include_current,closes", [
    ("2026-11-13T03:28:00", True, []),
    ("2026-11-13T03:29:00", True, [104]),
    ("2026-11-13T04:30:00", False, [104]),
    ("2026-11-13T05:03:00", True, [104]),
    ("2026-11-13T05:04:00", True, [104, 109]),
])
def test_minute_aggregates_keep_lunch_and_session_boundaries(store, clock, include_current, closes):
    bundles = minute_bundles(store)
    portal = MultiAssetDataPortal(bundles["1m"], frequency_frames=bundles, driving_frequency="1m")
    portal.set_clock(pd.Timestamp(clock), include_current=include_current)
    assert portal.history(SYMBOL, count=10, fields="close", frequency="5m")["close"].tolist() == closes


def test_delayed_nonmonotonic_availability_filters_rows_without_exposing_holes(store):
    bundles = minute_bundles(store)
    bundles["5m"][SYMBOL].iloc[0, bundles["5m"][SYMBOL].columns.get_loc("available_at")] = "2026-11-13T05:06:00Z"
    portal = MultiAssetDataPortal(bundles["1m"], frequency_frames=bundles, driving_frequency="1m")
    portal.set_clock(pd.Timestamp("2026-11-13T05:04:00"), include_current=True)
    assert portal.history(SYMBOL, count=10, fields="close", frequency="5m")["close"].tolist() == [109]
    assert portal.visible_frame(SYMBOL, frequency="5m")["close"].tolist() == [109]
    assert portal.current(SYMBOL, frequency="5m") == 109
    portal.set_clock(pd.Timestamp("2026-11-13T05:06:00"), include_current=False)
    assert portal.history(SYMBOL, count=1, fields="close", frequency="5m")["close"].tolist() == [109]


def test_snapshots_retain_availability_and_restored_weekly_visibility(store, tmp_path):
    bundles = daily_weekly(store)
    snapshots = MarketDataSnapshotStore(tmp_path / "snapshots")
    restored = {}
    for frequency, frames in bundles.items():
        original = frames[SYMBOL]
        saved = snapshots.save(original)
        loaded = snapshots.load(saved["snapshotId"])
        assert {"closed_at", "available_at"}.issubset(loaded.columns)
        assert canonical_frame_bytes(loaded) == canonical_frame_bytes(original)
        restored[frequency] = {SYMBOL: loaded}
    portal = MultiAssetDataPortal(restored["1d"], frequency_frames=restored, driving_frequency="1d")
    portal.set_clock(pd.Timestamp("2026-11-13T01:30:00"), include_current=True)
    assert portal.current(SYMBOL, frequency="1w") == 19


def test_missing_optional_availability_uses_explicit_close(store):
    bundles = daily_weekly(store)
    bundles["1w"][SYMBOL]["available_at"] = None
    portal = MultiAssetDataPortal(bundles["1d"], frequency_frames=bundles, driving_frequency="1d")
    portal.set_clock(pd.Timestamp("2026-11-13T01:30:00"), include_current=True)
    assert portal.current(SYMBOL, frequency="1w") == 19


def test_legacy_cn_snapshot_keeps_exact_bytes_and_identity(tmp_path):
    payload = b'{"columns":["open","high","low","close","volume","board","source"],"rows":[[1794533400000000000,10,11,9,10,100,"MAIN","synthetic-legacy"]]}'
    snapshot_id = hashlib.sha256(payload).hexdigest()
    with gzip.open(tmp_path / f"{snapshot_id}.json.gz", "wb") as handle:
        handle.write(payload)
    snapshots = MarketDataSnapshotStore(tmp_path)
    restored = snapshots.load(snapshot_id)
    assert canonical_frame_bytes(restored) == payload
    assert snapshots.save(restored) == {"snapshotId": snapshot_id, "snapshotFormat": "strategy-v2-cn-market-json-gzip-v2"}


def test_timestamp_typed_availability_keeps_snapshot_identity(store, tmp_path):
    original = daily_weekly(store)["1w"][SYMBOL]
    original["available_at"] = pd.to_datetime(original["available_at"], utc=True)
    original["closed_at"] = pd.to_datetime(original["closed_at"], unit="s", utc=True)
    snapshots = MarketDataSnapshotStore(tmp_path)
    saved = snapshots.save(original)
    restored = snapshots.load(saved["snapshotId"])
    assert canonical_frame_bytes(restored) == canonical_frame_bytes(original)
    bundles = daily_weekly(store)
    bundles["1w"][SYMBOL] = restored
    portal = MultiAssetDataPortal(bundles["1d"], frequency_frames=bundles, driving_frequency="1d")
    portal.set_clock(pd.Timestamp("2026-11-13T01:30:00"), include_current=True)
    assert portal.current(SYMBOL, frequency="1w") == 19


def test_wall_clock_schedule_retains_last_closed_multi_frequency_view(store):
    bundles = daily_weekly(store)
    code = '''
def initialize(context):
    context.set_universe(["CNStock:600002.SH"])
    context.subscribe(frequency="1d")
    context.subscribe(frequency="1w")
    run_daily(check_weekly, time="09:40")
def check_weekly(context, data):
    g.last_weekly = data.current("CNStock:600002.SH", "close", frequency="1w")
'''
    active = StrategyV2LiveSession(code=code, frames=bundles["1d"], frequency_frames=bundles, initial_capital=10000, schedule_timezone="Asia/Shanghai")
    active.process(bundles["1d"], frequency_frames=bundles, schedule_time="2026-11-13T15:01:00+08:00")
    active.process_schedules(schedule_time="2026-11-16T09:40:01+08:00")
    assert active.program.state.last_weekly == 19
