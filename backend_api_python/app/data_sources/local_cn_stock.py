"""Persistent offline-first China A-share daily market data."""

from __future__ import annotations

import csv
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from datetime import datetime, timezone
import math
import json
import hashlib
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterable, Mapping, Optional
from zoneinfo import ZoneInfo

from app.services.cn_market import (
    CN_TIMEZONE,
    canonical_cn_symbol,
    cn_board,
    price_limit_values,
)

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "data" / "kcpq_cn_market.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS securities (
    symbol TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    board TEXT NOT NULL,
    list_date TEXT,
    delist_date TEXT,
    source TEXT NOT NULL DEFAULT 'local',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS trade_calendar (
    day TEXT PRIMARY KEY,
    is_open INTEGER NOT NULL DEFAULT 1 CHECK (is_open IN (0, 1))
);
CREATE TABLE IF NOT EXISTS daily_bars (
    symbol TEXT NOT NULL,
    day TEXT NOT NULL,
    time INTEGER NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL NOT NULL DEFAULT 0,
    amount REAL NOT NULL DEFAULT 0,
    previous_close REAL,
    adjustment_factor REAL NOT NULL DEFAULT 1,
    suspended INTEGER NOT NULL DEFAULT 0 CHECK (suspended IN (0, 1)),
    is_st INTEGER NOT NULL DEFAULT 0 CHECK (is_st IN (0, 1)),
    listing_day_index INTEGER,
    source TEXT NOT NULL DEFAULT 'local',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (symbol, day),
    CHECK (open > 0 AND high > 0 AND low > 0 AND close > 0),
    CHECK (high >= low),
    CHECK (volume >= 0 AND amount >= 0),
    CHECK (adjustment_factor > 0)
);
CREATE INDEX IF NOT EXISTS idx_daily_bars_time ON daily_bars(symbol, time);
CREATE TABLE IF NOT EXISTS minute_bars (
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    time INTEGER NOT NULL,
    day TEXT NOT NULL,
    open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
    volume REAL NOT NULL, amount REAL NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    ingested_at TEXT,
    PRIMARY KEY (symbol, timeframe, time)
);
CREATE INDEX IF NOT EXISTS idx_minute_bars_day ON minute_bars(symbol, day);
CREATE TABLE IF NOT EXISTS market_import_batches (
    batch_key TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    request_json TEXT NOT NULL,
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS import_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    rows_written INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_import_batches_symbol_timeframe
    ON market_import_batches(json_extract(request_json,'$.symbols[0]'),json_extract(request_json,'$.timeframe'));
CREATE TABLE IF NOT EXISTS market_bar_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL, timeframe TEXT NOT NULL, time INTEGER NOT NULL,
    source TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL,
    content_hash TEXT NOT NULL, observed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_market_bar_revisions_key
    ON market_bar_revisions(symbol,timeframe,time);
"""

_ALIASES = {
    "day": ("day", "date", "trade_date", "日期", "交易日期"),
    "symbol": ("symbol", "code", "股票代码", "代码", "证券代码"),
    "name": ("name", "股票名称", "名称", "证券名称"),
    "open": ("open", "开盘", "开盘价"),
    "high": ("high", "最高", "最高价"),
    "low": ("low", "最低", "最低价"),
    "close": ("close", "收盘", "收盘价"),
    "volume": ("volume", "成交量"),
    "amount": ("amount", "成交额"),
    "previous_close": ("previous_close", "pre_close", "昨收", "前收盘"),
    "adjustment_factor": ("adjustment_factor", "adj_factor", "复权因子"),
    "suspended": ("suspended", "is_suspended", "停牌", "是否停牌"),
    "is_st": ("is_st", "st", "ST", "是否ST"),
    "listing_day_index": ("listing_day_index", "上市交易日序号"),
}


def default_cn_db_path() -> Path:
    from app.services.cn_data_profiles import profile_path

    return profile_path()


def _first(row: Mapping[str, Any], field: str, default: Any = None) -> Any:
    for key in _ALIASES[field]:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return default


def _number(row: Mapping[str, Any], field: str, default: float = 0.0) -> float:
    value = _first(row, field, default)
    return float(str(value).replace(",", "").strip())


def _boolean(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "是", "停牌", "st"}
    return bool(value)


def _day(value: Any) -> str:
    raw = str(value).strip()
    if len(raw) == 8 and raw.isdigit():
        raw = f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return datetime.fromisoformat(raw[:10]).date().isoformat()


@lru_cache(maxsize=64)
def _session_days(start: str, end: str) -> list[str]:
    from app.services.market_schedule import _calendar

    calendar = _calendar("CNStock")
    return [value.date().isoformat() for value in calendar.sessions_in_range(start, end)]


def _validate_prices(values: Mapping[str, float], volume: float, amount: float) -> None:
    if any(not math.isfinite(value) for value in [*values.values(), volume, amount]):
        raise ValueError("OHLCV and amount must be finite")
    if min(values.values()) <= 0 or volume < 0 or amount < 0:
        raise ValueError("OHLC prices must be positive and volume/amount nonnegative")
    if values["high"] < max(values["open"], values["close"], values["low"]):
        raise ValueError("High must contain open, close and low")
    if values["low"] > min(values["open"], values["close"]):
        raise ValueError("Low must contain open and close")


def _validate_source(existing: Any, source: str) -> None:
    if existing is not None and str(existing["source"]) != source:
        raise ValueError("Source conflict: use a separate warehouse for a different dataset")


def _bar_time(day: str) -> int:
    local_open = datetime.fromisoformat(f"{day}T09:30:00").replace(tzinfo=ZoneInfo(CN_TIMEZONE))
    return int(local_open.timestamp())


class LocalCNStockStore:
    """SQLite warehouse for raw bars and dated A-share trading status."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path).expanduser().resolve() if db_path else default_cn_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(_SCHEMA)
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(minute_bars)")}
            if "ingested_at" not in columns:
                connection.execute("BEGIN IMMEDIATE")
                columns = {row["name"] for row in connection.execute("PRAGMA table_info(minute_bars)")}
                if "ingested_at" not in columns:
                    connection.execute("ALTER TABLE minute_bars ADD COLUMN ingested_at TEXT")

    def validate_symbol(self, symbol, *, connection=None, source=None):
        from app.services.cn_data_profiles import profile_path

        if self.db_path != profile_path("production"):
            return
        if source is not None and source not in {"cninfo", "akshare-eastmoney", "akshare-sina", "akshare-tencent"}:
            raise ValueError("Production warehouse requires a verified historical source")
        if connection is None:
            with self._connect() as active:
                self.validate_symbol(symbol, connection=active, source=source)
            return
        registry = connection.execute("SELECT 1 FROM sqlite_master WHERE name='cn_security_registry'").fetchone()
        if (
            not registry
            or not connection.execute(
                "SELECT 1 FROM cn_security_registry WHERE symbol=?", (canonical_cn_symbol(symbol),)
            ).fetchone()
        ):
            raise ValueError("Symbol is outside the verified main-board registry")

    def _upsert_security(
        self,
        connection: sqlite3.Connection,
        symbol: str,
        *,
        name: str = "",
        list_date: Optional[str] = None,
        delist_date: Optional[str] = None,
        source: str = "local",
    ) -> str:
        canonical = canonical_cn_symbol(symbol)
        self.validate_symbol(canonical, connection=connection, source=source)
        connection.execute(
            """
            INSERT INTO securities(symbol, name, board, list_date, delist_date, source, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(symbol) DO UPDATE SET
                name = CASE WHEN excluded.name = '' THEN securities.name ELSE excluded.name END,
                board = excluded.board,
                list_date = COALESCE(excluded.list_date, securities.list_date),
                delist_date = COALESCE(excluded.delist_date, securities.delist_date),
                source = excluded.source,
                updated_at = CURRENT_TIMESTAMP
            """,
            (canonical, name, cn_board(canonical), list_date, delist_date, source),
        )
        return canonical

    def upsert_security(
        self,
        symbol: str,
        *,
        name: str = "",
        list_date: Optional[str] = None,
        delist_date: Optional[str] = None,
        source: str = "local",
    ) -> str:
        with self._connect() as connection:
            return self._upsert_security(
                connection,
                symbol,
                name=name,
                list_date=list_date,
                delist_date=delist_date,
                source=source,
            )

    def _previous_close(self, connection: sqlite3.Connection, symbol: str, day: str, fallback: float) -> float:
        row = connection.execute(
            "SELECT close FROM daily_bars WHERE symbol = ? AND day < ? ORDER BY day DESC LIMIT 1",
            (symbol, day),
        ).fetchone()
        return float(row["close"]) if row else float(fallback)

    def write_bars(
        self,
        rows: Iterable[Mapping[str, Any]],
        *,
        symbol: Optional[str] = None,
        source: str = "local",
        connection=None,
    ) -> int:
        normalized = sorted(rows, key=lambda row: _day(_first(row, "day")))
        sessions = (
            set(_session_days(_day(_first(normalized[0], "day")), _day(_first(normalized[-1], "day"))))
            if normalized
            else set()
        )
        written = 0
        with nullcontext(connection) if connection is not None else self._connect() as connection:
            if not connection.in_transaction:
                connection.execute("BEGIN IMMEDIATE")
            for row in normalized:
                raw_symbol = symbol or _first(row, "symbol")
                canonical = canonical_cn_symbol(raw_symbol)
                day = _day(_first(row, "day"))
                if day not in sessions:
                    raise ValueError(f"Not an exchange session: {day}")
                existing = connection.execute(
                    "SELECT * FROM daily_bars WHERE symbol=? AND day=?",
                    (canonical, day),
                ).fetchone()
                _validate_source(existing, source)
                name = str(_first(row, "name", "") or "")
                self._upsert_security(connection, canonical, name=name, source=source)
                open_price = _number(row, "open")
                previous_close = (
                    None
                    if source.startswith("akshare-") and "previous_close" in row and row["previous_close"] is None
                    else _number(row, "previous_close", self._previous_close(connection, canonical, day, open_price))
                )
                suspended = _boolean(_first(row, "suspended", False))
                if suspended and previous_close is None:
                    raise ValueError("Suspended bars require a known previous close")
                if suspended:
                    values = {
                        "open": previous_close,
                        "high": previous_close,
                        "low": previous_close,
                        "close": previous_close,
                    }
                else:
                    close = _number(row, "close", previous_close)
                    values = {
                        "open": open_price,
                        "high": _number(row, "high", close),
                        "low": _number(row, "low", close),
                        "close": close,
                    }
                _validate_prices(values, _number(row, "volume"), _number(row, "amount"))
                if previous_close is not None and (not math.isfinite(previous_close) or previous_close <= 0):
                    raise ValueError("Previous close must be finite and positive")
                factor = _number(row, "adjustment_factor", 1.0)
                if not math.isfinite(factor) or factor <= 0:
                    raise ValueError("Adjustment factor must be finite and positive")
                listing_index = _first(row, "listing_day_index")
                connection.execute(
                    """
                    INSERT INTO daily_bars(
                        symbol, day, time, open, high, low, close, volume, amount,
                        previous_close, adjustment_factor, suspended, is_st,
                        listing_day_index, source, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(symbol, day) DO UPDATE SET
                        time = excluded.time, open = excluded.open, high = excluded.high,
                        low = excluded.low, close = excluded.close, volume = excluded.volume,
                        amount = excluded.amount, previous_close = excluded.previous_close,
                        adjustment_factor = excluded.adjustment_factor,
                        suspended = excluded.suspended, is_st = excluded.is_st,
                        listing_day_index = excluded.listing_day_index,
                        source = excluded.source, updated_at = CURRENT_TIMESTAMP
                    """,
                    (
                        canonical,
                        day,
                        _bar_time(day),
                        values["open"],
                        values["high"],
                        values["low"],
                        values["close"],
                        _number(row, "volume"),
                        _number(row, "amount"),
                        previous_close,
                        _number(row, "adjustment_factor", 1.0),
                        int(suspended),
                        int(_boolean(_first(row, "is_st", "ST" in name.upper()))),
                        int(listing_index) if listing_index not in (None, "") else None,
                        source,
                    ),
                )
                connection.execute(
                    "INSERT INTO trade_calendar(day, is_open) VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET is_open = 1",
                    (day,),
                )
                if existing:
                    updated = connection.execute(
                        "SELECT * FROM daily_bars WHERE symbol=? AND day=?", (canonical, day)
                    ).fetchone()
                    self._record_revision(connection, existing, updated, "1d")
                written += 1
            if written:
                connection.execute(
                    "INSERT INTO import_runs(source, rows_written) VALUES (?, ?)",
                    (source, written),
                )
        return written

    @staticmethod
    def _record_revision(connection, before, after, timeframe):
        previous = {key: before[key] for key in before.keys() if key not in {"updated_at", "ingested_at"}}
        current = {key: after[key] for key in after.keys() if key not in {"updated_at", "ingested_at"}}
        if previous == current:
            return
        before_json = json.dumps(previous, sort_keys=True, allow_nan=False)
        after_json = json.dumps(current, sort_keys=True, allow_nan=False)
        connection.execute(
            """INSERT INTO market_bar_revisions(symbol,timeframe,time,source,before_json,after_json,content_hash,observed_at)
            VALUES (?,?,?,?,?,?,?,?)""",
            (
                current["symbol"],
                timeframe,
                current["time"],
                current["source"],
                before_json,
                after_json,
                hashlib.sha256(after_json.encode()).hexdigest(),
                datetime.now(timezone.utc).isoformat(),
            ),
        )

    def import_csv(
        self,
        path: str | Path,
        *,
        symbol: Optional[str] = None,
        source: str = "csv",
        timeframe: str = "1d",
    ) -> dict[str, Any]:
        with Path(path).expanduser().open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        from app.services.strategy_v2.frequencies import normalize_frequency

        self.validate_symbol(symbol)
        timeframe = normalize_frequency(timeframe)
        if timeframe == "1d":
            written = self.write_bars(rows, symbol=symbol, source=source)
        else:
            if not symbol:
                raise ValueError("Minute CSV imports require an explicit symbol")
            written = self.write_minute_bars(rows, symbol=symbol, timeframe=timeframe, source=source)
        return {
            "rows_written": written,
            "timeframe": timeframe,
            "coverage": self.coverage(),
        }

    def write_minute_bars(
        self,
        rows: Iterable[Mapping[str, Any]],
        *,
        symbol: str,
        timeframe: str = "1m",
        source: str = "csv",
        connection=None,
    ) -> int:
        from app.services.strategy_v2.frequencies import (
            normalize_frequency,
            frequency_seconds,
        )
        from app.services.market_schedule import _calendar
        import pandas as pd

        timeframe = normalize_frequency(timeframe)
        if timeframe not in {"1m", "5m", "15m", "30m", "1h"}:
            raise ValueError("Unsupported native minute timeframe")
        canonical = canonical_cn_symbol(symbol)
        calendar = _calendar("CNStock")
        written = 0
        with nullcontext(connection) if connection is not None else self._connect() as connection:
            if not connection.in_transaction:
                connection.execute("BEGIN IMMEDIATE")
            for row in rows:
                raw_time = row.get("time", row.get("datetime", row.get("时间")))
                if isinstance(raw_time, (int, float)) or str(raw_time).replace(".", "", 1).isdigit():
                    stamp = datetime.fromtimestamp(float(raw_time), timezone.utc)
                else:
                    stamp = datetime.fromisoformat(str(raw_time))
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=ZoneInfo(CN_TIMEZONE))
                local = stamp.astimezone(ZoneInfo(CN_TIMEZONE))
                day = local.date().isoformat()
                if day not in _session_days(day, day):
                    raise ValueError(f"Not an exchange session: {day}")
                session = pd.Timestamp(day)
                opens, closes = calendar.session_open(session), calendar.session_close(session)
                break_start, break_end = calendar.session_break_start(session), calendar.session_break_end(session)
                segments = [(opens, closes)] if pd.isna(break_start) else [(opens, break_start), (break_end, closes)]
                start = int(stamp.timestamp())
                seconds = frequency_seconds(timeframe)
                if not any(
                    int(a.timestamp()) <= start
                    and start + seconds <= int(b.timestamp())
                    and (start - int(a.timestamp())) % seconds == 0
                    for a, b in segments
                ):
                    raise ValueError("Minute bar must fit inside a trading segment")
                if start % 60:
                    raise ValueError("Minute bar must start on a minute boundary")
                values = {key: _number(row, key) for key in ("open", "high", "low", "close")}
                volume, amount = _number(row, "volume"), _number(row, "amount")
                _validate_prices(values, volume, amount)
                existing = connection.execute(
                    "SELECT * FROM minute_bars WHERE symbol=? AND timeframe=? AND time=?",
                    (canonical, timeframe, start),
                ).fetchone()
                _validate_source(existing, source)
                self._upsert_security(connection, canonical, source=source)
                connection.execute(
                    """INSERT INTO minute_bars(symbol,timeframe,time,day,open,high,low,close,volume,amount,source,ingested_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol,timeframe,time) DO UPDATE SET
                    open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,
                    volume=excluded.volume,amount=excluded.amount,source=excluded.source,ingested_at=excluded.ingested_at""",
                    (
                        canonical,
                        timeframe,
                        start,
                        day,
                        values["open"],
                        values["high"],
                        values["low"],
                        values["close"],
                        volume,
                        amount,
                        source,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                if existing:
                    updated = connection.execute(
                        "SELECT * FROM minute_bars WHERE symbol=? AND timeframe=? AND time=?",
                        (canonical, timeframe, start),
                    ).fetchone()
                    self._record_revision(connection, existing, updated, timeframe)
                written += 1
            if written:
                connection.execute(
                    "INSERT INTO import_runs(source,rows_written) VALUES (?,?)",
                    (source, written),
                )
        return written

    @staticmethod
    def _aggregate_metadata(aggregates, originals, seconds, timeframe):
        output = []
        for aggregate in aggregates:
            members = [row for row in originals if aggregate["time"] <= row["time"] < aggregate["time"] + seconds]
            if not members:
                continue
            sources = sorted({row["source"] for row in members})
            data_kinds = {row.get("data_kind", "historical") for row in members}
            data_kind = next(iter(data_kinds)) if len(data_kinds) == 1 else "mixed"
            contains_synthetic = any(
                row.get("contains_synthetic") or row.get("data_kind") in {"synthetic", "mixed"} for row in members
            )
            closed_at = max(row["closed_at"] for row in members)
            output.append(
                {
                    **members[-1],
                    **aggregate,
                    "amount": sum(row.get("amount", 0) for row in members),
                    "closed_at": closed_at,
                    "available_at": datetime.fromtimestamp(closed_at, timezone.utc).isoformat(),
                    "source": ", ".join(sources),
                    "sources": sources,
                    "data_kind": data_kind,
                    "contains_synthetic": contains_synthetic,
                    "timeframe": timeframe,
                    "volume_unit": "share",
                    "amount_unit": "CNY",
                }
            )
        return output

    def _resample_minutes(self, rows, source_seconds, target_seconds):
        from app.services.market_schedule import _calendar
        import pandas as pd

        calendar = _calendar("CNStock")
        buckets = {}
        expected = {}
        for row in rows:
            day = pd.Timestamp(row["day"])
            opens, closes = calendar.session_open(day), calendar.session_close(day)
            break_start, break_end = calendar.session_break_start(day), calendar.session_break_end(day)
            segments = [(opens, closes)] if pd.isna(break_start) else [(opens, break_start), (break_end, closes)]
            for start, end in segments:
                start_time, end_time = int(start.timestamp()), int(end.timestamp())
                if not start_time <= row["time"] < end_time:
                    continue
                bucket = start_time + (row["time"] - start_time) // target_seconds * target_seconds
                expected[bucket] = set(range(bucket, min(bucket + target_seconds, end_time), source_seconds))
                buckets.setdefault(bucket, {})[row["time"]] = row
        aggregates = []
        for bucket, members in sorted(buckets.items()):
            if not expected[bucket].issubset(members):
                continue
            chunk = [members[key] for key in sorted(expected[bucket])]
            aggregates.append(
                {
                    "time": bucket,
                    "open": chunk[0]["open"],
                    "high": max(row["high"] for row in chunk),
                    "low": min(row["low"] for row in chunk),
                    "close": chunk[-1]["close"],
                    "volume": sum(row["volume"] for row in chunk),
                }
            )
        return self._aggregate_metadata(aggregates, rows, target_seconds, "")

    def get_kline(
        self,
        symbol: str,
        timeframe: str = "1d",
        limit: int = 300,
        before_time: Optional[int] = None,
        after_time: Optional[int] = None,
        adjust: str = "qfq",
    ) -> list[dict[str, Any]]:
        from app.services.strategy_v2.frequencies import (
            normalize_frequency,
            frequency_seconds,
        )
        from app.services.market_schedule import resample_equity_klines

        self.validate_symbol(symbol)
        timeframe = normalize_frequency(timeframe)
        if timeframe == "1d":
            rows = self._daily_kline(symbol, limit=0, before_time=before_time, adjust=adjust)
            if before_time is not None:
                rows = [row for row in rows if row["closed_at"] <= int(before_time)]
        elif timeframe == "1w":
            daily = self._daily_kline(symbol, limit=0, before_time=before_time, adjust=adjust)
            cutoff = int(before_time) if before_time is not None else int(datetime.now(timezone.utc).timestamp())
            daily = [row for row in daily if row["closed_at"] <= cutoff]
            rows = resample_equity_klines(daily, "CNStock", 86400, 604800)
            rows = self._aggregate_metadata(rows, daily, 604800, "1w")
        elif timeframe in {"1mo", "3mo", "6mo"}:
            rows = self._calendar_kline(symbol, int(timeframe[:-2]), before_time=before_time, adjust=adjust)
        elif timeframe in {"1m", "3m", "5m", "15m", "30m", "1h"}:
            if adjust not in {"", "none"}:
                raise ValueError("Minute bars currently support raw prices only")
            canonical = canonical_cn_symbol(symbol)
            seconds = frequency_seconds(timeframe)
            cutoff = int(before_time) if before_time is not None else int(datetime.now(timezone.utc).timestamp())
            with self._connect() as connection:
                records = connection.execute(
                    "SELECT * FROM minute_bars WHERE symbol=? AND time < ? ORDER BY time,timeframe",
                    (canonical, cutoff),
                ).fetchall()
            native_rows = {}
            for record in records:
                native_timeframe = record["timeframe"]
                base_seconds = frequency_seconds(native_timeframe)
                closed_at = int(record["time"]) + base_seconds
                if seconds % base_seconds or closed_at > cutoff:
                    continue
                row = dict(record)
                row.update(
                    symbol=canonical,
                    market="CNStock",
                    exchange=canonical.rsplit(".", 1)[1],
                    trade_date=row["day"],
                    closed_at=closed_at,
                    available_at=datetime.fromtimestamp(closed_at, timezone.utc).isoformat(),
                    data_kind=("synthetic" if row["source"].startswith("synthetic") else "historical"),
                    date=row["day"],
                    volume_unit="share",
                    amount_unit="CNY",
                    adjust="",
                    availability_basis="exchange_bar_close_latest_provider_revision"
                    if row["source"].startswith("akshare-")
                    else "exchange_bar_close",
                    historical_pit_coverage="partial" if row["source"].startswith("akshare-") else "unspecified",
                )
                native_rows.setdefault(native_timeframe, []).append(row)
            merged = {}
            # Exact native bars win. Complete finer buckets fill remaining gaps,
            # starting with the closest native frequency for stable precedence.
            for native_timeframe in sorted(native_rows, key=frequency_seconds, reverse=True):
                candidates = native_rows[native_timeframe]
                if native_timeframe != timeframe:
                    candidates = self._resample_minutes(candidates, frequency_seconds(native_timeframe), seconds)
                for row in candidates:
                    row["timeframe"] = timeframe
                    merged.setdefault(row["time"], row)
            rows = [merged[stamp] for stamp in sorted(merged)]
        else:
            raise ValueError("Unsupported local CNStock timeframe")
        if after_time is not None:
            rows = [row for row in rows if row["time"] >= int(after_time)]
        elif limit > 0:
            rows = rows[-int(limit) :]
        return rows

    def _calendar_kline(self, symbol, months, *, before_time=None, adjust=""):
        from app.services.market_schedule import _calendar
        import pandas as pd

        cutoff = int(before_time) if before_time is not None else int(datetime.now(timezone.utc).timestamp())
        daily = self._daily_kline(symbol, limit=0, before_time=cutoff, adjust=adjust)
        buckets = {}
        for row in daily:
            day = datetime.fromisoformat(row["date"])
            month = (day.month - 1) // months * months + 1
            buckets.setdefault((day.year, month), []).append(row)
        calendar = _calendar("CNStock")
        output = []
        for (year, month), members in sorted(buckets.items()):
            start = pd.Timestamp(year=year, month=month, day=1)
            end = start + pd.DateOffset(months=months) - pd.Timedelta(days=1)
            sessions = calendar.sessions_in_range(start, end)
            closed_at = int(calendar.session_close(sessions[-1]).timestamp())
            if closed_at > cutoff:
                continue
            sources = sorted({row["source"] for row in members})
            kinds = {row["data_kind"] for row in members}
            output.append({
                **members[-1],
                "time": int(calendar.session_open(sessions[0]).timestamp()),
                "date": sessions[0].date().isoformat(),
                "trade_date": members[-1]["date"],
                "open": members[0]["open"],
                "high": max(row["high"] for row in members),
                "low": min(row["low"] for row in members),
                "close": members[-1]["close"],
                "volume": sum(row["volume"] for row in members),
                "amount": sum(row["amount"] for row in members),
                "previous_close": members[0]["previous_close"],
                "previous_close_basis": members[0]["previous_close_basis"],
                "closed_at": closed_at,
                "available_at": datetime.fromtimestamp(closed_at, timezone.utc).isoformat(),
                "timeframe": f"{months}mo",
                "period_start": start.date().isoformat(),
                "period_end": end.date().isoformat(),
                "expected_sessions": len(sessions),
                "observed_sessions": len(members),
                "coverage_state": "complete_observed_sessions" if len(members) == len(sessions) else "gap_audit_required",
                "source": ", ".join(sources),
                "sources": sources,
                "data_kind": next(iter(kinds)) if len(kinds) == 1 else "mixed",
                "contains_synthetic": bool(kinds & {"synthetic", "mixed"}),
            })
        return output

    def _daily_kline(
        self,
        symbol: str,
        timeframe: str = "1d",
        limit: int = 300,
        before_time: Optional[int] = None,
        after_time: Optional[int] = None,
        adjust: str = "qfq",
    ) -> list[dict[str, Any]]:
        canonical = canonical_cn_symbol(symbol)
        if adjust not in {"", "none", "qfq", "hfq"}:
            raise ValueError("adjust must be '', 'none', 'qfq', or 'hfq'")
        clauses = ["symbol = ?"]
        parameters: list[Any] = [canonical]
        if before_time is not None:
            clauses.append("time + 19800 <= ?")
            parameters.append(int(before_time))
        if after_time is not None:
            clauses.append("time >= ?")
            parameters.append(int(after_time))
        latest_clauses = ["symbol = ?"]
        latest_parameters: list[Any] = [canonical]
        if before_time is not None:
            latest_clauses.append("time + 19800 <= ?")
            latest_parameters.append(int(before_time))
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT * FROM daily_bars WHERE {' AND '.join(clauses)} ORDER BY day ASC",
                parameters,
            ).fetchall()
            latest = connection.execute(
                f"SELECT adjustment_factor FROM daily_bars WHERE {' AND '.join(latest_clauses)} ORDER BY day DESC LIMIT 1",
                latest_parameters,
            ).fetchone()
        if after_time is None and limit > 0:
            rows = rows[-int(limit) :]
        if adjust in {"qfq", "hfq"} and any(row["source"].startswith("akshare-") for row in rows):
            raise ValueError("Imported AKShare raw bars require verified adjustment factors before adjusted reads")
        latest_factor = float(latest["adjustment_factor"]) if latest else 1.0
        output = []
        for row in rows:
            factor = float(row["adjustment_factor"])
            ratio = factor / latest_factor if adjust == "qfq" else factor if adjust == "hfq" else 1.0
            previous_close = float(row["previous_close"]) if row["previous_close"] is not None else None
            upper, lower = (
                (None, None)
                if previous_close is None
                else price_limit_values(
                    canonical,
                    row["day"],
                    previous_close,
                    is_st=bool(row["is_st"]),
                    listing_day_index=row["listing_day_index"],
                )
            )
            raw_open = float(row["open"])
            suspended = bool(row["suspended"])
            output.append(
                {
                    "time": int(row["time"]),
                    "symbol": canonical,
                    "market": "CNStock",
                    "exchange": canonical.rsplit(".", 1)[1],
                    "timeframe": "1d",
                    "trade_date": row["day"],
                    "date": row["day"],
                    "open": raw_open * ratio,
                    "high": float(row["high"]) * ratio,
                    "low": float(row["low"]) * ratio,
                    "close": float(row["close"]) * ratio,
                    "volume": float(row["volume"]),
                    "amount": float(row["amount"]),
                    "previous_close": previous_close * ratio if previous_close is not None else None,
                    "adjustment_factor": factor,
                    "adjustment_factors_available": not row["source"].startswith("akshare-"),
                    "trading_status_verified": not row["source"].startswith("akshare-"),
                    "previous_close_basis": "unavailable"
                    if previous_close is None
                    else "previous_observed_raw_close"
                    if row["source"] == "akshare-tencent"
                    else "provider_reference_or_previous_observed_raw_close"
                    if row["source"] == "akshare-sina"
                    else "provider",
                    "adjust": adjust,
                    "board": cn_board(canonical),
                    "suspended": suspended,
                    "is_suspended": suspended,
                    "is_st": bool(row["is_st"]),
                    "listing_day_index": row["listing_day_index"],
                    "limit_up": bool(upper is not None and not suspended and raw_open >= upper - 1e-9),
                    "limit_down": bool(lower is not None and not suspended and raw_open <= lower + 1e-9),
                    "limit_up_price": upper * ratio if upper is not None else None,
                    "limit_down_price": lower * ratio if lower is not None else None,
                    "source": row["source"],
                    "closed_at": int(
                        datetime.fromisoformat(f"{row['day']}T15:00:00")
                        .replace(tzinfo=ZoneInfo(CN_TIMEZONE))
                        .timestamp()
                    ),
                    "available_at": datetime.fromisoformat(f"{row['day']}T15:00:00")
                    .replace(tzinfo=ZoneInfo(CN_TIMEZONE))
                    .isoformat(),
                    "updated_at": row["updated_at"],
                    "ingested_at": datetime.fromisoformat(row["updated_at"]).replace(tzinfo=timezone.utc).isoformat(),
                    "availability_basis": "exchange_bar_close_latest_provider_revision"
                    if row["source"].startswith("akshare-")
                    else "exchange_bar_close",
                    "historical_pit_coverage": "partial" if row["source"].startswith("akshare-") else "unspecified",
                    "data_kind": ("synthetic" if row["source"].startswith("synthetic") else "historical"),
                    "volume_unit": "share",
                    "amount_unit": "CNY",
                }
            )
        return output

    @staticmethod
    def _missing_minute_bars(observed, timeframe):
        return sum(1 for _ in LocalCNStockStore._missing_minute_times(observed, timeframe))

    @staticmethod
    def _missing_minute_times(observed, timeframe, *, within_page=False):
        from app.services.market_schedule import _calendar
        from app.services.strategy_v2.frequencies import frequency_seconds
        import pandas as pd

        present = {int(row["time"]) for row in observed}
        days = sorted({row["day"] if "day" in row.keys() else row["date"] for row in observed})
        if not days:
            return
        calendar = _calendar("CNStock")
        seconds = frequency_seconds(timeframe)
        for day in _session_days(days[0], days[-1]):
            session = pd.Timestamp(day)
            opens, closes = calendar.session_open(session), calendar.session_close(session)
            break_start, break_end = calendar.session_break_start(session), calendar.session_break_end(session)
            segments = [(opens, closes)] if pd.isna(break_start) else [(opens, break_start), (break_end, closes)]
            for start, end in segments:
                first, last = int(start.timestamp()), int(end.timestamp())
                if within_page:
                    first = max(first, min(present))
                    last = min(last, max(present) + seconds)
                for stamp in range(first, last, seconds):
                    if stamp not in present:
                        yield stamp

    def coverage_page(self, page=1, page_size=50):
        if page < 1 or not 1 <= page_size <= 100:
            raise ValueError("Invalid coverage pagination")
        with self._connect() as connection:
            total = connection.execute("SELECT COUNT(*) FROM securities").fetchone()[0]
            bars = connection.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0]
            minutes = connection.execute("SELECT COUNT(*) FROM minute_bars").fetchone()[0]
            runs = connection.execute("SELECT COUNT(*) FROM import_runs").fetchone()[0]
            registry = connection.execute("SELECT 1 FROM sqlite_master WHERE name='cn_security_registry'").fetchone()
            membership = {"listed_symbol_count": 0, "delisted_symbol_count": 0}
            if registry:
                membership = dict(
                    connection.execute("""SELECT
                    COALESCE(SUM(json_extract(metadata_json,'$.listing_status')='listed'),0) AS listed_symbol_count,
                    COALESCE(SUM(json_extract(metadata_json,'$.listing_status')='delisted'),0) AS delisted_symbol_count
                    FROM cn_security_registry WHERE active=1""").fetchone()
                )
            membership["unverified_symbol_count"] = (
                total - membership["listed_symbol_count"] - membership["delisted_symbol_count"]
            )
            selected = connection.execute(
                "SELECT symbol,name,board,list_date,delist_date FROM securities ORDER BY symbol LIMIT ? OFFSET ?",
                (page_size, (page - 1) * page_size),
            ).fetchall()
            symbols = []
            for security in selected:
                detail = connection.execute(
                    "SELECT COUNT(*) AS bars,MIN(day) AS start_date,MAX(day) AS end_date,GROUP_CONCAT(DISTINCT source) AS source FROM daily_bars WHERE symbol=?",
                    (security["symbol"],),
                ).fetchone()
                registered = (
                    connection.execute(
                        "SELECT metadata_json FROM cn_security_registry WHERE symbol=?", (security["symbol"],)
                    ).fetchone()
                    if registry
                    else None
                )
                listing_status = (
                    json.loads(registered["metadata_json"]).get("listing_status", "unverified")
                    if registered
                    else "unverified"
                )
                timeframes = {"1d": {"bars": detail["bars"]}}
                for minute in connection.execute(
                    """SELECT timeframe,COUNT(*) AS bars,MIN(time) AS first_time,MAX(time) AS last_time,
                    GROUP_CONCAT(DISTINCT source) AS source FROM minute_bars WHERE symbol=? GROUP BY timeframe""",
                    (security["symbol"],),
                ):
                    timeframes[minute["timeframe"]] = dict(minute)
                symbols.append(
                    {
                        **dict(security),
                        **dict(detail),
                        "timeframes": timeframes,
                        "coverage_state": "gap_audit_required",
                        "listing_status": listing_status,
                    }
                )
        return {
            **membership,
            "database": str(self.db_path),
            "symbol_count": total,
            "bar_count": bars,
            "native_minute_count": minutes,
            "import_run_count": runs,
            "symbols": symbols,
            "page": page,
            "page_size": page_size,
            "has_more": page * page_size < total,
            "data_profile": "production",
            "status_coverage": "historical_status_unverified",
            "adjustment_factors_available": False,
        }

    def source_metadata(self, symbol, timeframe):
        with self._connect() as connection:
            row = connection.execute(
                """SELECT result_json FROM market_import_batches
                WHERE json_extract(request_json,'$.symbols[0]')=? AND json_extract(request_json,'$.timeframe')=?
                AND status IN ('complete','partial') ORDER BY updated_at DESC,batch_key DESC LIMIT 1""",
                (canonical_cn_symbol(symbol), timeframe),
            ).fetchone()
        if row is None:
            return None
        report = json.loads(row["result_json"])
        fields = (
            "batch_key",
            "source",
            "provider_version",
            "provider_method",
            "normalization_version",
            "volume_correction",
            "provider_sdk_frame_sha256",
            "provider_raw_response_sha256",
            "provider_frame_sha256",
            "normalized_rows_sha256",
            "finished_at",
            "actual_start",
            "actual_end",
        )
        return {key: report.get(key) for key in fields}

    def coverage(self) -> dict[str, Any]:
        with self._connect() as connection:
            securities = connection.execute("SELECT symbol,name,board FROM securities ORDER BY symbol").fetchall()
            runs = connection.execute("SELECT COUNT(*) AS count FROM import_runs").fetchone()
            batches = connection.execute(
                "SELECT * FROM market_import_batches ORDER BY created_at DESC LIMIT 20"
            ).fetchall()
            symbols = []
            for security in securities:
                rows = connection.execute(
                    "SELECT day,source FROM daily_bars WHERE symbol=? ORDER BY day",
                    (security["symbol"],),
                ).fetchall()
                days = [row["day"] for row in rows]
                expected = _session_days(days[0], days[-1]) if days else []
                present = set(days)
                intervals = []
                current = []
                for day in expected:
                    if day in present:
                        current.append(day)
                    elif current:
                        intervals.append(
                            {
                                "start_date": current[0],
                                "end_date": current[-1],
                                "bars": len(current),
                            }
                        )
                        current = []
                if current:
                    intervals.append(
                        {
                            "start_date": current[0],
                            "end_date": current[-1],
                            "bars": len(current),
                        }
                    )
                minute = connection.execute(
                    "SELECT timeframe,COUNT(*) AS bars,MIN(time) AS first_time,MAX(time) AS last_time FROM minute_bars WHERE symbol=? GROUP BY timeframe",
                    (security["symbol"],),
                ).fetchall()
                daily_sources = sorted({row["source"] for row in rows})
                sources = set(daily_sources)
                weekly = self.get_kline(security["symbol"], "1w", limit=0, adjust="")
                weekly_sources = sorted({source for row in weekly for source in row.get("sources", [row["source"]])})
                timeframes = {
                    "1d": {"bars": len(rows), "sources": daily_sources},
                    "1w": {"bars": len(weekly), "sources": weekly_sources},
                }
                for item in minute:
                    detail = dict(item)
                    with self._connect() as minute_connection:
                        observed = minute_connection.execute(
                            "SELECT day,time,source FROM minute_bars WHERE symbol=? AND timeframe=? ORDER BY time",
                            (security["symbol"], item["timeframe"]),
                        ).fetchall()
                    detail["sources"] = sorted({row["source"] for row in observed})
                    sources.update(detail["sources"])
                    detail["missing_bars"] = self._missing_minute_bars(observed, item["timeframe"])
                    timeframes[item["timeframe"]] = detail
                symbols.append(
                    {
                        **dict(security),
                        "bars": len(rows),
                        "start_date": days[0] if days else None,
                        "end_date": days[-1] if days else None,
                        "source": ", ".join(sorted(sources)),
                        "sources": sorted(sources),
                        "missing_sessions": [day for day in expected if day not in present],
                        "intervals": intervals,
                        "timeframes": timeframes,
                    }
                )
        return {
            "database": str(self.db_path),
            "symbols": symbols,
            "symbol_count": len(symbols),
            "bar_count": sum(row["bars"] for row in symbols),
            "import_run_count": int(runs["count"]),
            "recent_batches": [
                {
                    **dict(row),
                    "request": json.loads(row["request_json"]),
                    "result": json.loads(row["result_json"]),
                }
                for row in batches
            ],
        }
