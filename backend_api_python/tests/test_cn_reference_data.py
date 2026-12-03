"""Observed-time availability, immutable revisions and reference snapshot replay."""

from datetime import datetime, timezone, timedelta
import json
import math

import pandas as pd
import pytest

from app.services.cn_reference_data import (
    REFERENCE_FIELDS,
    parse_reference_csv,
    sync_references,
    reference_timeline,
    reference_factor_value,
    enrich_reference_frame,
)
from app.services.cn_data_profiles import profile_path, data_profile
from app.data_sources.local_cn_stock import LocalCNStockStore
from app.services.strategy_v2.snapshot import MarketDataSnapshotStore


def fixture_csv(series, bump=0):
    import exchange_calendars as calendars

    dates = calendars.get_calendar("XNYS").sessions_in_range("2026-09-01", "2026-11-06")
    values = [20 + i / 10 for i in range(len(dates))]
    if series == "SP500":
        values[-1] += bump
    if series == "VIX":
        frame = pd.DataFrame({"DATE": [d.strftime("%m/%d/%Y") for d in dates], "CLOSE": values})
    else:
        frame = pd.DataFrame({"observation_date": [d.date().isoformat() for d in dates], series: values})
    return frame.to_csv(index=False).encode()


def test_observed_time_replay_revision_and_opening_decision(tmp_path, monkeypatch):
    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(tmp_path / "references.db"))
    collected = datetime(2026, 11, 13, 23, tzinfo=timezone.utc)
    sync_references(fetcher=fixture_csv, now=collected)
    first = reference_timeline(known_at=collected)
    assert len(first) == len(REFERENCE_FIELDS)
    assert all(row["available_at"] == collected.isoformat() for row in first)
    sync_references(fetcher=fixture_csv, now=collected + timedelta(minutes=5))
    assert reference_timeline(known_at=collected + timedelta(minutes=5)) == first
    frame = pd.DataFrame({"close": [10]}, index=pd.to_datetime(["2026-11-13T07:00:00Z"]))
    frame.attrs["reference_timeline"] = first
    field = "global_sp500_return_1d"
    assert math.isnan(reference_factor_value(frame, field))
    frame.attrs["reference_decision_time"] = "2026-11-16T09:30:00+08:00"
    old = reference_factor_value(frame, field)
    assert math.isfinite(old)
    sync_references(fetcher=lambda series: fixture_csv(series, bump=1), now=collected + timedelta(hours=1))
    assert reference_timeline(known_at=collected) == first
    frame.attrs["reference_timeline"] = reference_timeline(known_at=collected + timedelta(hours=1))
    assert reference_factor_value(frame, field) != old


def test_reference_snapshot_preserves_timeline_and_hash(tmp_path, monkeypatch):
    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(tmp_path / "references.db"))
    sync_references(fetcher=fixture_csv, now=datetime(2026, 11, 13, 23, tzinfo=timezone.utc))
    with data_profile("production"):
        frame = enrich_reference_frame(
            pd.DataFrame(
                {"open": [10], "high": [10], "low": [10], "close": [10], "volume": [0]},
                index=pd.to_datetime(["2026-11-13T07:00:00Z"]),
            )
        )
    store = MarketDataSnapshotStore(tmp_path / "snapshots")
    saved = store.save(frame)
    assert saved["snapshotFormat"] == "strategy-v2-reference-market-json-gzip-v4"
    restored = store.load(saved["snapshotId"])
    assert restored.attrs["reference_timeline"] == frame.attrs["reference_timeline"]
    assert pd.isna(restored["global_sp500_return_1d"].iloc[-1])
    restored.attrs["reference_timeline"][0]["value"] += 1
    assert store.save(restored)["snapshotId"] != saved["snapshotId"]


def test_reference_csv_rejects_wrong_schema():
    with pytest.raises(ValueError, match="schema"):
        parse_reference_csv("SP500", b"date,price\n2026-11-13,10\n")


def test_reference_query_normalizes_offset_and_early_us_close(tmp_path, monkeypatch):
    import exchange_calendars as calendars

    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(tmp_path / "offset.db"))
    captured = datetime(2026, 11, 13, 23, tzinfo=timezone.utc)
    sync_references(fetcher=fixture_csv, now=captured)
    same_instant = captured.astimezone(timezone(timedelta(hours=8)))
    assert reference_timeline(known_at=same_instant) == reference_timeline(known_at=captured)
    assert reference_timeline(known_at=captured - timedelta(microseconds=1)) == []
    days = calendars.get_calendar("XNYS").sessions_in_range("2026-10-01", "2026-11-27")
    values = list(range(100, 100 + len(days)))
    csv = (
        pd.DataFrame({"observation_date": [day.date().isoformat() for day in days], "SP500": values})
        .to_csv(index=False)
        .encode()
    )
    assert (
        parse_reference_csv("SP500", csv, now=datetime(2026, 11, 27, 17, 59, tzinfo=timezone.utc))[-1]["date"]
        == "2026-11-25"
    )
    assert (
        parse_reference_csv("SP500", csv, now=datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc))[-1]["date"]
        == "2026-11-27"
    )


def test_provider_value_reversion_is_a_new_observed_revision(tmp_path, monkeypatch):
    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(tmp_path / "reversion.db"))
    first_time = datetime(2026, 11, 13, 23, tzinfo=timezone.utc)
    sync_references(fetcher=fixture_csv, now=first_time)
    initial = reference_timeline(known_at=first_time, latest_only=True)
    sync_references(fetcher=lambda series: fixture_csv(series, bump=1), now=first_time + timedelta(hours=1))
    revised = reference_timeline(known_at=first_time + timedelta(hours=1), latest_only=True)
    sync_references(fetcher=fixture_csv, now=first_time + timedelta(hours=2))
    reverted = reference_timeline(known_at=first_time + timedelta(hours=2), latest_only=True)
    field = "global_sp500_return_1d"
    value = lambda rows: next(row for row in rows if row["factor_id"] == field)
    assert value(initial)["value"] != value(revised)["value"]
    assert value(reverted)["value"] == value(initial)["value"]
    assert value(reverted)["revision_id"] != value(initial)["revision_id"]
    assert value(reverted)["available_at"] == (first_time + timedelta(hours=2)).isoformat()
    assert reference_timeline(known_at=first_time, latest_only=True) == initial
