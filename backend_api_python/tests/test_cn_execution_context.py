"""A-share virtual execution observations, dated states and freshness rules."""

from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.data_sources.cn_stock import CNStockDataSource
from app.data_sources.tencent import normalize_cn_code, parse_quote_to_ticker
from app.services.cn_execution_context import CNMarketObservationStore, resolve_cn_execution_context
from app.services.cn_virtual import calculate_cn_virtual_fill

NOW = datetime(2026, 11, 13, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))


def observation(**overrides):
    row = {
        "symbol": "600519.SH", "price": 10, "observed_at": NOW.isoformat(),
        "available_at": NOW.isoformat(), "source": "synthetic-controlled", "data_kind": "synthetic",
        "status": {"trade_date": "2026-11-13", "suspended": False, "is_st": False,
                   "previous_close": 10, "limit_up_price": 11, "limit_down_price": 9},
    }
    row.update(overrides)
    return row


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(tmp_path / "market.db"))
    monkeypatch.setenv("KCPQ_CN_DATA_MODE", "local")
    return CNMarketObservationStore()


def test_market_input_round_trip_and_replay_conflict(store):
    row = observation()
    first = store.put_observation(row)
    assert store.put_observation(row) == first
    assert store.coverage() == {"observation_count": 1, "status_count": 1}
    with pytest.raises(ValueError, match="observation_revision_conflict"):
        store.put_observation(observation(price=10.1))
    state = dict(first["status"], suspended=True)
    with pytest.raises(ValueError, match="status_revision_conflict"):
        store.put_status(state)
    assert store.latest_observation("CNStock:600519.SH")["price"] == 10


def test_import_reports_bad_rows_and_preserves_valid_inputs(store):
    report = store.import_rows([observation(), observation(symbol="bad"), observation(price=float("nan")), "bad"])
    assert report["rows_written"] == 1
    assert report["rows_rejected"] == 3
    assert [error["row"] for error in report["errors"]] == [2, 3, 4]


def test_concurrent_changed_replay_is_rejected(store):
    def submit(price):
        try:
            store.put_observation(observation(price=price))
            return "written"
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(submit, [10, 10.1]))
    assert sorted(outcomes) == ["observation_revision_conflict", "written"]
    assert store.coverage()["observation_count"] == 1


def test_sources_with_same_timestamp_and_conflicting_price_defer(store):
    store.put_observation(observation())
    alternate = observation(price=10.2, source="synthetic-alternate")
    with pytest.raises(ValueError, match="observation_source_conflict"):
        store.put_observation(alternate)
    result = resolve_cn_execution_context("600519.SH", "mark", {"cn_market_observation": alternate}, now=NOW, store=store)
    assert result.status == "deferred"
    assert result.reason == "cn_market_observation_source_conflict"


def test_freshness_boundary_and_no_daily_close_fallback(store, monkeypatch):
    monkeypatch.setenv("KCPQ_CN_MAX_PRICE_AGE_SECONDS", "120")
    assert resolve_cn_execution_context("600519.SH", "open_long", now=NOW, store=store).reason == "cn_market_observation_required"
    store.put_observation(observation())
    assert resolve_cn_execution_context("600519.SH", "open_long", now=NOW + timedelta(seconds=120), store=store).status == "ready"
    assert resolve_cn_execution_context("600519.SH", "open_long", now=NOW + timedelta(seconds=121), store=store).reason == "cn_market_observation_stale"


def test_future_quote_and_wrong_session_defer_without_fabrication(store):
    future = observation(observed_at=(NOW + timedelta(seconds=1)).isoformat(), available_at=(NOW + timedelta(seconds=1)).isoformat())
    result = resolve_cn_execution_context("600519.SH", "open_long", {"cn_market_observation": future}, now=NOW, store=store)
    assert result.status == "deferred"
    assert result.reason == "cn_market_observation_future"
    store.put_observation(observation())
    result = resolve_cn_execution_context("600519.SH", "open_long", now=NOW + timedelta(days=1), store=store)
    assert result.reason == "cn_market_observation_wrong_session"


def test_new_persisted_observation_replaces_pending_payload(store):
    old = observation(observed_at=(NOW - timedelta(minutes=3)).isoformat(), available_at=(NOW - timedelta(minutes=3)).isoformat())
    store.put_observation(observation(price=10.2))
    result = resolve_cn_execution_context("600519.SH", "open_long", {"cn_market_observation": old}, now=NOW, store=store)
    assert result.status == "ready"
    assert result.price == 10.2
    assert result.as_payload()["status"]["trade_date"] == "2026-11-13"


