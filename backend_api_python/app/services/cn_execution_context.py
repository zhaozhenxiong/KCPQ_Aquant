"""Dated market observations and validation for A-share virtual execution."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import json
import math
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterable, Iterator, Mapping
from zoneinfo import ZoneInfo

from app.data_sources.local_cn_stock import default_cn_db_path
from app.services.cn_market import CN_RULESET_VERSION, CN_TIMEZONE, canonical_cn_symbol, price_limit_values


def _instant(value: Any) -> datetime:
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, (int, float)) or (isinstance(value, str) and value.replace(".", "", 1).isdigit()):
        seconds = float(value)
        if seconds > 10_000_000_000:
            seconds /= 1000
        stamp = datetime.fromtimestamp(seconds, timezone.utc)
    else:
        stamp = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("observation_timestamp_timezone_required")
    return stamp.astimezone(timezone.utc)


def _number(value: Any, field: str) -> float:
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"invalid_{field}")
    return result


def _flag(value: Any, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    if value in (0, 1, "0", "1"):
        return bool(int(value))
    raise ValueError(f"invalid_{field}")


def _provenance(row: Mapping[str, Any]) -> tuple[str, str]:
    source = str(row.get("source") or "").strip()
    kind = str(row.get("data_kind") or "").strip()
    if not source or kind not in {"synthetic", "market_observation"}:
        raise ValueError("observation_provenance_required")
    if "synthetic" in source.lower() and kind != "synthetic":
        raise ValueError("observation_provenance_conflict")
    return source, kind


def _status(row: Mapping[str, Any], symbol: str) -> dict[str, Any]:
    source, kind = _provenance(row)
    day = date.fromisoformat(str(row.get("trade_date") or "")).isoformat()
    observed = _instant(row.get("observed_at"))
    available = _instant(row.get("available_at") or observed)
    if available < observed:
        raise ValueError("status_available_before_observation")
    suspended = _flag(row.get("suspended"), "suspended")
    is_st = _flag(row.get("is_st"), "is_st")
    no_limit = _flag(row.get("no_price_limit", False), "no_price_limit")
    listing_index = row.get("listing_day_index")
    if listing_index == "":
        listing_index = None
    if listing_index is not None:
        parsed_index = int(listing_index)
        if parsed_index < 0 or parsed_index != float(listing_index):
            raise ValueError("invalid_listing_day_index")
        listing_index = parsed_index
    upper, lower = row.get("limit_up_price"), row.get("limit_down_price")
    previous = row.get("previous_close")
    upper = None if upper == "" else upper
    lower = None if lower == "" else lower
    previous = None if previous == "" else previous
    if no_limit:
        if upper is not None or lower is not None:
            raise ValueError("conflicting_price_limits")
        upper, lower = None, None
    elif upper is not None and lower is not None:
        upper = _number(upper, "limit_up_price")
        lower = _number(lower, "limit_down_price")
        if lower > upper:
            raise ValueError("invalid_price_limit_range")
    elif previous is not None and listing_index is not None:
        previous = _number(previous, "previous_close")
        upper, lower = price_limit_values(
            symbol, day, previous, is_st=is_st,
            listing_day_index=listing_index,
        )
        no_limit = upper is None and lower is None
    else:
        raise ValueError("price_limit_status_required")
    return {
        "symbol": symbol, "trade_date": day, "source": source, "data_kind": kind,
        "observed_at": observed.isoformat(), "available_at": available.isoformat(),
        "suspended": suspended, "is_st": is_st,
        "previous_close": _number(previous, "previous_close") if previous is not None else None,
        "limit_up_price": upper, "limit_down_price": lower, "no_price_limit": no_limit,
        "listing_day_index": listing_index, "ruleset_version": CN_RULESET_VERSION,
    }


def _observation(row: Mapping[str, Any], symbol: str) -> dict[str, Any]:
    if row.get("price_kind") == "daily_close":
        raise ValueError("daily_close_not_intraday_observation")
    source, kind = _provenance(row)
    observed = _instant(row.get("observed_at") or row.get("timestamp"))
    available = _instant(row.get("available_at") or observed)
    if available < observed:
        raise ValueError("price_available_before_observation")
    day = observed.astimezone(ZoneInfo(CN_TIMEZONE)).date().isoformat()
    if row.get("trade_date") and str(row["trade_date"]) != day:
        raise ValueError("observation_trade_date_mismatch")
    result = {
        "symbol": symbol, "price": _number(row.get("price") or row.get("last"), "price"),
        "observed_at": observed.isoformat(), "available_at": available.isoformat(),
        "trade_date": day, "source": source, "data_kind": kind,
        "delayed": _flag(row.get("delayed", False), "delayed"),
    }
    for field in ("previous_close", "open", "high", "low"):
        value = row.get(field, row.get("previousClose") if field == "previous_close" else None)
        if value not in (None, ""):
            result[field] = _number(value, field)
    if isinstance(row.get("status"), Mapping):
        status_row = {**row["status"]}
        for field in ("source", "data_kind", "trade_date", "observed_at", "available_at"):
            status_row.setdefault(field, result[field])
        result["status"] = _status(status_row, symbol)
    return result


def _state_values(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return tuple(row.get(field) for field in ("suspended", "is_st", "limit_up_price", "limit_down_price", "no_price_limit", "data_kind"))


class CNMarketObservationStore:
    """Portable market-input history, independent of durable account state."""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path).expanduser().resolve() if db_path else default_cn_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS cn_market_observations (
                    symbol TEXT NOT NULL, observed_at REAL NOT NULL,
                    available_at REAL NOT NULL, source TEXT NOT NULL, payload TEXT NOT NULL,
                    collected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (symbol, observed_at, source)
                );
                CREATE TABLE IF NOT EXISTS cn_market_status (
                    symbol TEXT NOT NULL, trade_date TEXT NOT NULL, observed_at REAL NOT NULL,
                    available_at REAL NOT NULL, source TEXT NOT NULL, payload TEXT NOT NULL,
                    collected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (symbol, trade_date, observed_at, source)
                );
            """)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _write_status(connection: sqlite3.Connection, row: Mapping[str, Any]) -> None:
        key = (row["symbol"], row["trade_date"], _instant(row["observed_at"]).timestamp(), row["source"])
        existing = connection.execute(
            "SELECT payload FROM cn_market_status WHERE symbol=? AND trade_date=? AND observed_at=? AND source=?", key,
        ).fetchone()
        if existing and json.loads(existing["payload"]) != row:
            raise ValueError("status_revision_conflict")
        peers = connection.execute(
            "SELECT payload FROM cn_market_status WHERE symbol=? AND trade_date=? AND observed_at=? AND source<>?", key,
        ).fetchall()
        if any(_state_values(json.loads(peer["payload"])) != _state_values(row) for peer in peers):
            raise ValueError("status_source_conflict")
        connection.execute(
            "INSERT INTO cn_market_status (symbol,trade_date,observed_at,available_at,source,payload) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING",
            (row["symbol"], row["trade_date"], _instant(row["observed_at"]).timestamp(),
             _instant(row["available_at"]).timestamp(), row["source"], json.dumps(row)),
        )

    def put_observation(self, row: Mapping[str, Any]) -> dict[str, Any]:
        normalized = _observation(row, canonical_cn_symbol(str(row.get("symbol") or "")))
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            key = (normalized["symbol"], _instant(normalized["observed_at"]).timestamp(), normalized["source"])
            existing = connection.execute(
                "SELECT payload FROM cn_market_observations WHERE symbol=? AND observed_at=? AND source=?", key,
            ).fetchone()
            if existing and json.loads(existing["payload"]) != normalized:
                raise ValueError("observation_revision_conflict")
            peers = connection.execute(
                "SELECT payload FROM cn_market_observations WHERE symbol=? AND observed_at=? AND source<>?", key,
            ).fetchall()
            for peer in peers:
                other = json.loads(peer["payload"])
                if other["price"] != normalized["price"] or other["data_kind"] != normalized["data_kind"]:
                    raise ValueError("observation_source_conflict")
            connection.execute(
                "INSERT INTO cn_market_observations (symbol,observed_at,available_at,source,payload) "
                "VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING",
                (normalized["symbol"], _instant(normalized["observed_at"]).timestamp(),
                 _instant(normalized["available_at"]).timestamp(), normalized["source"], json.dumps(normalized)),
            )
            if normalized.get("status"):
                self._write_status(connection, normalized["status"])
        return normalized

    def put_status(self, row: Mapping[str, Any]) -> dict[str, Any]:
        normalized = _status(row, canonical_cn_symbol(str(row.get("symbol") or "")))
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._write_status(connection, normalized)
        return normalized

    def import_rows(self, rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
        written, errors = 0, []
        for index, row in enumerate(rows, 1):
            try:
                if not isinstance(row, Mapping):
                    raise ValueError("market_input_object_required")
                from app.services.cn_data_profiles import profile_path
                if self.db_path == profile_path('production'):
                    from app.data_sources.local_cn_stock import LocalCNStockStore
                    LocalCNStockStore(self.db_path).validate_symbol(row.get('symbol'))
                    if row.get('data_kind') == 'synthetic' or str(row.get('source','')).startswith('synthetic'):
                        raise ValueError('Synthetic observations require the acceptance profile')
                if "price" in row or "last" in row:
                    self.put_observation(row)
                else:
                    self.put_status(row)
                written += 1
            except (ValueError, TypeError, OverflowError) as exc:
                errors.append({"row": index, "reason": str(exc)})
        return {"rows_written": written, "rows_rejected": len(errors), "errors": errors}

    def latest_observation(self, symbol: str, *, as_of: datetime | None = None) -> dict[str, Any] | None:
        clauses, parameters = ["symbol=?"], [canonical_cn_symbol(symbol)]
        if as_of is not None:
            current = _instant(as_of).timestamp()
            clauses.extend(["observed_at<=?", "available_at<=?"])
            parameters.extend([current, current])
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT payload FROM cn_market_observations WHERE {' AND '.join(clauses)} ORDER BY observed_at DESC, available_at DESC LIMIT 1",
                parameters,
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def status_for_day(self, symbol: str, day: str, *, as_of: datetime | None = None) -> dict[str, Any] | None:
        current = _instant(as_of or datetime.now(timezone.utc))
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM cn_market_status WHERE symbol=? AND trade_date=? "
                "AND available_at<=? ORDER BY observed_at DESC, available_at DESC LIMIT 1",
                (canonical_cn_symbol(symbol), day, current.timestamp()),
            ).fetchone()
        if row:
            return json.loads(row["payload"])
        from app.data_sources.local_cn_stock import LocalCNStockStore

        bars = LocalCNStockStore(self.db_path).get_kline(symbol, limit=1, before_time=int(current.timestamp()), adjust="")
        if not bars or bars[-1].get("date") != day or not bars[-1].get("available_at"):
            return None
        bar = bars[-1]
        if _instant(bar["available_at"]) > current:
            return None
        return _status({
            **bar, "trade_date": day, "observed_at": bar["available_at"],
            "data_kind": "synthetic" if bar.get("data_kind") == "synthetic" else "market_observation",
            "no_price_limit": bar.get("limit_up_price") is None and bar.get("limit_down_price") is None,
        }, canonical_cn_symbol(symbol))

    def coverage(self) -> dict[str, int]:
        with self._connect() as connection:
            observations = connection.execute("SELECT COUNT(*) FROM cn_market_observations").fetchone()[0]
            statuses = connection.execute("SELECT COUNT(*) FROM cn_market_status").fetchone()[0]
        return {"observation_count": observations, "status_count": statuses}


