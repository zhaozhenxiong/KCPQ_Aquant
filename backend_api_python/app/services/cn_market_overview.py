"""Observed A-share index quotes and research features for the market page."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import math
import re
import logging
from uuid import uuid4

import pandas as pd
import requests

from app.data_sources.local_cn_stock import LocalCNStockStore
from app.data_sources.tencent import parse_quote_to_ticker
from app.services.cn_data_profiles import profile_path
from app.services.cn_reference_data import reference_timeline
from app.services.market_schedule import is_equity_market_open, latest_completed_session

INDICES = (
    ("sh000001", "sse", "上证指数", "SSE Composite"),
    ("sz399001", "szse", "深证成指", "SZSE Component"),
    ("sh000300", "csi300", "沪深300", "CSI 300"),
    ("sh000016", "sse50", "上证50", "SSE 50"),
    ("sh000905", "csi500", "中证500", "CSI 500"),
    ("sh000852", "csi1000", "中证1000", "CSI 1000"),
    ("sz399330", "szse100", "深证100", "SZSE 100"),
    ("sh000922", "csiDividend", "中证红利", "CSI Dividend"),
)
_SCHEMA = """CREATE TABLE IF NOT EXISTS cn_index_overview_cache (
    id INTEGER PRIMARY KEY CHECK(id=1), payload_json TEXT NOT NULL, attempted_at TEXT NOT NULL);