def test_future_persisted_observation_preserves_current_price(store):
    store.put_observation(observation())
    future = (NOW + timedelta(hours=1)).isoformat()
    store.put_observation(observation(price=10.3, observed_at=future, available_at=future))
    result = resolve_cn_execution_context("600519.SH", "open_long", now=NOW, store=store)
    assert result.status == "ready"
    assert result.price == 10


@pytest.mark.parametrize("action,price,reason", [
    ("open_long", 11, "limit_up"), ("close_long", 9, "limit_down"),
    ("close_long", 11, ""), ("open_long", 9, ""),
])
def test_limit_policy_is_directional(store, action, price, reason):
    store.put_observation(observation(price=price))
    result = resolve_cn_execution_context("600519.SH", action, now=NOW, store=store)
    assert result.reason == reason
    assert result.status == ("rejected" if reason else "ready")
    assert result.check_fill_price(11.01) == "outside_daily_price_limits"
    assert result.check_fill_price(8.99) == "outside_daily_price_limits"


@pytest.mark.parametrize("action", ["open_long", "close_long"])
def test_suspension_blocks_both_directions(store, action):
    row = observation()
    row["status"]["suspended"] = True
    store.put_observation(row)
    result = resolve_cn_execution_context("600519.SH", action, now=NOW, store=store)
    assert result.status == "rejected"
    assert result.reason == "suspended"


def test_missing_state_and_cross_kind_state_are_explicit(store):
    row = observation()
    row.pop("status")
    store.put_observation(row)
    assert resolve_cn_execution_context("600519.SH", "open_long", now=NOW, store=store).reason == "cn_market_status_required"
    status = dict(observation()["status"], symbol="600519.SH", source="verified-market-state", data_kind="market_observation",
                  observed_at=NOW.isoformat(), available_at=NOW.isoformat())
    store.put_status(status)
    assert resolve_cn_execution_context("600519.SH", "open_long", now=NOW, store=store).reason == "cn_market_status_provenance_conflict"


def test_state_history_is_filtered_by_available_time(store):
    stored = store.put_observation(observation())
    future = dict(stored["status"], observed_at=(NOW + timedelta(minutes=1)).isoformat(),
                  available_at=(NOW + timedelta(minutes=1)).isoformat(), suspended=True)
    store.put_status(future)
    assert resolve_cn_execution_context("600519.SH", "open_long", now=NOW, store=store).status == "ready"
    later = resolve_cn_execution_context("600519.SH", "open_long", now=NOW + timedelta(minutes=1), store=store)
    assert later.reason == "suspended"


def test_local_quote_source_never_goes_online(store, monkeypatch):
    store.put_observation(observation())
    monkeypatch.setattr("app.data_sources.cn_stock.fetch_quote", lambda *args: pytest.fail("online request in local mode"))
    ticker = CNStockDataSource().get_ticker("600519.SH")
    assert ticker["data_kind"] == "synthetic"
    assert ticker["observed_at"] == NOW.astimezone(ZoneInfo("UTC")).isoformat()
    result = resolve_cn_execution_context("600519.SH", "open_long", now=NOW, store=store)
    assert result.status == "ready"


def test_tencent_quote_time_keeps_provider_observation_in_shanghai():
    parts = [""] * 35
    parts[1:6] = ["Sample", "600519", "10.5", "10", "10.1"]
    parts[30] = "20261113161455"
    ticker = parse_quote_to_ticker(parts)
    assert ticker["observed_at"] == "2026-11-13T16:14:55+08:00"
    assert ticker["source"] == "tencent_quote"
    assert ticker["data_kind"] == "market_observation"
    assert ticker["delayed"] is True
    parts[30] = "bad"
    assert parse_quote_to_ticker(parts)["observed_at"] is None
    assert normalize_cn_code("CNStock:830799.BJ") == "BJ830799"
    assert normalize_cn_code("830799") == "BJ830799"


def test_blocked_fill_preserves_account_state():
    result = calculate_cn_virtual_fill(
        action="open_long", symbol="600519.SH", requested_quantity=100, fill_price=10,
        trade_date="2026-11-13", available_cash=20000, current_size=100,
        current_entry_price=9, sellable_size=100, block_reason="suspended",
    )
    assert result.status == "rejected"
    assert result.reason == "suspended"
    assert result.next_cash_balance == 20000
    assert result.next_size == result.next_sellable_size == 100
    assert result.total_fees == 0


