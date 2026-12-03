"""Bounded AKShare imports into the portable market-data warehouse."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
from functools import partial
import json
import math
import subprocess
import sys
import time
from typing import Any
from zoneinfo import ZoneInfo

from app.data_sources.local_cn_stock import (
    LocalCNStockStore,
    _validate_prices,
    _session_days,
)
from app.services.cn_market import CN_TIMEZONE, canonical_cn_symbol
from app.services.strategy_v2.frequencies import normalize_frequency, frequency_seconds

IMPORT_TIMEFRAMES = frozenset({"1d", "1m", "5m", "15m", "30m", "1h"})
SOURCE = "akshare-eastmoney"
SINA_SOURCE = "akshare-sina"
TENCENT_SOURCE = "akshare-tencent"


class CNMarketOutsideInterval(ValueError):
    """The provider supplies positive historical evidence outside the target window."""


class CNMarketProviderError(RuntimeError):
    """Preserve failed fallback provenance without exposing provider messages."""

    def __init__(self, source: str, fallback_reason: str, error_type: str):
        self.source = source
        self.fallback_reason = fallback_reason
        self.error_type = error_type[:80]
        super().__init__(f"{source} fetch failed ({self.error_type})")


_MINUTE_FETCH_SCRIPT = """
import contextlib
import io
import json
import sys
import akshare as ak

try:
    with contextlib.redirect_stdout(io.StringIO()):
        if sys.argv[1] == 'akshare-eastmoney':
            method = 'stock_zh_a_hist_min_em'
            frame = getattr(ak, method)(symbol=sys.argv[2], period=sys.argv[3],
                start_date=sys.argv[4] + ' 09:30:00', end_date=sys.argv[5] + ' 15:00:00', adjust='')
        else:
            method = 'stock_zh_a_hist_min_sina' if hasattr(ak, 'stock_zh_a_hist_min_sina') else 'stock_zh_a_minute'
            frame = getattr(ak, method)(symbol=sys.argv[2], period=sys.argv[3], adjust='')
    print(json.dumps({'rows': frame.to_dict('records'), 'method': method,
                      'provider_version': str(ak.__version__)}, default=str))
except Exception as exc:
    print(json.dumps({'error_type': type(exc).__name__[:80]}))
    raise SystemExit(2)