"""
_LOCK_KEY = "kcpq:cn-index-overview:refresh"
_RELEASE_LOCK = "if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) end"
logger = logging.getLogger(__name__)


def _store():
    store = LocalCNStockStore(profile_path("production"))
    with store._connect() as connection:
        connection.executescript(_SCHEMA)
    return store


def _cached(store):
    with store._connect() as connection:
        row = connection.execute("SELECT * FROM cn_index_overview_cache WHERE id=1").fetchone()
    return (json.loads(row["payload_json"]), row["attempted_at"]) if row else ({}, None)


def _broker():
    import redis
    from app.celery_app import celery_app

    return redis.Redis.from_url(celery_app.conf.broker_url, socket_connect_timeout=1, socket_timeout=1)


def _enqueue_refresh(*, history_only=False):
    from app.tasks.cn_market_overview import refresh_cn_market_overview

    token = uuid4().hex
    with _broker() as broker:
        if not broker.set(_LOCK_KEY, token, nx=True, ex=180):
            return True
        try:
            refresh_cn_market_overview.apply_async(args=[token, history_only], expires=120, priority=0)
        except Exception:
            broker.eval(_RELEASE_LOCK, 1, _LOCK_KEY, token)
            raise
    return True


def overview():
    """Serve the shared SQL snapshot and enqueue finite collection when due."""
    store = _store()
    payload, attempted = _cached(store)
    now = datetime.now(timezone.utc)
    market_open = is_equity_market_open("CNStock", now=now)
    latest_session = latest_completed_session("CNStock", now).date().isoformat()
    for item in payload.get("indices", []):
        quote = item.get("quote")
        observed = datetime.fromisoformat(quote["observed_at"]) if quote else None
        item["stale"] = observed is None or (
            (now - observed).total_seconds() > 180 if market_open
            else observed.date().isoformat() < latest_session
        )
    due = attempted is None or (now - datetime.fromisoformat(attempted)).total_seconds() >= 30
    refreshing, refresh_error = False, None
    if due and market_open:
        try:
            refreshing = _enqueue_refresh()
        except Exception:
            refresh_error = "refresh_queue_unavailable"
    from app.services.runtime_market_data import us_index_snapshot

    us_snapshot = us_index_snapshot()
    return {
        **payload,
        "indices": payload.get("indices", []),
        "us_indices": us_snapshot["indices"],
        "us_market_state": us_snapshot["market_state"],
        "references": reference_timeline(store, known_at=now, latest_only=True),
        "market_state": "open" if market_open else "closed",
        "latest_session": latest_session,
        "refreshing": refreshing,
        "refresh_error": refresh_error,
        "refresh_interval_seconds": 30,
        "served_at": now.isoformat(),
    }


def fetch_index_quotes():
    codes = ",".join(item[0] for item in INDICES)
    response = requests.get(
        "https://qt.gtimg.cn/q=" + codes,
        headers={"Referer": "https://qt.gtimg.cn/", "User-Agent": "Mozilla/5.0"},
        timeout=(3, 8),
    )
    response.raise_for_status()
    if len(response.content) > 256_000:
        raise ValueError("Index quote response exceeds size limit")
    found = {}
    for code, raw in re.findall(r'v_([a-z]{2}\d{6})="([^"]*)"', response.content.decode("gbk")):
        if code not in {item[0] for item in INDICES}:
            continue
        parts = raw.split("~")
        quote = parse_quote_to_ticker(parts)
        try:
            values = [float(parts[index]) for index in (3, 4, 5, 33, 34)]
        except (IndexError, TypeError, ValueError):
            continue
        if (quote["symbol"] != code[2:] or not quote["observed_at"]
                or not all(math.isfinite(value) and value > 0 for value in values)
                or quote["high"] < max(quote["last"], quote["open"], quote["low"])
                or quote["low"] > min(quote["last"], quote["open"])
                or quote["timestamp"] > datetime.now(timezone.utc).timestamp() + 60):
            continue
        found[code] = {key: value for key, value in quote.items() if key != "raw"}
    return found


def fetch_index_history(code):
    if code not in {item[0] for item in INDICES}:
        raise ValueError("Unsupported index")
    response = requests.get(
        "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get",
        params={"param": f"{code},day,,,260,"},
        timeout=(3, 8),
    )
    response.raise_for_status()
    if len(response.content) > 1_000_000:
        raise ValueError("Index history response exceeds size limit")
    payload = response.json()
    records = (payload.get("data", {}).get(code) or {}).get("day", [])
    rows = []
    for raw in records:
        if len(raw) < 5:
            raise ValueError("Invalid index history row")
        prices = dict(zip(("open", "close", "high", "low"), map(float, raw[1:5])))
        if not all(math.isfinite(value) and value > 0 for value in prices.values()):
            raise ValueError("Invalid index price")
        if prices["high"] < max(prices.values()) or prices["low"] > min(prices.values()):
            raise ValueError("Invalid index OHLC")
        if datetime.fromisoformat(raw[0]).date() > datetime.now(timezone.utc).date():
            raise ValueError("Future index history")
        rows.append({"date": datetime.fromisoformat(raw[0]).date().isoformat(), **prices})
    if len(rows) < 21 or len({row["date"] for row in rows}) != len(rows):
        raise ValueError("Insufficient or duplicate index history")
    return sorted(rows, key=lambda row: row["date"])


def index_features(quote, history):
    if not quote:
        return {}
    quote_day = quote["observed_at"][:10]
    closes = [row["close"] for row in history if row["date"] < quote_day] + [quote["last"]]
    values = pd.Series(closes, dtype=float)
    previous = quote.get("previousClose")
    return {
        "return_5d": float(values.iloc[-1] / values.iloc[-6] - 1) if len(values) >= 6 else None,
        "return_20d": float(values.iloc[-1] / values.iloc[-21] - 1) if len(values) >= 21 else None,
        "volatility_20d": float(values.pct_change().iloc[-20:].std() * math.sqrt(252)) if len(values) >= 21 else None,
        "ma20_deviation": float(values.iloc[-1] / values.iloc[-20:].mean() - 1) if len(values) >= 20 else None,
        "amplitude": (quote["high"] - quote["low"]) / previous if previous and previous > 0 else None,
        "opening_gap": quote["open"] / previous - 1 if previous and previous > 0 else None,
    }


def collect_overview(token, history_only=False):
    """Collect bounded public inputs in a worker and atomically replace the cache."""
    try:
        with _broker() as broker:
            owned = broker.eval(
                "if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('expire',KEYS[1],180) end",
                1, _LOCK_KEY, token,
            )
        if not owned:
            return {"status": "superseded"}
        store = _store()
        previous, _ = _cached(store)
        old = {item["code"]: item for item in previous.get("indices", [])}
        now = datetime.now(timezone.utc)
        quotes_expected = not history_only
        try:
            quotes = fetch_index_quotes() if quotes_expected else {}
        except Exception:
            quotes = {}

        def collect(spec):
            code, key, name_cn, name_en = spec
            cached = old.get(code, {})
            history = cached.get("history", [])
            history_at = cached.get("history_collected_at")
            history_error = None
            if history_only or not history_at or (now - datetime.fromisoformat(history_at)).total_seconds() > 21600:
                try:
                    history = fetch_index_history(code)
                    history_at = datetime.now(timezone.utc).isoformat()
                except Exception:
                    history_error = "history_unavailable"
            quote = quotes.get(code)
            quote_at = now.isoformat() if quote else cached.get("quote_collected_at")
            quote = quote or cached.get("quote")
            return {
                "code": code, "key": key, "name_cn": name_cn, "name_en": name_en,
                "quote": quote, "quote_collected_at": quote_at,
                "history": history, "history_collected_at": history_at,
                "features": index_features(quote, history),
                "quote_error": (None if code in quotes else "quote_unavailable") if quotes_expected else None,
                "history_error": history_error,
                "source": "tencent", "price_unit": "index_points",
                "history_vintage": "latest_provider_revision_only",
            }

        with ThreadPoolExecutor(max_workers=4) as pool:
            items = list(pool.map(collect, INDICES))
        payload = {"indices": items, "collected_at": now.isoformat()}
        payload["content_sha256"] = hashlib.sha256(json.dumps(items, sort_keys=True, allow_nan=False).encode()).hexdigest()
        with _broker() as broker:
            if broker.get(_LOCK_KEY) != token.encode():
                return {"status": "superseded"}
        with store._connect() as connection:
            connection.execute(
                """INSERT INTO cn_index_overview_cache VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET
                payload_json=excluded.payload_json,attempted_at=excluded.attempted_at
                WHERE excluded.attempted_at > cn_index_overview_cache.attempted_at""",
                (json.dumps(payload, allow_nan=False), now.isoformat()),
            )
        return {"indices": len(items), "quotes": len(quotes)}
    finally:
        try:
            with _broker() as broker:
                broker.eval(_RELEASE_LOCK, 1, _LOCK_KEY, token)
        except Exception:
            logger.warning("Could not release index refresh lease", exc_info=True)
