"""Persistent USStock daily bars in the PostgreSQL business database."""

from __future__ import annotations

from datetime import date, datetime, timezone
import math
import re
from zoneinfo import ZoneInfo

from app.utils.db import get_db_connection

US_TIMEZONE = ZoneInfo("America/New_York")
_SYMBOL = re.compile(r"^[A-Z0-9^][A-Z0-9.^$-]{0,31}$")
_UNSET = object()


def normalize_us_symbol(symbol: str) -> str:
    normalized = str(symbol or "").strip().upper()
    if not _SYMBOL.fullmatch(normalized):
        raise ValueError("Invalid USStock symbol")
    return normalized


def latest_daily_dates(symbols: list[str]) -> dict[str, str]:
    normalized = sorted({normalize_us_symbol(symbol) for symbol in symbols})
    if not normalized:
        return {}
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            cur.execute(
                "SELECT symbol,MAX(bar_date) AS latest FROM qd_us_market_daily_bars WHERE symbol=ANY(%s) GROUP BY symbol",
                (normalized,),
            )
            rows = cur.fetchall() or []
        finally:
            cur.close()
    return {row["symbol"]: row["latest"].isoformat() for row in rows if row.get("latest")}


def latest_daily_date(symbol: str) -> str | None:
    return latest_daily_dates([symbol]).get(normalize_us_symbol(symbol))


def save_daily_bars(symbol: str, rows: list[dict], *, source: str = "us-market") -> dict:
    normalized = normalize_us_symbol(symbol)
    accepted = {}
    for row in rows or []:
        timestamp = int(row["time"])
        values = {key: float(row[key]) for key in ("open", "high", "low", "close")}
        volume = float(row.get("volume") or 0)
        if not all(math.isfinite(value) and value > 0 for value in values.values()):
            raise ValueError("USStock OHLC prices must be finite and positive")
        if not math.isfinite(volume) or volume < 0:
            raise ValueError("USStock volume must be finite and nonnegative")
        if values["high"] < max(values.values()) or values["low"] > min(values.values()):
            raise ValueError("Invalid USStock OHLC bounds")
        stamp = datetime.fromtimestamp(timestamp, timezone.utc)
        if stamp > datetime.now(timezone.utc).replace(microsecond=0):
            raise ValueError("USStock bars cannot be in the future")
        bar_date = stamp.astimezone(US_TIMEZONE).date().isoformat()
        accepted[bar_date] = (bar_date, timestamp, values, volume)
    if not accepted:
        return {"symbol": normalized, "rows": 0, "latest": latest_daily_date(normalized)}
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            for bar_date, timestamp, values, volume in accepted.values():
                cur.execute(
                    """INSERT INTO qd_us_market_daily_bars(
                        symbol,bar_date,bar_time,open_price,high_price,low_price,close_price,volume,source,collected_at
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())
                    ON CONFLICT(symbol,bar_date) DO UPDATE SET
                        bar_time=EXCLUDED.bar_time,open_price=EXCLUDED.open_price,
                        high_price=EXCLUDED.high_price,low_price=EXCLUDED.low_price,
                        close_price=EXCLUDED.close_price,volume=EXCLUDED.volume,
                        source=EXCLUDED.source,collected_at=NOW()""",
                    (
                        normalized, bar_date, timestamp, values["open"], values["high"],
                        values["low"], values["close"], volume, str(source or "us-market")[:80],
                    ),
                )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            cur.close()
    return {"symbol": normalized, "rows": len(accepted), "latest": max(accepted)}


def load_daily_bars(
    symbol: str,
    *,
    limit: int = 300,
    before_time: int | None = None,
    after_time: int | None = None,
) -> list[dict]:
    normalized = normalize_us_symbol(symbol)
    clauses, params = ["symbol=%s"], [normalized]
    if before_time is not None:
        clauses.append("bar_time<%s")
        params.append(int(before_time))
    if after_time is not None:
        clauses.append("bar_time>%s")
        params.append(int(after_time))
    bounded_limit = min(5000, max(1, int(limit or 300)))
    params.append(bounded_limit)
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            cur.execute(
                f"""SELECT bar_time,open_price,high_price,low_price,close_price,volume,source,bar_date
                FROM qd_us_market_daily_bars WHERE {' AND '.join(clauses)}
                ORDER BY bar_date DESC LIMIT %s""",
                tuple(params),
            )
            rows = list(cur.fetchall() or [])
        finally:
            cur.close()
    return [
        {
            "time": int(row["bar_time"]), "open": float(row["open_price"]),
            "high": float(row["high_price"]), "low": float(row["low_price"]),
            "close": float(row["close_price"]), "volume": float(row["volume"]),
            "source": row["source"], "date": row["bar_date"].isoformat(),
        }
        for row in reversed(rows)
    ]


def is_current(symbol: str, target: date | datetime | str, *, latest=_UNSET) -> bool:
    target_day = target if isinstance(target, str) else target.date().isoformat() if isinstance(target, datetime) else target.isoformat()
    observed = latest_daily_date(symbol) if latest is _UNSET else latest
    return bool(observed and observed >= target_day)
