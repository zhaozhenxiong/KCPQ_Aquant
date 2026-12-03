"""Observed-time global reference prices and point-in-time sentiment inputs."""

from datetime import datetime, timezone, timedelta
import hashlib
import io
import json
import math
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from app.data_sources.local_cn_stock import LocalCNStockStore
from app.services.cn_data_profiles import profile_path

REFERENCE_SOURCES = {
    "SP500": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500",
    "NASDAQ100": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=NASDAQ100",
    "VIX": "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv",
}
REFERENCE_FIELDS = tuple(
    f"global_{series}_{metric}"
    for series in ("sp500", "nasdaq100")
    for metric in ("return_1d", "momentum_5d", "momentum_20d", "volatility_20d")
) + ("global_vix_level", "global_vix_change_1d", "global_vix_zscore_20d")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reference_prices (
    series_id TEXT NOT NULL, session_date TEXT NOT NULL, value REAL NOT NULL,
    revision_id TEXT NOT NULL, available_at TEXT NOT NULL, source TEXT NOT NULL,
    metadata_json TEXT NOT NULL, PRIMARY KEY(series_id,session_date,revision_id));
CREATE INDEX IF NOT EXISTS idx_reference_prices_time ON reference_prices(series_id,available_at);
CREATE TABLE IF NOT EXISTS reference_factors (
    factor_id TEXT NOT NULL, session_date TEXT NOT NULL, value REAL NOT NULL,
    available_at TEXT NOT NULL, revision_id TEXT NOT NULL, metadata_json TEXT NOT NULL,
    PRIMARY KEY(factor_id,revision_id));
