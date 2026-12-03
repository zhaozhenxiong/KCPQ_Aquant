"""Public market snapshots remain bounded, observed and worker-owned."""

from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from app.services import cn_market_overview as market


class Broker:
    def __init__(self, token="owner"):
        self.token = token.encode() if token else None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, key):
        return self.token

    def eval(self, script, count, key, token):
        owned = self.token == token.encode()
        if owned and "del" in script:
            self.token = None
        return int(owned)


def test_quotes_validate_symbols_numbers_and_observation_time(monkeypatch):
    def record(code, value="100", stamp="20260105150000"):
        parts = [""] * 35
        for index, item in {1: "Index", 2: code[2:], 3: value, 4: "99", 5: "100", 30: stamp, 33: "101", 34: "98"}.items():
            parts[index] = item
        return f'v_{code}="{"~".join(parts)}";'

    body = record("sh000001") + record("sz399001", "nan") + record("sh000300", stamp="bad") + record("sh600519")
    monkeypatch.setattr(market.requests, "get", lambda *args, **kwargs: SimpleNamespace(content=body.encode("gbk"), raise_for_status=lambda: None))
    quotes = market.fetch_index_quotes()
    assert set(quotes) == {"sh000001"}
    assert quotes["sh000001"]["previousClose"] == 99
    assert quotes["sh000001"]["observed_at"] == "2026-01-05T15:00:00+08:00"
    assert "raw" not in quotes["sh000001"]


def test_features_use_quote_once_and_keep_missing_values():
    history = [{"date": f"2026-01-{day:02d}", "close": day + 99} for day in range(1, 23)]
    quote = {"observed_at": "2026-01-22T15:00:00+08:00", "last": 122, "previousClose": 120, "high": 124, "low": 118, "open": 121}
    features = market.index_features(quote, history)
    assert features["return_5d"] == pytest.approx(122 / 116 - 1)
    assert features["return_20d"] == pytest.approx(122 / 101 - 1)
    assert features["amplitude"] == pytest.approx(0.05)
    assert market.index_features(None, history) == {}
    assert market.index_features(quote, [])["return_20d"] is None


def test_worker_collects_sql_and_retains_observed_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(tmp_path / "overview.db"))
    broker = Broker()
    monkeypatch.setattr(market, "_broker", lambda: broker)
    quote = {"observed_at": "2026-11-13T15:00:00+08:00", "last": 101, "previousClose": 100, "high": 102, "low": 99, "open": 100}
    monkeypatch.setattr(market, "fetch_index_quotes", lambda: {"sh000001": quote})
    monkeypatch.setattr(market, "fetch_index_history", lambda code: [])
    assert market.collect_overview("owner")["quotes"] == 1
    payload, _ = market._cached(market._store())
    assert len(payload["indices"]) == 8
    assert payload["indices"][1]["quote"] is None
    assert payload["indices"][1]["features"] == {}
    broker.token = b"retry"
    monkeypatch.setattr(market, "fetch_index_quotes", lambda: {})
    market.collect_overview("retry")
    updated, _ = market._cached(market._store())
    first = updated["indices"][0]
    assert first["quote"] == quote
    assert first["quote_collected_at"] == payload["indices"][0]["quote_collected_at"]
    assert first["quote_error"] == "quote_unavailable"
    assert broker.token is None


def test_history_only_worker_never_fetches_realtime_quotes(monkeypatch, tmp_path):
    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(tmp_path / "overview.db"))
    monkeypatch.setattr(market, "_broker", lambda: Broker())
    monkeypatch.setattr(market, "fetch_index_quotes", lambda: pytest.fail("History-only collection fetched quotes"))
    monkeypatch.setattr(market, "fetch_index_history", lambda code: [])
    assert market.collect_overview("owner", history_only=True)["quotes"] == 0


def test_superseded_worker_cannot_collect_or_release_new_owner(monkeypatch):
    broker = Broker("new-owner")
    monkeypatch.setattr(market, "_broker", lambda: broker)
    monkeypatch.setattr(market, "_store", lambda: pytest.fail("Superseded job accessed SQL"))
    assert market.collect_overview("old-owner") == {"status": "superseded"}
    assert broker.token == b"new-owner"


def test_worker_that_loses_lease_cannot_publish_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(tmp_path / "overview.db"))
    broker = Broker()
    monkeypatch.setattr(market, "_broker", lambda: broker)

    def replace_owner():
        broker.token = b"new-owner"
        return {}

    monkeypatch.setattr(market, "fetch_index_quotes", replace_owner)
    monkeypatch.setattr(market, "fetch_index_history", lambda code: [])
    assert market.collect_overview("owner") == {"status": "superseded"}
    assert market._cached(market._store()) == ({}, None)
    assert broker.token == b"new-owner"


def test_read_queues_collection_without_fetching_and_marks_stale(monkeypatch, tmp_path):
    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(tmp_path / "overview.db"))
    monkeypatch.setattr(market, "is_equity_market_open", lambda *args, **kwargs: True)
    store = market._store()
    quote = {"observed_at": "2025-01-02T15:00:00+08:00"}
    with store._connect() as connection:
        connection.execute("INSERT INTO cn_index_overview_cache VALUES (1,?,?)", (json.dumps({"indices": [{"quote": quote}]}), "2025-01-02T07:00:00+00:00"))
    monkeypatch.setattr(market, "_enqueue_refresh", lambda: True)
    monkeypatch.setattr(market, "fetch_index_quotes", lambda: pytest.fail("HTTP request collected inline"))
    result = market.overview()
    assert result["indices"][0]["stale"] is True
    assert result["refreshing"] is True
    assert result["served_at"] <= datetime.now(timezone.utc).isoformat()


def test_market_route_requires_authentication_and_allows_readers(client, monkeypatch):
    assert client.get("/api/kcpq/data/market-overview").status_code == 401
    from app.utils import auth

    monkeypatch.setattr(auth, "verify_token", lambda token: {"sub": "reader", "user_id": 1, "_verified_username": "reader", "_verified_user_role": "user"})
    monkeypatch.setattr(market, "overview", lambda: {"indices": [], "refreshing": True})
    response = client.get("/api/kcpq/data/market-overview", headers={"Authorization": "Bearer test"})
    assert response.status_code == 200
    assert response.get_json()["data"]["refreshing"] is True