"""


def _fetch_minute_provider(source: str, symbol: str, timeframe: str, start: str, end: str):
    """Bound each minute provider independently so a hung primary can fall back."""
    import pandas as pd

    if source not in {SOURCE, SINA_SOURCE}:
        raise ValueError("Unsupported minute provider")
    code, exchange = symbol.split(".")
    provider_symbol = code if source == SOURCE else exchange.lower() + code
    period = "60" if timeframe == "1h" else timeframe[:-1]
    process = subprocess.run(
        [
            sys.executable,
            "-c",
            _MINUTE_FETCH_SCRIPT,
            source,
            provider_symbol,
            period,
            start,
            end,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    payload = json.loads(process.stdout)
    if process.returncode:
        raise CNMarketProviderError(source, "", str(payload.get("error_type", "ProviderProcessError")))
    frame = pd.DataFrame(payload["rows"])
    available_start = available_end = None
    if not frame.empty:
        if source == SINA_SOURCE:
            required = {"day", "open", "high", "low", "close", "volume", "amount"}
            if not required.issubset(frame.columns):
                raise ValueError("Sina SDK response has no valid minute schema")
            frame = frame.rename(
                columns={
                    "day": "时间",
                    "open": "开盘",
                    "high": "最高",
                    "low": "最低",
                    "close": "收盘",
                    "volume": "成交量",
                    "amount": "成交额",
                }
            )
        required = {"时间", "开盘", "最高", "最低", "收盘", "成交量", "成交额"}
        if not required.issubset(frame.columns):
            raise ValueError("Provider response has no valid minute schema")
        available_start = str(frame["时间"].min())[:10]
        available_end = str(frame["时间"].max())[:10]
        frame = frame.loc[frame["时间"].astype(str).str[:10].between(start, end)].copy()
    frame.attrs.update(
        source=source,
        provider_method=payload["method"],
        provider_version=payload["provider_version"],
        input_volume_unit="board_lot" if source == SOURCE else "share",
        timestamp_label="end",
        provider_available_start=available_start,
        provider_available_end=available_end,
    )
    return frame


def validate_request(payload: dict[str, Any]) -> dict[str, Any]:
    scope = payload.get("universe_scope")
    if scope not in (None, "cn_mainboard"):
        raise ValueError("Unsupported universe scope")
    symbols = [] if scope else payload.get("symbols")
    if isinstance(symbols, str):
        symbols = [item.strip() for item in symbols.split(",") if item.strip()]
    if not scope and (not isinstance(symbols, list) or not 1 <= len(symbols) <= 100):
        raise ValueError("Supply between 1 and 100 symbols")
    symbols = sorted({canonical_cn_symbol(item) for item in symbols})
    timeframe = normalize_frequency(payload.get("timeframe", "1d"))
    if timeframe not in IMPORT_TIMEFRAMES:
        raise ValueError("Unsupported AKShare import timeframe")
    start = date.fromisoformat(str(payload.get("start_date", "")))
    end = date.fromisoformat(str(payload.get("end_date", "")))
    today = datetime.now(ZoneInfo(CN_TIMEZONE)).date()
    if start > end or end > today or (end - start).days > 7305:
        raise ValueError("Import dates must be ordered, in the past, and within 20 years")
    incremental = payload.get("incremental", True)
    overlap = payload.get("overlap_sessions", 5)
    if not isinstance(incremental, bool) or not isinstance(overlap, int) or not 1 <= overlap <= 20:
        raise ValueError("Invalid incremental overlap policy")
    result = {
        "symbols": symbols,
        "timeframe": timeframe,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "incremental": incremental,
        "overlap_sessions": overlap,
    }
    if scope:
        result["universe_scope"] = scope
    from app.services.cn_data_profiles import current_profile

    if scope or "data_profile" in payload or current_profile() == "production":
        from app.services.cn_data_profiles import profile_path

        profile = payload.get("data_profile", "production" if scope else current_profile())
        profile_path(profile)
        if scope and profile != "production":
            raise ValueError("Main-board builds require the production profile")
        result["data_profile"] = profile
        if profile == "production" and symbols:
            store = LocalCNStockStore(profile_path(profile))
            for symbol in symbols:
                store.validate_symbol(symbol)
    mode = payload.get("mode")
    if mode not in (None, "backfill", "incremental", "repair"):
        raise ValueError("Invalid update mode")
    if mode:
        result["mode"] = mode
        result["incremental"] = mode != "backfill" and (mode != "repair" or result["incremental"])
    return result


def request_digest(request: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()


_DAILY_FETCH_SCRIPT = """
import contextlib, hashlib, io, json, sys
from datetime import date, timedelta
import akshare as ak
import pandas as pd
try:
    source,symbol,start,end = sys.argv[1:]
    available_start = available_end = None
    raw_response_sha256 = None
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        if source == 'akshare-tencent':
            method = 'stock_zh_a_hist_tx'
            prior = (date.fromisoformat(start) - timedelta(days=40)).strftime('%Y%m%d')
            code,exchange = symbol.split('.')
            try:
                frame = ak.stock_zh_a_hist_tx(symbol=exchange.lower()+code,
                    start_date=prior,end_date=end.replace('-',''),adjust='',timeout=12)
            except (IndexError,KeyError):
                frame = ak.stock_zh_a_hist_tx(symbol=exchange.lower()+code,
                    start_date='19900101',end_date=end.replace('-',''),adjust='',timeout=8)
            if frame.empty:
                frame = ak.stock_zh_a_hist_tx(symbol=exchange.lower()+code,
                    start_date='19900101',end_date=end.replace('-',''),adjust='',timeout=8)
            frame['previous_close'] = frame['close'].shift(1)
            frame = frame.rename(columns={'date':'日期','open':'开盘','high':'最高','low':'最低',
                'close':'收盘','volume':'成交量','amount':'成交额','previous_close':'前收盘'})
        elif source == 'akshare-sina':
            from curl_cffi import requests as curl_requests
            method = 'stock_zh_a_daily:price_payload'
            # Reuse the SDK's bundled price decoder without its separate share-history dependency.
            context = ak.stock_zh_a_daily.__globals__
            code,exchange = symbol.split('.')
            response = curl_requests.get(context['zh_sina_a_stock_hist_url'].format(exchange.lower()+code),
                impersonate='chrome',timeout=12)
            response.raise_for_status()
            raw_response_sha256 = hashlib.sha256(response.content).hexdigest()
            decoder = context['py_mini_racer'].MiniRacer()
            decoder.eval(context['hk_js_decode'])
            content = response.text.split('=')[1].split(';')[0].replace('"','')
            frame = pd.DataFrame(decoder.call('d',content))
            required = {'date','open','high','low','close','volume','amount'}
            if not required.issubset(frame.columns):
                raise ValueError('Invalid Sina daily price schema')
            frame['date'] = pd.to_datetime(frame['date'],utc=True).dt.strftime('%Y-%m-%d')
            frame = frame.sort_values('date').reset_index(drop=True)
            frame['previous_close'] = pd.to_numeric(frame.get('prevclose',pd.Series(index=frame.index,dtype=float)),errors='coerce')
            frame['previous_close'] = frame['previous_close'].fillna(pd.to_numeric(frame['close']).shift(1))
            available_start,available_end = frame['date'].min(),frame['date'].max()
            prior = (date.fromisoformat(start) - timedelta(days=40)).isoformat()
            frame = frame.loc[frame['date'].between(prior,end)].copy()
            frame = frame.rename(columns={'date':'日期','open':'开盘','high':'最高','low':'最低',
                'close':'收盘','volume':'成交量','amount':'成交额','previous_close':'前收盘'})
        else:
            method = 'stock_zh_a_hist'
            frame = ak.stock_zh_a_hist(symbol=symbol[:6],period='daily',
                start_date=start.replace('-',''),end_date=end.replace('-',''),adjust='',timeout=12)
    print(json.dumps({'rows':frame.to_dict('records'),'method':method,'provider_version':str(ak.__version__),'provider_raw_response_sha256':raw_response_sha256,'provider_available_start':available_start or (str(frame['日期'].min()) if len(frame) else None),'provider_available_end':available_end or (str(frame['日期'].max()) if len(frame) else None)},default=str))
