"""Expected closed A-share sessions remain healthy while awaiting prices."""

import pytest

from app.services import trading_executor
from app.services.strategy_runtime import health


CN_CANDIDATES = [{"market": "CNStock", "symbol": "600001.SH", "key": "CNStock:600001.SH"}]


def test_closed_cn_session_waits_without_price_or_stale_error(monkeypatch):
    monkeypatch.setattr(trading_executor, "is_equity_market_open", lambda market: False)
    prices = {}
    report = trading_executor._runtime_price_health(prices, CN_CANDIDATES)
    assert report == {
        "price_state": "waiting", "status": "healthy", "last_error": "",
        "price_source": "cn_market_observation",
    }
    assert prices == {}
    snapshot = {**health._empty_snapshot(), "run_id": 3, "last_heartbeat_at": 1000,
                "last_price": 0, "last_error": report["last_error"]}
    assert health._health_state(snapshot, strategy_status="running", now=1010) == "healthy"


def test_open_cn_session_stale_input_remains_degraded(monkeypatch):
    monkeypatch.setattr(trading_executor, "is_equity_market_open", lambda market: True)
    report = trading_executor._runtime_price_health({}, CN_CANDIDATES)
    assert report["price_state"] == "stale"
    assert report["status"] == "degraded"
    assert report["last_error"] == "live_price_stale"
    assert report["price_source"] == "cn_market_observation"


def test_open_session_transition_rearms_missing_price_warning(monkeypatch):
    clock = {"open": False}
    monkeypatch.setattr(trading_executor, "is_equity_market_open", lambda market: clock["open"])
    assert trading_executor._runtime_price_health({}, CN_CANDIDATES)["price_state"] == "waiting"
    clock["open"] = True
    assert trading_executor._runtime_price_health({}, CN_CANDIDATES)["price_state"] == "stale"
    assert trading_executor._runtime_price_health({"CNStock:600001.SH": 10}, CN_CANDIDATES)["price_state"] == "ready"


def test_closed_session_keeps_independent_data_errors_visible(monkeypatch):
    monkeypatch.setattr(trading_executor, "is_equity_market_open", lambda market: False)
    report = trading_executor._runtime_price_health({}, CN_CANDIDATES, signal_data_error="marketData.insufficient_history")
    assert report["price_state"] == "waiting"
    assert report["status"] == "degraded"
    assert report["last_error"] == "marketData.insufficient_history"


@pytest.mark.parametrize("candidates", [[], [{"market": "Crypto"}], [{"market": "USStock"}], CN_CANDIDATES + [{"market": "USStock"}]])
def test_other_market_price_health_semantics_are_preserved(monkeypatch, candidates):
    monkeypatch.setattr(trading_executor, "is_equity_market_open", lambda _: pytest.fail("Only CN-only runtimes use the closed-session exception"))
    report = trading_executor._runtime_price_health({}, candidates)
    assert report["price_state"] == "stale"
    assert report["status"] == "degraded"
    assert report["last_error"] == "live_price_stale"
    assert report["price_source"] == ""
    assert trading_executor._runtime_price_health({"instrument": 10}, candidates)["status"] == "healthy"


def test_virtual_signal_heartbeat_supports_cn_observation_metadata(monkeypatch):
    captured = {}
    monkeypatch.setattr(trading_executor, "record_runtime_heartbeat", lambda **kwargs: captured.update(kwargs))
    executor = trading_executor.TradingExecutor.__new__(trading_executor.TradingExecutor)
    executor._heartbeat(
        2, 3, CN_CANDIDATES[0], {}, 0, status="healthy", last_error="",
        price_source="cn_market_observation", fill_transport="virtual_signal",
    )
    assert captured["price"] == 0
    assert captured["status"] == "healthy"
    assert captured["last_error"] == ""
    assert captured["price_source"] == "cn_market_observation"
    assert captured["fill_transport"] == "virtual_signal"