@dataclass(frozen=True)
class CNExecutionContext:
    status: str = "deferred"
    reason: str = "cn_market_observation_required"
    symbol: str = ""
    price: float = 0.0
    observed_at: str = ""
    available_at: str = ""
    trade_date: str = ""
    source: str = ""
    data_kind: str = ""
    delayed: bool = False
    suspended: bool = False
    is_st: bool = False
    limit_up_price: float | None = None
    limit_down_price: float | None = None
    market_status: dict[str, Any] | None = None

    def as_payload(self) -> dict[str, Any]:
        result = asdict(self)
        result["status"] = result.pop("market_status")
        result.pop("reason")
        return result

    def check_fill_price(self, price: float) -> str:
        try:
            value = _number(price, "fill_price")
        except (ValueError, TypeError):
            return "invalid_fill_price"
        if self.limit_up_price is not None and value > self.limit_up_price + 1e-9:
            return "outside_daily_price_limits"
        if self.limit_down_price is not None and value < self.limit_down_price - 1e-9:
            return "outside_daily_price_limits"
        return ""


def resolve_cn_execution_context(
    symbol: str,
    action: str,
    payload: Mapping[str, Any] | None = None,
    *,
    now: datetime | None = None,
    store: CNMarketObservationStore | None = None,
    fetch_online: bool = True,
) -> CNExecutionContext:
    """Choose a current observation and apply the same checks for every fill path."""
    canonical = canonical_cn_symbol(symbol)
    current = _instant(now or datetime.now(timezone.utc))
    day = current.astimezone(ZoneInfo(CN_TIMEZONE)).date().isoformat()
    observations = store or CNMarketObservationStore()
    candidates = []
    persisted = observations.latest_observation(canonical, as_of=current) or observations.latest_observation(canonical)
    if persisted:
        candidates.append(persisted)
    explicit = (payload or {}).get("cn_market_observation")
    if isinstance(explicit, Mapping):
        candidates.append(dict(explicit))
    mode = os.getenv("KCPQ_CN_DATA_MODE", "local").strip().lower()
    if fetch_online and mode in {"online", "hybrid"}:
        from app.data_sources.cn_stock import CNStockDataSource

        try:
            ticker = CNStockDataSource().get_ticker(canonical)
            if ticker.get("observed_at"):
                candidates.append({**ticker, "symbol": canonical, "price": ticker.get("last")})
        except Exception:
            pass
    if not candidates:
        return CNExecutionContext(symbol=canonical)
    try:
        normalized, invalid_reasons = [], []
        for candidate in candidates:
            try:
                if candidate.get("symbol") and canonical_cn_symbol(str(candidate["symbol"])) != canonical:
                    raise ValueError("observation_symbol_mismatch")
                normalized.append(_observation(candidate, canonical))
            except (ValueError, TypeError, OverflowError) as exc:
                invalid_reasons.append(str(exc))
        if not normalized:
            return CNExecutionContext(symbol=canonical, reason=invalid_reasons[0])
        available_quotes = [row for row in normalized if _instant(row["observed_at"]) <= current and _instant(row["available_at"]) <= current]
        normalized = available_quotes or normalized
        quote = max(normalized, key=lambda row: _instant(row["observed_at"]))
        tied = [row for row in normalized if row["observed_at"] == quote["observed_at"]]
        if any(row["price"] != quote["price"] or row["data_kind"] != quote["data_kind"] for row in tied):
            return CNExecutionContext(symbol=canonical, reason="cn_market_observation_source_conflict")
        state = observations.status_for_day(canonical, day, as_of=current)
        nested_state = quote.get("status")
        if nested_state and state and nested_state["observed_at"] == state["observed_at"] and _state_values(nested_state) != _state_values(state):
            return CNExecutionContext(symbol=canonical, reason="cn_market_status_source_conflict")
        if nested_state and (not state or _instant(nested_state["observed_at"]) >= _instant(state["observed_at"])):
            state = nested_state
        fields = {key: quote[key] for key in (
            "symbol", "price", "observed_at", "available_at", "trade_date", "source", "data_kind", "delayed",
        )}
        observed, available = _instant(quote["observed_at"]), _instant(quote["available_at"])
        if observed > current or available > current:
            return CNExecutionContext(**fields, reason="cn_market_observation_future")
        if quote["trade_date"] != day:
            return CNExecutionContext(**fields, reason="cn_market_observation_wrong_session")
        maximum_age = _number(os.getenv("KCPQ_CN_MAX_PRICE_AGE_SECONDS", "120"), "max_price_age_seconds")
        if (current - observed).total_seconds() > maximum_age:
            return CNExecutionContext(**fields, reason="cn_market_observation_stale")
        if not state:
            return CNExecutionContext(**fields, reason="cn_market_status_required")
        if state["trade_date"] != day or _instant(state["observed_at"]) > current or _instant(state["available_at"]) > current:
            return CNExecutionContext(**fields, reason="cn_market_status_wrong_session")
        if state["data_kind"] != quote["data_kind"]:
            return CNExecutionContext(**fields, reason="cn_market_status_provenance_conflict")
        state_fields = {
            **fields, "suspended": state["suspended"], "is_st": state["is_st"],
            "limit_up_price": state["limit_up_price"], "limit_down_price": state["limit_down_price"],
            "market_status": state,
        }
        context = CNExecutionContext(**state_fields, status="ready", reason="")
        if state["suspended"]:
            return CNExecutionContext(**state_fields, status="rejected", reason="suspended")
        if action in {"open_long", "add_long"} and context.limit_up_price is not None and context.price >= context.limit_up_price - 1e-9:
            return CNExecutionContext(**state_fields, status="rejected", reason="limit_up")
        if action in {"close_long", "reduce_long"} and context.limit_down_price is not None and context.price <= context.limit_down_price + 1e-9:
            return CNExecutionContext(**state_fields, status="rejected", reason="limit_down")
        invalid_fill = context.check_fill_price(context.price)
        if invalid_fill:
            return CNExecutionContext(**state_fields, reason=invalid_fill)
        return context
    except (ValueError, TypeError, OverflowError, KeyError) as exc:
        return CNExecutionContext(symbol=canonical, reason=str(exc))