except Exception as exc:
    print(json.dumps({'error_type':type(exc).__name__[:80]}))
    raise SystemExit(2)
"""


def _fetch_daily_provider(source, symbol, start, end):
    import pandas as pd

    process = subprocess.run(
        [sys.executable, "-c", _DAILY_FETCH_SCRIPT, source, symbol, start, end],
        timeout=20 if source == SINA_SOURCE else 40,
        capture_output=True,
        text=True,
        check=False,
    )
    payload = json.loads(process.stdout)
    if process.returncode:
        raise CNMarketProviderError(source, "", payload.get("error_type", "ProviderProcessError"))
    frame = pd.DataFrame(payload["rows"])
    volume_correction = None
    sdk_frame_sha256 = hashlib.sha256(frame.to_json(orient="records", date_format="iso").encode()).hexdigest()
    if source == TENCENT_SOURCE and payload["provider_version"] == "1.19.1" and symbol.startswith("000"):
        multiplier = _tencent_volume_multiplier(frame)
        if not frame.empty:
            frame["成交量"] = frame["成交量"] * multiplier
        volume_correction = {
            "sdk_volume_multiplier": multiplier,
            "basis": "amount_price_band_reconciliation",
            "provider_volume_unit": "board_lot" if multiplier == 100 else "share",
        }
    frame.attrs.update(
        source=source,
        provider_method=payload["method"],
        provider_version=payload["provider_version"],
        input_volume_unit="share" if source in {TENCENT_SOURCE, SINA_SOURCE} else "board_lot",
        previous_close_basis=(
            "provider_reference_or_previous_observed_raw_close" if source == SINA_SOURCE
            else "previous_observed_raw_close" if source == TENCENT_SOURCE else "provider_change_amount"
        ),
        provider_available_start=payload.get("provider_available_start"),
        provider_available_end=payload.get("provider_available_end"),
        volume_correction=volume_correction,
        provider_sdk_frame_sha256=sdk_frame_sha256,
        provider_raw_response_sha256=payload.get("provider_raw_response_sha256"),
    )
    return frame


def _tencent_volume_multiplier(frame):
    """Resolve the SDK's omitted conversion for mixed Tencent sz000 history units."""
    if frame.empty or not frame["成交量"].gt(0).any():
        return 1
    traded = frame.loc[frame["成交量"].gt(0) & frame["成交额"].gt(0)]
    if traded.empty:
        raise ValueError("Tencent history volume units cannot be reconciled")
    prices = traded["成交额"] / traded["成交量"]
    candidates = [
        multiplier for multiplier in (1, 100)
        if ((prices / multiplier >= traded["最低"] * 0.5) & (prices / multiplier <= traded["最高"] * 2)).all()
    ]
    if len(candidates) != 1:
        raise ValueError("Tencent history volume units are ambiguous or inconsistent")
    return candidates[0]


