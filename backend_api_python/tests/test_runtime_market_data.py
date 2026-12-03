"""Runtime market synchronization remains bounded, current and worker-owned."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.services import runtime_market_data as runtime


class Broker:
    def __init__(self):
        self.token = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def set(self, key, value, nx=False, ex=None):
        if nx and self.token is not None:
            return False
        self.token = value.encode()
        return True

    def eval(self, script, count, key, token):
        if self.token != token.encode():
            return 0
        if "del" in script:
            self.token = None
        return 1


class Cache:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, ttl):
        self.values[key] = value


def test_targets_include_only_normalized_cn_and_us_watchlist_rows():
    rows = [
        {"user_id": 1, "asset_id": 1, "market": "CNStock", "symbol": "600519"},
        {"user_id": 1, "asset_id": 2, "market": "USStock", "symbol": "aapl"},
        {"user_id": 1, "asset_id": 3, "market": "Crypto", "symbol": "BTC/USDT"},
        {"user_id": 1, "asset_id": 4, "market": "HKStock", "symbol": "00700"},
    ]
    assert [(row["market"], row["symbol"]) for row in runtime.normalized_targets(rows)] == [
        ("CNStock", "600519.SH"), ("USStock", "AAPL"),
    ]


def test_cn_history_uses_real_users_and_stable_stale_symbol_digest(monkeypatch):
    target = datetime(2026, 12, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(runtime, "latest_completed_session", lambda *args: target)
    monkeypatch.setattr(runtime, "_cn_latest_sessions", lambda symbols: {"600519.SH": "2026-12-01"})
    calls = []
    monkeypatch.setattr(
        "app.services.cn_market_import_jobs.start_job",
        lambda user_id, payload, key: calls.append((user_id, payload, key)) or {"job_id": len(calls)},
    )
    rows = [
        {"user_id": 7, "market": "CNStock", "symbol": "600519.SH"},
        {"user_id": 9, "market": "CNStock", "symbol": "000001.SZ"},
        {"user_id": 9, "market": "USStock", "symbol": "AAPL"},
    ]
    first = runtime.dispatch_cn_history(rows, target)
    second = runtime.dispatch_cn_history(rows, target)
    assert first["jobs"] == [{"job_id": 1}]
    assert len(calls) == 2
    assert calls[0][0] == calls[1][0] == 9
    assert calls[0][2] == calls[1][2]
    assert calls[0][1]["symbols"] == ["000001.SZ"]
    assert calls[0][1]["mode"] == "incremental"


def test_cn_history_requeues_a_completed_job_while_provider_lags(monkeypatch):
    target = datetime(2026, 12, 2, tzinfo=timezone.utc)
    monkeypatch.setattr(runtime, "latest_completed_session", lambda *args: target)
    monkeypatch.setattr(runtime, "_cn_latest_sessions", lambda symbols: {"000001.SZ": "2026-12-01"})
    monkeypatch.setattr(
        "app.services.cn_market_import_jobs.start_job",
        lambda *args: {"job_id": 41, "status": "complete"},
    )
    retries = []
    monkeypatch.setattr(
        "app.services.cn_market_import_jobs.retry_stale",
        lambda user_id, job_id, target: retries.append((user_id, job_id, target)) or 1,
    )
    rows = [{"user_id": 9, "market": "CNStock", "symbol": "000001.SZ"}]
    result = runtime.dispatch_cn_history(rows, target)
    assert retries == [(9, 41, "2026-12-02")]
    assert result["jobs"] == [{"job_id": 41, "status": "queued", "stale_requeued": 1}]


def test_us_history_includes_indices_deduplicates_and_throttles(monkeypatch):
    target = datetime(2026, 12, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(runtime, "latest_completed_session", lambda *args: target)
    latest = {"AAPL": "2026-12-01", **{item[0]: "2026-12-01" for item in runtime.US_INDICES}}
    monkeypatch.setattr(runtime, "latest_daily_dates", lambda symbols: latest)
    cache = Cache()
    monkeypatch.setattr(runtime, "_cache", cache)
    from app.tasks.runtime_market_data import sync_us_market_daily

    calls = []
    monkeypatch.setattr(sync_us_market_daily, "apply_async", lambda **kwargs: calls.append(kwargs))
    rows = [{"user_id": 7, "market": "USStock", "symbol": symbol} for symbol in ("AAPL", "NVDA")]
    assert runtime.dispatch_us_history(rows, target)["queued"] == ["NVDA"]
    assert runtime.dispatch_us_history(rows, target)["queued"] == []
    assert len(calls) == 1
    assert calls[0]["args"] == ["NVDA"]
    assert runtime.dispatch_us_history(rows, target, force=True)["queued"] == ["NVDA"]


def test_duplicate_startup_pass_does_not_read_or_dispatch(monkeypatch):
    broker = Broker()
    broker.token = b"existing-owner"
    monkeypatch.setattr(runtime, "_broker", lambda: broker)
    monkeypatch.setattr(runtime, "watchlist_rows", lambda: pytest.fail("Duplicate pass read watchlist"))
    assert runtime.run_sync(force_history=True) == {"status": "already_running"}


def test_closed_markets_dispatch_history_without_realtime_requests(monkeypatch):
    monkeypatch.setattr(runtime, "_broker", Broker)
    monkeypatch.setattr(runtime, "watchlist_rows", lambda: [])
    monkeypatch.setattr(runtime, "is_equity_market_open", lambda market, now=None: False)
    monkeypatch.setattr(runtime, "dispatch_cn_history", lambda *args, **kwargs: {"jobs": []})
    monkeypatch.setattr(runtime, "dispatch_us_history", lambda *args, **kwargs: {"queued": []})
    monkeypatch.setattr(runtime, "_cn_index_history_due", lambda *args: False)
    monkeypatch.setattr(runtime, "sync_cn_quotes", lambda rows: pytest.fail("Closed CNStock fetched quotes"))
    monkeypatch.setattr(runtime, "sync_us_quotes", lambda rows, now: pytest.fail("Closed USStock fetched quotes"))
    result = runtime.run_sync()
    assert result["CNStock"]["open"] is False
    assert result["USStock"]["open"] is False
    assert "quotes" not in result["CNStock"]
    assert "quotes" not in result["USStock"]


def test_open_markets_queue_indices_and_watchlist_quotes(monkeypatch):
    monkeypatch.setattr(runtime, "_broker", Broker)
    monkeypatch.setattr(runtime, "watchlist_rows", lambda: [])
    monkeypatch.setattr(runtime, "is_equity_market_open", lambda market, now=None: True)
    monkeypatch.setattr(runtime, "dispatch_cn_history", lambda *args, **kwargs: {"jobs": []})
    monkeypatch.setattr(runtime, "dispatch_us_history", lambda *args, **kwargs: {"queued": []})
    monkeypatch.setattr(runtime, "sync_cn_quotes", lambda rows: {"requested": 0})
    monkeypatch.setattr(runtime, "sync_us_quotes", lambda rows, now: {"requested": 3})
    monkeypatch.setattr("app.services.cn_market_overview._enqueue_refresh", lambda: True)
    result = runtime.run_sync()
    assert result["CNStock"]["index_refresh"] == "queued"
    assert result["USStock"]["quotes"]["requested"] == 3


def test_cn_observations_require_verified_registry_membership(monkeypatch, tmp_path):
    path = tmp_path / "cn.db"
    monkeypatch.setenv("KCPQ_CN_DATA_PROFILE", "production")
    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(path))
    store = runtime._cn_store()
    with store._connect() as connection:
        connection.execute("CREATE TABLE cn_security_registry (symbol TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO cn_security_registry VALUES ('600519.SH')")
    quote = {
        "last": 100, "previousClose": 99, "open": 100, "high": 101, "low": 98,
        "observed_at": "2026-12-02T10:00:00+08:00", "available_at": "2026-12-02T02:00:01+00:00",
        "source": "tencent_quote", "data_kind": "market_observation", "delayed": True,
    }
    monkeypatch.setattr(runtime, "fetch_cn_watchlist_quotes", lambda symbols: {symbol: dict(quote) for symbol in symbols})
    monkeypatch.setattr("app.services.market.quotes.get_price_map", lambda rows, timeout_sec: [{"price": 100} for row in rows])
    rows = [
        {"market": "CNStock", "symbol": "600519.SH", "asset_id": 1},
        {"market": "CNStock", "symbol": "000001.SZ", "asset_id": 2},
    ]
    result = runtime.sync_cn_quotes(rows)
    assert result == {"requested": 2, "observations": 1, "prices": 1}
    from app.services.cn_execution_context import CNMarketObservationStore

    stored = CNMarketObservationStore(path).latest_observation("600519.SH")
    assert stored["price"] == 100
    assert stored["previous_close"] == 99
    from app.data_sources.cn_stock import CNStockDataSource

    ticker = CNStockDataSource().get_ticker("600519.SH")
    assert ticker["previousClose"] == 99
    assert ticker["changePercent"] == pytest.approx(100 / 99 * 100 - 100)
    assert CNMarketObservationStore(path).latest_observation("000001.SZ") is None


def test_cn_quote_batch_rejects_symbol_mismatch(monkeypatch):
    def record(code, symbol, stamp="20261202100000"):
        parts = [""] * 35
        for index, item in {1: "Stock", 2: symbol, 3: "100", 4: "99", 5: "100", 30: stamp, 33: "101", 34: "98"}.items():
            parts[index] = item
        return f'v_{code}="{"~".join(parts)}";'

    body = record("sh600519", "600519") + record("sz000001", "600519")
    monkeypatch.setattr(runtime.requests, "get", lambda *args, **kwargs: SimpleNamespace(content=body.encode("gbk"), raise_for_status=lambda: None))
    assert set(runtime.fetch_cn_watchlist_quotes(["600519.SH", "000001.SZ"])) == {"600519.SH"}


def test_us_daily_empty_provider_response_raises_for_celery_retry(monkeypatch):
    monkeypatch.setattr(runtime, "latest_completed_session", lambda market: datetime(2026, 12, 1, tzinfo=timezone.utc))
    monkeypatch.setattr("app.services.us_market_store.latest_daily_date", lambda symbol: None)
    monkeypatch.setattr("app.data_sources.us_stock.USStockDataSource.get_kline", lambda self, *args: [])
    with pytest.raises(RuntimeError, match="No completed USStock daily bars"):
        runtime.sync_us_daily("NVDA")


def test_us_daily_reads_current_local_bars_without_provider(monkeypatch):
    from app.data_sources.us_stock import USStockDataSource

    row = {"time": 1796106600, "open": 100, "high": 102, "low": 99, "close": 101, "volume": 1000}
    monkeypatch.setattr("app.services.us_market_store.load_daily_bars", lambda *args, **kwargs: [row])
    monkeypatch.setattr("app.services.us_market_store.latest_daily_date", lambda symbol: "2026-12-01")
    monkeypatch.setattr("app.services.market_schedule.latest_completed_session", lambda market: datetime(2026, 12, 1, tzinfo=timezone.utc))
    source = USStockDataSource.__new__(USStockDataSource)
    monkeypatch.setattr(source, "_fetch_yahoo_chart", lambda *args: pytest.fail("Current local bars called provider"))
    assert source.get_kline("AAPL", "1D", 20) == [row]


def test_us_daily_local_failure_falls_back_to_provider(monkeypatch):
    from app.data_sources.us_stock import USStockDataSource

    row = {"time": 1796106600, "open": 100, "high": 102, "low": 99, "close": 101, "volume": 1000}
    monkeypatch.setattr("app.services.us_market_store.load_daily_bars", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("database unavailable")))
    source = USStockDataSource.__new__(USStockDataSource)
    monkeypatch.setattr(source, "_fetch_yahoo_chart", lambda *args: [row])
    assert source.get_kline("AAPL", "1D", 20) == [row]


def test_runtime_beat_and_task_routes_are_registered():
    from app.celery_app import celery_app

    assert celery_app.conf.beat_schedule["runtime-market-data"]["schedule"] == 60.0
    assert celery_app.conf.task_routes["quantdinger.tasks.runtime_market_sync"]["queue"] == "maintenance"
    assert celery_app.conf.task_routes["quantdinger.tasks.us_market_daily_sync"]["queue"] == "maintenance"