"""


def _hash(payload):
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _store():
    store = LocalCNStockStore(profile_path("production"))
    with store._connect() as connection:
        connection.executescript(_SCHEMA)
    return store


def parse_reference_csv(series, content, *, now=None):
    import exchange_calendars as calendars

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Reference collection time requires a timezone")
    now = now.astimezone(timezone.utc)
    frame = pd.read_csv(io.BytesIO(content))
    date_column, value_column = ("DATE", "CLOSE") if series == "VIX" else ("observation_date", series)
    if date_column not in frame or value_column not in frame:
        raise ValueError("Invalid reference-price schema")
    values = pd.to_numeric(frame[value_column], errors="coerce")
    dates = pd.to_datetime(frame[date_column], errors="coerce")
    calendar = calendars.get_calendar("XNYS")
    output = []
    for date, value in zip(dates, values):
        if pd.isna(date) or pd.isna(value) or not math.isfinite(value) or value <= 0 or date.year < 2015:
            continue
        if not calendar.is_session(date):
            continue
        close = calendar.session_close(date).to_pydatetime()
        if series == "VIX":
            close += timedelta(minutes=15)
        if close > now:
            continue
        output.append({"date": date.date().isoformat(), "value": float(value)})
    if len(output) < 21 or len({row["date"] for row in output}) != len(output):
        raise ValueError("Insufficient or duplicate reference observations")
    return sorted(output, key=lambda row: row["date"])


def _latest_factors(series, rows):
    values = pd.Series([row["value"] for row in rows], dtype=float)
    changes = values.pct_change()
    if series == "VIX":
        deviation = float(values.iloc[-20:].std())
        result = {
            "global_vix_level": float(values.iloc[-1]),
            "global_vix_change_1d": float(values.iloc[-1] - values.iloc[-2]),
        }
        if deviation > 0:
            result["global_vix_zscore_20d"] = float((values.iloc[-1] - values.iloc[-20:].mean()) / deviation)
        return result
    prefix = "global_" + series.lower() + "_"
    return {
        prefix + "return_1d": float(changes.iloc[-1]),
        prefix + "momentum_5d": float(values.iloc[-1] / values.iloc[-6] - 1),
        prefix + "momentum_20d": float(values.iloc[-1] / values.iloc[-21] - 1),
        prefix + "volatility_20d": float(changes.iloc[-20:].std() * math.sqrt(252)),
    }


def sync_references(*, fetcher=None, now=None):
    fixed_time = now is not None
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Reference collection time requires a timezone")
    now = now.astimezone(timezone.utc)
    collected = now.isoformat()
    store = _store()
    results = []
    for series, url in REFERENCE_SOURCES.items():
        if fetcher:
            content = fetcher(series)
        else:
            response = requests.get(url, timeout=(5, 20))
            response.raise_for_status()
            if len(response.content) > 8_000_000:
                raise ValueError("Reference response exceeds size limit")
            content = response.content
        rows = parse_reference_csv(series, content, now=now)
        collected = (now if fixed_time else datetime.now(timezone.utc)).isoformat()
        metadata = {
            "source_url": url,
            "vintage_coverage": "latest_provider_revision_only",
            "availability_basis": "observed_at_collection",
            "timezone": "America/New_York",
            "parser_version": "global-reference/1.0",
            "response_sha256": hashlib.sha256(content).hexdigest(),
        }
        revisions = []
        inserted = 0
        with store._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            latest = {
                row["session_date"]: row
                for row in connection.execute(
                    """SELECT * FROM (SELECT *,ROW_NUMBER() OVER(
                PARTITION BY session_date ORDER BY available_at DESC,revision_id DESC) AS rank
                FROM reference_prices WHERE series_id=?) WHERE rank=1""",
                    (series,),
                )
            }
            for row in rows:
                previous = latest.get(row["date"])
                if previous and previous["value"] == row["value"]:
                    revisions.append(previous["revision_id"])
                    continue
                identity = {"series": series, **row, "source": url}
                if previous:
                    identity.update(previous_revision=previous["revision_id"], observed_at=collected)
                revision = _hash(identity)
                revisions.append(revision)
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO reference_prices VALUES (?,?,?,?,?,?,?)",
                    (series, row["date"], row["value"], revision, collected, url, json.dumps(metadata)),
                )
                inserted += cursor.rowcount
            for field, value in _latest_factors(series, rows).items():
                identity = {
                    "factor_id": field,
                    "value": value,
                    "session_date": rows[-1]["date"],
                    "inputs": revisions[-21:],
                    "version": "global-reference/1.0",
                }
                revision = _hash(identity)
                provenance = {
                    **metadata,
                    "inputs_hash": _hash(revisions[-21:]),
                    "factor_version": "global-reference/1.0",
                }
                connection.execute(
                    "INSERT OR IGNORE INTO reference_factors VALUES (?,?,?,?,?,?)",
                    (field, rows[-1]["date"], value, collected, revision, json.dumps(provenance)),
                )
        results.append(
            {
                "series_id": series,
                "observations": len(rows),
                "inserted": inserted,
                "first_date": rows[0]["date"],
                "last_date": rows[-1]["date"],
                **metadata,
            }
        )
    return {"series": results, "available_at": collected, "status": "complete", "historical_pit_coverage": "partial"}


def reference_timeline(store=None, *, known_at=None, latest_only=False):
    store = store or _store()
    known_at = known_at or datetime.now(timezone.utc)
    if known_at.tzinfo is None:
        raise ValueError("Reference query time requires a timezone")
    known_at = known_at.astimezone(timezone.utc)
    with store._connect() as connection:
        exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='reference_factors'").fetchone()
        if not exists:
            return []
        if latest_only:
            rows = connection.execute(
                """SELECT factor_id,session_date,value,available_at,revision_id,metadata_json FROM (
                SELECT *,ROW_NUMBER() OVER(PARTITION BY factor_id ORDER BY session_date DESC,available_at DESC,revision_id DESC) AS rank
                FROM reference_factors WHERE available_at<=?) WHERE rank=1 ORDER BY factor_id""",
                (known_at.isoformat(),),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM reference_factors WHERE available_at<=? ORDER BY available_at,session_date,revision_id",
                (known_at.isoformat(),),
            ).fetchall()
    return [dict(row) for row in rows]


def reference_factor_value(frame, factor_id):
    cutoff = frame.attrs.get("reference_decision_time")
    if cutoff is None:
        from app.services.fundamental_data import _frame_as_of_times

        cutoff = _frame_as_of_times(frame)[-1]
    cutoff = pd.Timestamp(cutoff)
    cutoff = cutoff.tz_localize("UTC") if cutoff.tzinfo is None else cutoff.tz_convert("UTC")
    candidates = [
        row
        for row in frame.attrs.get("reference_timeline", [])
        if row["factor_id"] == factor_id and pd.Timestamp(row["available_at"]) <= cutoff
    ]
    if not candidates:
        return float("nan")
    latest = max(candidates, key=lambda row: (row["session_date"], row["available_at"], row["revision_id"]))
    return float(latest["value"])


def enrich_reference_frame(frame):
    from app.data_sources.local_cn_stock import LocalCNStockStore

    store = LocalCNStockStore()
    timeline = reference_timeline(store)
    if not timeline:
        return frame
    from app.services.fundamental_data import _frame_as_of_times

    output = frame.copy()
    output.attrs["reference_timeline"] = timeline
    times = _frame_as_of_times(frame)
    for field in REFERENCE_FIELDS:
        relevant = [row for row in timeline if row["factor_id"] == field]
        observations = pd.Series(
            {pd.Timestamp(row["available_at"]).tz_convert("UTC").tz_localize(None): row["value"] for row in relevant},
            dtype=float,
        ).sort_index()
        output[field] = observations.reindex(times, method="ffill").to_numpy() if len(observations) else float("nan")
    return output