def test_completed_local_bar_state_is_available_only_after_close(store):
    from app.data_sources.local_cn_stock import LocalCNStockStore

    LocalCNStockStore(store.db_path).write_bars([
        {"day": "2026-11-13", "open": 10, "high": 10.1, "low": 9.9, "close": 10,
         "previous_close": 10, "volume": 100, "amount": 1000},
    ], symbol="600519.SH", source="synthetic-controlled")
    row = observation()
    row.pop("status")
    before_close = resolve_cn_execution_context("600519.SH", "mark", {"cn_market_observation": row}, now=NOW, store=store)
    assert before_close.reason == "cn_market_status_required"
    after_close = NOW.replace(hour=15, minute=1)
    row.update(observed_at=after_close.isoformat(), available_at=after_close.isoformat())
    result = resolve_cn_execution_context("600519.SH", "mark", {"cn_market_observation": row}, now=after_close, store=store)
    assert result.status == "ready"
    assert result.limit_up_price == 11


@pytest.mark.parametrize("state", ["stale", "suspended", "missing"])
def test_cn_position_marks_preserve_last_mark_when_input_unusable(store, monkeypatch, state):
    from app.services import virtual_trading

    row = observation()
    row["status"]["suspended"] = state == "suspended"
    if state != "missing":
        store.put_observation(row)
    current = NOW + timedelta(minutes=3) if state == "stale" else NOW
    monkeypatch.setattr(virtual_trading, "resolve_cn_execution_context", lambda *args, **kwargs: resolve_cn_execution_context(*args, **kwargs, now=current, store=store, fetch_online=False))
    monkeypatch.setattr(virtual_trading, "get_db_connection", lambda: pytest.fail("unusable input must preserve mark"))
    assert virtual_trading.mark_virtual_positions(3, {"CNStock:600519.SH": 999}) == 0


def test_cn_position_mark_uses_validated_observation_price(store, monkeypatch):
    from app.services import virtual_trading

    store.put_observation(observation())
    statements = []

    class Cursor:
        rowcount = 1

        def execute(self, query, parameters=()):
            statements.append((query, parameters))

        def fetchall(self):
            return [{"id": 5, "symbol_canonical": "600519.SH", "side": "long", "size": 100, "entry_price": 9}]

        def close(self):
            pass

    class Connection:
        def cursor(self):
            return Cursor()

        def commit(self):
            pass

    @contextmanager
    def connection():
        yield Connection()

    monkeypatch.setattr(virtual_trading, "resolve_cn_execution_context", lambda *args, **kwargs: resolve_cn_execution_context(*args, **kwargs, now=NOW, store=store, fetch_online=False))
    monkeypatch.setattr(virtual_trading, "get_db_connection", connection)
    assert virtual_trading.mark_virtual_positions(3, {"CNStock:600519.SH": 999}) == 1
    parameters = statements[-1][1]
    assert parameters[0] == 10
    assert parameters[4] == 100


def test_runtime_prices_exclude_daily_fallback_and_use_explicit_store(store, monkeypatch):
    from app.services import cn_execution_context
    from app.services.trading_executor import TradingExecutor

    candidates = [{"market": "CNStock", "symbol": "600519.SH", "key": "CNStock:600519.SH"}]
    monkeypatch.setattr("app.services.trading_executor.DataSourceFactory.get_tickers", lambda *args, **kwargs: {"600519.SH": {"last": 999, "price_kind": "daily_close"}})
    monkeypatch.setattr(cn_execution_context, "resolve_cn_execution_context", lambda *args, **kwargs: resolve_cn_execution_context(*args, **kwargs, now=NOW, store=store))
    assert TradingExecutor._live_prices(candidates) == {}
    store.put_observation(observation())
    assert TradingExecutor._live_prices(candidates) == {"CNStock:600519.SH": 10}


def test_price_service_preserves_observation_provenance(monkeypatch):
    from app.services.kline import KlineService

    class Cache:
        def set(self, *args):
            pass

    ticker = dict(observation(), last=10)
    service = KlineService.__new__(KlineService)
    service.cache = Cache()
    monkeypatch.setattr("app.services.kline.DataSourceFactory.get_ticker", lambda *args, **kwargs: ticker)
    result = service.get_realtime_price("CNStock", "600519.SH", force_refresh=True)
    assert result["observed_at"] == NOW.isoformat()
    assert result["available_at"] == NOW.isoformat()
    assert result["source"] == "synthetic-controlled"
    assert result["data_kind"] == "synthetic"
