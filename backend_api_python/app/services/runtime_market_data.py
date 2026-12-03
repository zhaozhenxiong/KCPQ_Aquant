"""Bounded CNStock/USStock history and quote synchronization for workers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import math
import os
import re
from uuid import uuid4

import requests

from app.data_sources.local_cn_stock import LocalCNStockStore
from app.data_sources.tencent import normalize_cn_code, parse_quote_to_ticker
from app.services.market_schedule import is_equity_market_open, latest_completed_session
from app.services.us_market_store import is_current, latest_daily_dates, normalize_us_symbol
from app.utils.cache import CacheManager
from app.utils.db import get_db_connection
from app.utils.logger import get_logger

logger = get_logger(__name__)
US_INDICES = (
    ("^GSPC", "sp500", "标普500", "S&P 500"),
    ("^NDX", "nasdaq100", "纳斯达克100", "Nasdaq 100"),
    ("^DJI", "dowJones", "道琼斯", "Dow Jones"),
)
_LOCK_KEY = "kcpq:runtime-market-data:sync"
_RELEASE_LOCK = "if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) end"
_cache = CacheManager()


def _history_days():
    try:
        return min(3650, max(30, int(os.getenv("RUNTIME_MARKET_HISTORY_DAYS", "400"))))
    except (TypeError, ValueError):
        return 400


def _broker():
    import redis
    from app.celery_app import celery_app

    return redis.Redis.from_url(celery_app.conf.broker_url, socket_connect_timeout=1, socket_timeout=1)


def watchlist_rows():
    """Read current user selections; removed markets never reach a provider."""
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            cur.execute(
                """SELECT w.user_id,a.id AS asset_id,a.market,a.symbol,a.name
                FROM qd_watchlist w JOIN qd_market_assets a ON a.id=w.asset_id
                WHERE a.is_active=1 AND a.market IN ('CNStock','USStock') ORDER BY w.user_id,w.id"""
            )
            return [dict(row) for row in (cur.fetchall() or [])]
        finally:
            cur.close()


def normalized_targets(rows):
    targets = []
    seen = set()
    for row in rows:
        market = row.get("market")
        try:
            if market == "CNStock":
                from app.services.cn_market import canonical_cn_symbol

                symbol = canonical_cn_symbol(row.get("symbol"))
            elif market == "USStock":
                symbol = normalize_us_symbol(row.get("symbol"))
            else:
                continue
        except (TypeError, ValueError):
            logger.warning("Skipping invalid runtime watchlist symbol for %s", market)
            continue
        key = (market, symbol, int(row.get("asset_id") or 0))
        if key not in seen:
            seen.add(key)
            targets.append({**row, "symbol": symbol})
    return targets


def _cn_store():
    from app.services.cn_data_profiles import profile_path

    return LocalCNStockStore(profile_path())


def _cn_latest_sessions(symbols):
    if not symbols:
        return {}
    store = _cn_store()
    output = {}
    with store._connect() as connection:
        for offset in range(0, len(symbols), 400):
            chunk = symbols[offset:offset + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = connection.execute(
                f"SELECT symbol,MAX(day) AS latest FROM daily_bars WHERE symbol IN ({placeholders}) GROUP BY symbol",
                chunk,
            ).fetchall()
            output.update({row["symbol"]: row["latest"] for row in rows if row["latest"]})
    return output


def dispatch_cn_history(rows, now, *, force=False):
    from app.services.cn_data_profiles import current_profile
    from app.services.cn_market_import_jobs import retry_stale, start_job

    target = latest_completed_session("CNStock", now).date().isoformat()
    grouped = {}
    for row in rows:
        if row["market"] == "CNStock":
            grouped.setdefault(int(row["user_id"]), set()).add(row["symbol"])
    symbols = sorted({symbol for values in grouped.values() for symbol in values})
    latest = _cn_latest_sessions(symbols)
    jobs = []
    for user_id, user_symbols in sorted(grouped.items()):
        stale = sorted(symbol for symbol in user_symbols if latest.get(symbol, "") < target)
        for offset in range(0, len(stale), 100):
            chunk = stale[offset:offset + 100]
            if not chunk:
                continue
            digest = hashlib.sha256(",".join(chunk).encode()).hexdigest()[:24]
            payload = {
                "symbols": chunk, "timeframe": "1d", "start_date": (
                    datetime.fromisoformat(target).date() - timedelta(days=_history_days())
                ).isoformat(),
                "end_date": target, "mode": "incremental", "incremental": True,
                "overlap_sessions": 5, "data_profile": current_profile(),
            }
            result = start_job(user_id, payload, f"runtime:{target}:{digest}")
            if result.get("status") in {"complete", "partial"}:
                requeued = retry_stale(user_id, result["job_id"], target)
                if requeued:
                    result = {**result, "status": "queued", "stale_requeued": requeued}
            jobs.append(result)
    return {"target": target, "symbols": len(symbols), "stale": sum(latest.get(symbol, "") < target for symbol in symbols), "jobs": jobs}


def dispatch_us_history(rows, now, *, force=False):
    target = latest_completed_session("USStock", now).date().isoformat()
    symbols = {row["symbol"] for row in rows if row["market"] == "USStock"}
    symbols.update(item[0] for item in US_INDICES)
    symbols = sorted(symbols)
    latest = latest_daily_dates(symbols)
    from app.tasks.runtime_market_data import sync_us_market_daily

    queued = []
    for symbol in symbols:
        if is_current(symbol, target, latest=latest.get(symbol)):
            continue
        attempt_key = f"runtime:us-history-attempt:{target}:{symbol}"
        if not force and _cache.get(attempt_key):
            continue
        _cache.set(attempt_key, {"queued_at": now.isoformat()}, 300)
        sync_us_market_daily.apply_async(args=[symbol], expires=300, priority=3)
        queued.append(symbol)
    return {"target": target, "symbols": len(symbols), "queued": queued}


def sync_us_daily(symbol, *, force=False):
    """Fetch and persist one bounded daily series, retaining provider revisions."""
    from app.data_sources.us_stock import USStockDataSource
    from app.services.market_schedule import filter_closed_equity_klines
    from app.services.us_market_store import latest_daily_date, save_daily_bars

    symbol = normalize_us_symbol(symbol)
    target = latest_completed_session("USStock").date().isoformat()
    latest = latest_daily_date(symbol)
    if not force and is_current(symbol, target, latest=latest):
        return {"symbol": symbol, "status": "current", "latest": latest}
    days = _history_days() if not latest else min(_history_days(), max(20, (datetime.fromisoformat(target).date() - datetime.fromisoformat(latest).date()).days + 15))
    limit = min(2500, max(30, days))
    rows = USStockDataSource().get_kline(symbol, "1D", limit)
    rows = filter_closed_equity_klines(rows, "1d", "USStock")
    from app.services.us_market_store import US_TIMEZONE

    rows = [row for row in rows if datetime.fromtimestamp(row["time"], timezone.utc).astimezone(US_TIMEZONE).date().isoformat() <= target]
    if not rows:
        raise RuntimeError(f"No completed USStock daily bars returned for {symbol}")
    report = save_daily_bars(symbol, rows, source="us-runtime-sync")
    if report["latest"] < target:
        raise RuntimeError(f"USStock daily history remains behind {target}: {symbol}")
    return {**report, "status": "complete", "target": target}


def fetch_cn_watchlist_quotes(symbols):
    """Batch public Tencent quotes and reject malformed or mismatched records."""
    codes = {symbol: normalize_cn_code(symbol).lower() for symbol in symbols}
    found = {}
    code_list = list(codes.values())
    for offset in range(0, len(code_list), 50):
        chunk = code_list[offset:offset + 50]
        response = requests.get(
            "https://qt.gtimg.cn/q=" + ",".join(chunk),
            headers={"Referer": "https://qt.gtimg.cn/", "User-Agent": "Mozilla/5.0"},
            timeout=(3, 8),
        )
        response.raise_for_status()
        if len(response.content) > 512_000:
            raise ValueError("CNStock quote response exceeds size limit")
        for code, raw in re.findall(r'v_([a-z]{2}\d{6})="([^"]*)"', response.content.decode("gbk")):
            symbol = next((key for key, value in codes.items() if value == code), None)
            if not symbol:
                continue
            quote = parse_quote_to_ticker(raw.split("~"))
            values = [quote.get(key) for key in ("last", "previousClose", "open", "high", "low")]
            if (not quote.get("observed_at") or quote.get("symbol") != symbol.split(".")[0]
                    or not all(isinstance(value, (int, float)) and math.isfinite(value) and value > 0 for value in values)
                    or quote["high"] < max(quote["last"], quote["open"], quote["low"])
                    or quote["low"] > min(quote["last"], quote["open"])
                    or quote["timestamp"] > datetime.now(timezone.utc).timestamp() + 60):
                continue
            found[symbol] = {key: value for key, value in quote.items() if key != "raw"}
    return found


def sync_cn_quotes(rows):
    from app.services.cn_execution_context import CNMarketObservationStore
    from app.services.market.quotes import get_price_map

    symbols = sorted({row["symbol"] for row in rows if row["market"] == "CNStock"})
    quotes = fetch_cn_watchlist_quotes(symbols)
    store = CNMarketObservationStore(_cn_store().db_path)
    written = []
    for symbol, quote in quotes.items():
        try:
            _cn_store().validate_symbol(symbol)
            store.put_observation({**quote, "symbol": symbol})
            written.append(symbol)
        except (TypeError, ValueError) as exc:
            logger.warning("Rejected CNStock runtime observation %s: %s", symbol, exc)
    accepted = [row for row in rows if row["market"] == "CNStock" and row["symbol"] in written]
    prices = get_price_map(accepted, timeout_sec=15) if accepted else []
    return {"requested": len(symbols), "observations": len(written), "prices": len([row for row in prices if row.get("price", 0) > 0])}


def sync_us_quotes(rows, now):
    from app.services.market.quotes import get_price_map

    requests_rows = [row for row in rows if row["market"] == "USStock"]
    requests_rows.extend(
        {"market": "USStock", "symbol": symbol, "asset_id": 0, "name": name_en}
        for symbol, _, _, name_en in US_INDICES
    )
    prices = get_price_map(requests_rows, timeout_sec=45)
    by_symbol = {row["symbol"]: row for row in prices if float(row.get("price") or 0) > 0}
    previous = (_cache.get("runtime:us-indices") or {}).get("indices", [])
    old = {row["symbol"]: row for row in previous}
    indices = []
    for symbol, key, name_cn, name_en in US_INDICES:
        quote = by_symbol.get(symbol)
        cached = old.get(symbol, {})
        indices.append({
            "code": symbol, "symbol": symbol, "key": key, "name_cn": name_cn, "name_en": name_en,
            "quote": quote or cached.get("quote"), "quote_collected_at": now.isoformat() if quote else cached.get("quote_collected_at"),
            "quote_error": None if quote else "quote_unavailable", "source": "us-quote-providers", "price_unit": "index_points",
        })
    _cache.set("runtime:us-indices", {"indices": indices, "attempted_at": now.isoformat()}, 86400)
    return {"requested": len(requests_rows), "prices": len(by_symbol), "indices": len(indices)}


def us_index_snapshot():
    payload = _cache.get("runtime:us-indices") or {}
    now = datetime.now(timezone.utc)
    market_open = is_equity_market_open("USStock", now=now)
    indices = payload.get("indices", [])
    for item in indices:
        collected = item.get("quote_collected_at")
        item["stale"] = not collected or (market_open and (now - datetime.fromisoformat(collected)).total_seconds() > 180)
    return {"indices": indices, "market_state": "open" if market_open else "closed", "attempted_at": payload.get("attempted_at")}


def _cn_index_history_due(now, force):
    if force:
        return True
    from app.services.cn_market_overview import _cached, _store

    payload, _ = _cached(_store())
    indices = payload.get("indices", [])
    if not indices:
        return True
    return any(
        not item.get("history_collected_at")
        or (now - datetime.fromisoformat(item["history_collected_at"])).total_seconds() >= 21600
        for item in indices
    )


def run_sync(*, force_history=False):
    """Run one finite pass; beat and startup callers share a short Redis lease."""
    if os.getenv("RUNTIME_MARKET_DATA_ENABLED", "true").strip().lower() not in {"1", "true", "yes", "on"}:
        return {"status": "disabled"}
    token = uuid4().hex
    try:
        with _broker() as broker:
            if not broker.set(_LOCK_KEY, token, nx=True, ex=180):
                return {"status": "already_running"}
    except Exception as exc:
        logger.warning("Runtime market sync lease unavailable: %s", exc)
        return {"status": "lease_unavailable"}
    now = datetime.now(timezone.utc)
    report = {"status": "complete", "started_at": now.isoformat(), "force_history": bool(force_history)}
    try:
        rows = normalized_targets(watchlist_rows())
        report["watchlist"] = {"CNStock": sum(row["market"] == "CNStock" for row in rows), "USStock": sum(row["market"] == "USStock" for row in rows)}
        for market in ("CNStock", "USStock"):
            opened = is_equity_market_open(market, now=now)
            state = {"open": opened}
            try:
                history = dispatch_cn_history(rows, now, force=force_history) if market == "CNStock" else dispatch_us_history(rows, now, force=force_history)
                state["history"] = history
            except Exception as exc:
                logger.exception("Runtime %s history dispatch failed", market)
                state["history_error"] = type(exc).__name__
            try:
                if market == "CNStock":
                    from app.services.cn_market_overview import _enqueue_refresh

                    if opened:
                        _enqueue_refresh()
                        state["index_refresh"] = "queued"
                    elif _cn_index_history_due(now, force_history):
                        _enqueue_refresh(history_only=True)
                        state["index_history"] = "queued"
                    if opened:
                        state["quotes"] = sync_cn_quotes(rows)
                elif opened:
                    state["quotes"] = sync_us_quotes(rows, now)
            except Exception as exc:
                logger.exception("Runtime %s quote sync failed", market)
                state["quote_error"] = type(exc).__name__
            report[market] = state
        logger.info("Runtime market synchronization finished: %s", report)
        return report
    finally:
        try:
            with _broker() as broker:
                broker.eval(_RELEASE_LOCK, 1, _LOCK_KEY, token)
        except Exception:
            logger.warning("Could not release runtime market sync lease", exc_info=True)