def _fetch(symbol: str, timeframe: str, start: str, end: str, *, preferred_source=None):
    providers = [TENCENT_SOURCE, SINA_SOURCE, SOURCE] if timeframe == "1d" else [SOURCE, SINA_SOURCE]
    if preferred_source in providers:
        providers.remove(preferred_source)
        providers.insert(0, preferred_source)
    fallback_reasons = []
    for source in providers:
        try:
            frame = (
                _fetch_daily_provider(source, symbol, start, end)
                if timeframe == "1d"
                else _fetch_minute_provider(source, symbol, timeframe, start, end)
            )
        except Exception as exc:
            error_type = exc.error_type if isinstance(exc, CNMarketProviderError) else type(exc).__name__[:80]
            if source == providers[-1]:
                raise CNMarketProviderError(source, " -> ".join(fallback_reasons), error_type) from None
            fallback_reasons.append(source.removeprefix("akshare-") + ":" + error_type)
            continue
        outside_window = frame.attrs.get("provider_available_end") and frame.attrs["provider_available_end"] < start
        if frame.empty and source != providers[-1] and not outside_window:
            fallback_reasons.append(source.removeprefix("akshare-") + ":empty_response")
            continue
        if fallback_reasons:
            frame.attrs["fallback_reason"] = " -> ".join(fallback_reasons)
        return frame


def _normalize(frame, timeframe: str, start: str, end: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows, rejected = [], []
    identities = set()
    now = datetime.now(timezone.utc)
    source = frame.attrs.get("source", SOURCE)
    if source not in {SOURCE, SINA_SOURCE, TENCENT_SOURCE}:
        raise ValueError("Unsupported import provider provenance")
    volume_multiplier = 1 if source in {SINA_SOURCE, TENCENT_SOURCE} else 100
    for index, original in enumerate(frame.to_dict("records")):
        try:
            if timeframe == "1d" and not start <= str(original.get("日期", ""))[:10] <= end:
                continue
            row = {
                key: float(original[label])
                for key, label in (
                    ("open", "开盘"),
                    ("high", "最高"),
                    ("low", "最低"),
                    ("close", "收盘"),
                    ("volume", "成交量"),
                )
            }
            # Sina supplies shares. Eastmoney supplies 100-share board lots.
            row["volume"] *= volume_multiplier
            row["amount"] = float(original.get("成交额", 0))
            _validate_prices(
                {key: row[key] for key in ("open", "high", "low", "close")},
                row["volume"],
                row["amount"],
            )
            if source == TENCENT_SOURCE and row["volume"] > 0 and row["amount"] > 0:
                weighted_price = row["amount"] / row["volume"]
                if not row["low"] * 0.5 <= weighted_price <= row["high"] * 2:
                    raise ValueError("Tencent volume/amount units cannot be reconciled")
            if timeframe == "1d":
                day = str(original["日期"])[:10]
                available = datetime.fromisoformat(f"{day}T15:00:00").replace(tzinfo=ZoneInfo(CN_TIMEZONE))
                previous = original.get("前收盘")
                change = original.get("涨跌额")
                if previous is not None and math.isfinite(float(previous)) and float(previous) > 0:
                    change = row["close"] - float(previous)
                if change is None or not math.isfinite(float(change)):
                    previous_close = None
                else:
                    previous_close = round(row["close"] - float(change), 6)
                    if previous_close <= 0:
                        raise ValueError("Daily previous close must be positive when supplied")
                row.update(day=day, previous_close=previous_close)
            else:
                end_stamp = datetime.fromisoformat(str(original["时间"]))
                if end_stamp.tzinfo is None:
                    end_stamp = end_stamp.replace(tzinfo=ZoneInfo(CN_TIMEZONE))
                available = end_stamp
                opened = end_stamp - timedelta(seconds=frequency_seconds(timeframe))
                day = opened.astimezone(ZoneInfo(CN_TIMEZONE)).date().isoformat()
                row["time"] = int(opened.timestamp())
                # Opening auction observations are not regular-session bars.
                if end_stamp.hour == 9 and end_stamp.minute == 30:
                    continue
            if not start <= day <= end:
                continue
            if available > now:
                continue
            identity = row.get("time", row.get("day"))
            if identity in identities:
                raise ValueError("Duplicate provider bar")
            identities.add(identity)
            rows.append(row)
        except (TypeError, ValueError, KeyError, OverflowError) as exc:
            rejected.append({"row": index + 1, "reason": str(exc)[:300]})
    return rows, rejected


def _incremental_start(store, symbol, timeframe, start, end, overlap, repair_gaps=True):
    with store._connect() as connection:
        if timeframe == "1d":
            records = connection.execute(
                "SELECT day FROM daily_bars WHERE symbol=? AND day>=? AND day<=? ORDER BY day",
                (symbol, start, end),
            ).fetchall()
        else:
            records = connection.execute(
                "SELECT DISTINCT day FROM minute_bars WHERE symbol=? AND timeframe=? AND day>=? AND day<=? ORDER BY day",
                (symbol, timeframe, start, end),
            ).fetchall()
    days = [row["day"] for row in records]
    if not days:
        return start
    overlap_start = days[-min(overlap, len(days))]
    if not repair_gaps:
        return overlap_start
    expected = _session_days(start, days[-1])
    missing = sorted(set(expected) - set(days))
    return min(overlap_start, missing[0]) if missing else overlap_start


def import_symbol(
    store: LocalCNStockStore,
    *,
    symbol: str,
    timeframe: str,
    start_date: str,
    end_date: str,
    batch_key: str,
    fetcher=None,
    attempts: int = 3,
    delay_seconds: float = 1.0,
    incremental: bool = True,
    overlap_sessions: int = 5,
    repair_gaps: bool = True,
) -> dict[str, Any]:
    """Import one bounded interval, with stable batch replay and row-level diagnostics."""
    from app.services.cn_data_profiles import profile_path

    request = validate_request(
        {
            "symbols": [symbol],
            "timeframe": timeframe,
            "start_date": start_date,
            "end_date": end_date,
            "incremental": incremental,
            "overlap_sessions": overlap_sessions,
            "data_profile": "production" if store.db_path == profile_path("production") else "legacy",
        }
    )
    symbol, timeframe = request["symbols"][0], request["timeframe"]
    serialized = json.dumps(request, sort_keys=True)
    with store._connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute("SELECT * FROM market_import_batches WHERE batch_key=?", (batch_key,)).fetchone()
        previous_request = json.loads(existing["request_json"]) if existing else None
        comparable_request = {key: value for key, value in request.items() if key != "data_profile"}
        if (
            previous_request is not None
            and {key: value for key, value in previous_request.items() if key != "data_profile"} != comparable_request
        ):
            raise ValueError("Import batch key was already used for a different request")
        if existing and existing["status"] in {"complete", "partial"}:
            return json.loads(existing["result_json"])
        connection.execute(
            """INSERT INTO market_import_batches(batch_key,source,status,request_json)
            VALUES (?,?,'running',?) ON CONFLICT(batch_key) DO UPDATE SET status='running',updated_at=CURRENT_TIMESTAMP""",
            (batch_key, SOURCE, serialized),
        )
    if fetcher is None:
        with store._connect() as connection:
            if timeframe == "1d":
                previous = connection.execute(
                    "SELECT source FROM daily_bars WHERE symbol=? ORDER BY day DESC LIMIT 1", (symbol,)
                ).fetchone()
            else:
                previous = connection.execute(
                    "SELECT source FROM minute_bars WHERE symbol=? AND timeframe=? ORDER BY time DESC LIMIT 1",
                    (symbol, timeframe),
                ).fetchone()
        preferred_source = previous["source"] if previous else None
        if preferred_source is None and request["data_profile"] == "production" and timeframe != "1d":
            preferred_source = SINA_SOURCE
        fetcher = partial(_fetch, preferred_source=preferred_source)
    effective_start = (
        _incremental_start(store, symbol, timeframe, start_date, end_date, overlap_sessions, repair_gaps)
        if incremental
        else start_date
    )
    report = {
        "batch_key": batch_key,
        "symbol": symbol,
        "timeframe": timeframe,
        "source": SOURCE,
        "data_kind": "historical",
        "adjustment_factors_available": False,
        "adjust": "",
        "volume_unit": "share",
        "amount_unit": "CNY",
        "start_date": start_date,
        "end_date": end_date,
        "inserted": 0,
        "updated": 0,
        "skipped": 0,
        "rejected": [],
        "rows_written": 0,
        "retained_reference_count": 0,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "effective_start": effective_start,
        "incremental": incremental,
        "overlap_sessions": overlap_sessions,
    }
    try:
        if request["data_profile"] == "production":
            with store._connect() as connection:
                listing = connection.execute(
                    """SELECT s.list_date,s.delist_date,r.metadata_json
                    FROM securities s JOIN cn_security_registry r ON s.symbol=r.symbol WHERE s.symbol=?""",
                    (symbol,),
                ).fetchone()
            if listing and (
                (listing["delist_date"] and listing["delist_date"] < start_date)
                or (listing["list_date"] and listing["list_date"] > end_date)
            ):
                evidence = json.loads(listing["metadata_json"])
                report.update(
                    source="exchange-catalog",
                    availability_state="outside_exchange_listing_interval",
                    list_date=listing["list_date"],
                    delist_date=listing["delist_date"],
                    listing_capture_id=evidence.get("listing_capture_id"),
                    listing_interval_verified=True,
                )
                raise CNMarketOutsideInterval("Requested interval is outside the observed exchange listing interval")
        for attempt in range(max(1, min(3, attempts))):
            try:
                frame = fetcher(symbol, timeframe, effective_start, end_date)
                break
            except Exception:
                if attempt + 1 >= max(1, min(3, attempts)):
                    raise
                time.sleep(max(0, min(5, delay_seconds)) * (attempt + 1))
        actual_source = frame.attrs.get("source", SOURCE)
        report.update(
            source=actual_source,
            provider_frame_sha256=hashlib.sha256(
                frame.to_json(orient="records", date_format="iso").encode()
            ).hexdigest(),
            normalization_version="cn-market-import/2.3",
            volume_correction=frame.attrs.get("volume_correction"),
            provider_sdk_frame_sha256=frame.attrs.get("provider_sdk_frame_sha256"),
            provider_raw_response_sha256=frame.attrs.get("provider_raw_response_sha256"),
            provider_method=frame.attrs.get("provider_method"),
            input_volume_unit="share" if actual_source in {SINA_SOURCE, TENCENT_SOURCE} else "board_lot",
            previous_close_basis=frame.attrs.get("previous_close_basis"),
            timestamp_label=frame.attrs.get("timestamp_label", "daily" if timeframe == "1d" else "end"),
        )
        if frame.attrs.get("fallback_reason"):
            report["fallback_reason"] = frame.attrs["fallback_reason"]
        rows, report["rejected"] = _normalize(frame, timeframe, effective_start, end_date)
        report["normalized_rows_sha256"] = hashlib.sha256(
            json.dumps(rows, sort_keys=True, allow_nan=False).encode()
        ).hexdigest()
        if not rows:
            provider_end = frame.attrs.get("provider_available_end")
            if provider_end and provider_end < effective_start:
                report.update(
                    provider_available_start=frame.attrs.get("provider_available_start"),
                    provider_available_end=provider_end,
                )
                raise CNMarketOutsideInterval("Provider history ends before the requested interval")
            raise ValueError("Provider returned no valid completed bars in the requested interval")
        changed = []
        with store._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            completed = connection.execute(
                "SELECT status,result_json FROM market_import_batches WHERE batch_key=?", (batch_key,)
            ).fetchone()
            if completed and completed["status"] in {"complete", "partial"}:
                return json.loads(completed["result_json"])
            for row in rows:
                if timeframe == "1d":
                    old = connection.execute(
                        "SELECT * FROM daily_bars WHERE symbol=? AND day=?",
                        (symbol, row["day"]),
                    ).fetchone()
                else:
                    old = connection.execute(
                        "SELECT * FROM minute_bars WHERE symbol=? AND timeframe=? AND time=?",
                        (symbol, timeframe, row["time"]),
                    ).fetchone()
                if old and old["source"] != actual_source:
                    raise ValueError("Source conflict: use a separate warehouse for a different dataset")
                if old and timeframe == "1d" and row["previous_close"] is None and old["previous_close"] is not None:
                    row["previous_close"] = float(old["previous_close"])
                    report["retained_reference_count"] += 1
                equal = old is not None and all(
                    float(old[key]) == row[key] for key in ("open", "high", "low", "close", "volume", "amount")
                )
                if equal and timeframe == "1d":
                    previous = float(old["previous_close"]) if old["previous_close"] is not None else None
                    equal = previous == row["previous_close"]
                if equal:
                    report["skipped"] += 1
                else:
                    report["updated" if old else "inserted"] += 1
                    changed.append(row)
            if timeframe == "1d":
                report["rows_written"] = store.write_bars(
                    changed, symbol=symbol, source=actual_source, connection=connection
                )
            else:
                report["rows_written"] = store.write_minute_bars(
                    changed, symbol=symbol, timeframe=timeframe, source=actual_source, connection=connection
                )
            import akshare

            report["provider_version"] = frame.attrs.get("provider_version", akshare.__version__)
            report["status"] = "partial" if report["rejected"] else "complete"
            report["actual_start"] = rows[0].get("day", rows[0].get("time"))
            report["actual_end"] = rows[-1].get("day", rows[-1].get("time"))
            report["finished_at"] = datetime.now(timezone.utc).isoformat()
            connection.execute(
                "UPDATE market_import_batches SET source=?,status=?,result_json=?,updated_at=CURRENT_TIMESTAMP WHERE batch_key=?",
                (report["source"], report["status"], json.dumps(report, ensure_ascii=False), batch_key),
            )
        return report
    except Exception as exc:
        report.update(inserted=0, updated=0, rows_written=0)
        if isinstance(exc, CNMarketProviderError):
            report.update(
                source=exc.source,
                fallback_reason=exc.fallback_reason,
                error_type=exc.error_type,
            )
        if isinstance(exc, CNMarketOutsideInterval):
            report.update(
                status="complete",
                coverage_verified=False,
            )
            report.setdefault("availability_state", "provider_history_outside_requested_interval")
        else:
            report.update(status="failed", error=f"{type(exc).__name__}: {exc}"[:1000])
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    with store._connect() as connection:
        connection.execute(
            "UPDATE market_import_batches SET source=?,status=?,result_json=?,updated_at=CURRENT_TIMESTAMP WHERE batch_key=?",
            (
                report["source"],
                report["status"],
                json.dumps(report, ensure_ascii=False),
                batch_key,
            ),
        )
    return report
