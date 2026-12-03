"""Regressions for timestamped CNStock report revisions and as-of panels."""

from datetime import datetime, timezone

import pandas as pd
import pytest

from app.data_sources.cn_fundamental_history import normalize_cn_statement_history
from app.services.fundamental_data import FundamentalDataService, _prepare_observation, _frame_as_of_times


def test_cn_date_only_revision_waits_until_next_session_and_retains_units():
    frames = {
        "income": pd.DataFrame([{
            "REPORT_DATE": "2025-03-31", "NOTICE_DATE": "2025-04-29",
            "UPDATE_DATE": "2025-04-29", "TOTAL_OPERATE_INCOME": 500, "PARENT_NETPROFIT": 50,
        }]),
        "balance": pd.DataFrame([{
            "REPORT_DATE": "2025-03-31", "NOTICE_DATE": "2025-04-29",
            "UPDATE_DATE": "2025-04-29", "TOTAL_PARENT_EQUITY": 300, "TOTAL_SHARES": 10,
            "SHARE_CAPITAL": 100, "TOTAL_DEBT": 20,
        }]),
    }
    result = normalize_cn_statement_history(
        "600519.SH", frames, provider_version="test", collected_at=datetime(2025, 5, 10, tzinfo=timezone.utc),
    )[-1]
    assert pd.Timestamp(result["available_time"]) == pd.Timestamp("2025-04-30T09:30:00+08:00")
    assert result["availability_status"] == "provider_update_next_session"
    assert result["symbol"] == "600519.SH"
    assert result["revenue"] == 500
    assert result["book_value"] == 30
    assert result["shares_outstanding"] == 10
    assert result["debt_to_equity"] == pytest.approx(20 / 300)
    assert result["metadata"]["vintageCoverage"] == "latest_provider_revision_only"


def test_missing_revision_availability_uses_actual_collection_time():
    collected = datetime(2026, 11, 15, 10, tzinfo=timezone.utc)
    frames = {"income": pd.DataFrame([{
        "REPORT_DATE": "2025-03-31", "NOTICE_DATE": "2025-04-29",
        "TOTAL_OPERATE_INCOME": 500, "PARENT_NETPROFIT": 50,
    }])}
    result = normalize_cn_statement_history("000001.SZ", frames, provider_version="test", collected_at=collected)[0]
    assert pd.Timestamp(result["available_time"]) == pd.Timestamp(collected)
    assert result["availability_status"] == "observed_at_sync"


def test_old_reports_use_a_calendar_covering_the_historical_period():
    frames = {"income": pd.DataFrame([{
        "REPORT_DATE": "2000-03-31", "NOTICE_DATE": "2000-04-28",
        "UPDATE_DATE": "2000-04-28", "PARENT_NETPROFIT": 10,
    }])}
    result = normalize_cn_statement_history("600519.SH", frames, provider_version="test")
    assert result[0]["available_at"].year == 2000


def test_cn_ytd_conversion_and_ttm_use_only_available_dependencies():
    reports = [
        ("2024-03-31", "2024-04-29 10:00:00", 100, 10),
        ("2024-12-31", "2025-03-20 10:00:00", 500, 50),
        ("2025-03-31", "2025-04-20 10:00:00", 150, 15),
        ("2025-06-30", "2025-08-20 10:00:00", 350, 35),
        ("2024-12-31", "2025-09-10 10:00:00", 600, 60),
    ]
    frames = {"income": pd.DataFrame([
        {"REPORT_DATE": period, "NOTICE_DATE": available, "UPDATE_DATE": available,
         "TOTAL_OPERATE_INCOME": revenue, "PARENT_NETPROFIT": income}
        for period, available, revenue, income in reports
    ])}
    result = normalize_cn_statement_history(
        "600519.SH", frames, provider_version="test", collected_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    assert result[2]["net_income_ttm"] == 55
    assert result[2]["revenue_growth"] == pytest.approx(0.5)
    assert result[3]["revenue"] == 200
    assert result[3]["net_income"] == 20
    assert result[3]["net_income_ttm"] is None
    assert result[-1]["period_end"].isoformat() == "2025-06-30"
    assert result[-1]["available_time"].startswith("2025-09-10")


def test_paid_in_currency_capital_does_not_become_share_quantity():
    frames = {"balance": pd.DataFrame([{
        "REPORT_DATE": "2025-03-31", "UPDATE_DATE": "2025-04-29",
        "SHARE_CAPITAL": 1000, "TOTAL_PARENT_EQUITY": 5000,
    }])}
    result = normalize_cn_statement_history(
        "600519.SH", frames, provider_version="test", collected_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )[-1]
    assert result["shares_outstanding"] is None
    assert result["book_value"] is None
    assert "shares_outstanding" in result["metadata"]["missingFields"]


def test_timestamped_cn_observation_cannot_enter_an_earlier_intraday_bar(monkeypatch):
    service = FundamentalDataService()
    monkeypatch.setattr(service, "_load_rows", lambda *args: [{
        "period_end": "2025-03-31", "available_at": "2025-04-30",
        "available_time": "2025-04-30T11:00:00+08:00", "net_income": 30,
        "shares_outstanding": 10, "shareholder_equity": 200, "net_income_ttm": 100,
    }])
    frame = pd.DataFrame({"close": [10, 10]}, index=pd.to_datetime([
        "2025-04-30T10:00:00+08:00", "2025-04-30T11:00:00+08:00",
    ]))
    result = service.enrich_frame(market="CNStock", symbol="600519.SH", frame=frame)
    assert pd.isna(result.iloc[0]["net_income"])
    assert result.iloc[1]["net_income"] == 30
    assert result.iloc[1]["market_cap"] == 100
    assert result.iloc[1]["pb_ratio"] == 0.5


def test_old_report_revision_preserves_newest_visible_report(monkeypatch):
    service = FundamentalDataService()
    monkeypatch.setattr(service, "_load_rows", lambda *args: [
        {"period_end": "2025-03-31", "available_at": "2025-04-30", "net_income": 10},
        {"period_end": "2025-06-30", "available_at": "2025-08-30", "net_income": 30},
        {"period_end": "2025-03-31", "available_at": "2025-09-30", "net_income": 11},
    ])
    frame = pd.DataFrame({"close": [10]}, index=pd.to_datetime(["2025-10-01"]))
    assert service.enrich_frame(market="CNStock", symbol="600519.SH", frame=frame).iloc[0]["net_income"] == 30


def test_revision_identity_is_stable_across_collection_replays():
    payload = {"market": "CNStock", "symbol": "600519.SH", "period_end": "2025-03-31",
               "available_at": "2025-04-30", "available_time": "2025-04-30T01:30:00Z", "net_income": 10}
    first = _prepare_observation(payload)
    replay = _prepare_observation(dict(payload, collected_at="2026-01-01", source_version="new-provider"))
    revised = _prepare_observation(dict(payload, net_income=12))
    assert first["revision_id"] == replay["revision_id"]
    assert first["revision_id"] != revised["revision_id"]


@pytest.mark.parametrize("field", ["available_time", "announced_at", "collected_at"])
def test_invalid_precision_metadata_is_rejected(field):
    payload = {"market": "CNStock", "symbol": "600519.SH", "period_end": "2025-03-31",
               "available_at": "2025-04-30", field: "invalid-time"}
    with pytest.raises(ValueError, match="AvailabilityInvalid"):
        _prepare_observation(payload)


@pytest.mark.parametrize("overrides", [
    {"available_time": "2025-01-01T00:00:00Z"},
    {"announced_at": "2025-09-01T10:00:00+08:00"},
    {"available_time": "2025-08-30T01:30:00Z", "announced_at": "2025-08-30T10:00:00+08:00"},
])
def test_dates_timestamps_and_announcements_cannot_disagree(overrides):
    payload = {"market": "CNStock", "symbol": "600519.SH", "period_end": "2025-06-30",
               "available_at": "2025-08-30", **overrides}
    with pytest.raises(ValueError, match="AvailabilityInvalid"):
        _prepare_observation(payload)


def test_date_only_available_record_respects_known_announcement_time():
    payload = _prepare_observation({
        "market": "CNStock", "symbol": "600519.SH", "period_end": "2025-03-31",
        "available_at": "2025-04-30", "announced_at": "2025-04-30T18:00:00+08:00",
    })
    assert payload["available_time"] == datetime(2025, 4, 30, 10, tzinfo=timezone.utc)
    assert payload["availability_status"] == "timestamp"


@pytest.mark.parametrize("metadata", [
    {"available_at": "2025-11-14T15:00:00+08:00"},
    {"closed_at": int(pd.Timestamp("2025-11-14T15:00:00+08:00").timestamp())},
])
def test_completed_bar_enrichment_uses_explicit_availability(metadata, monkeypatch):
    service = FundamentalDataService()
    horizons = []

    def load(market, symbol, end):
        horizons.append(pd.Timestamp(end))
        return [{"period_end": "2025-09-30", "available_at": "2025-11-14",
                 "available_time": "2025-11-14T10:00:00+08:00", "net_income": 20}]

    monkeypatch.setattr(service, "_load_rows", load)
    frame = pd.DataFrame({"close": [10], **{key: [value] for key, value in metadata.items()}},
                         index=pd.to_datetime(["2025-11-14T09:30:00+08:00"]))
    result = service.enrich_frame(market="CNStock", symbol="600519.SH", frame=frame)
    assert result.iloc[0]["net_income"] == 20
    assert horizons == [pd.Timestamp("2025-11-14T07:00:00")]
    assert result.index.equals(frame.index)


@pytest.mark.parametrize("value", ["invalid-time", "2025-11-13T15:00:00+08:00", "2099-11-14T15:00:00+08:00", pd.NA, float("inf")])
def test_invalid_or_future_bar_availability_keeps_legacy_label_cutoff(value):
    frame = pd.DataFrame({"close": [10], "available_at": [value]},
                         index=pd.to_datetime(["2025-11-14T09:30:00+08:00"]))
    assert _frame_as_of_times(frame)[0] == pd.Timestamp("2025-11-14T01:30:00")


def test_unknown_availability_can_be_recorded_but_is_excluded_from_panels(monkeypatch):
    row = _prepare_observation({"market": "CNStock", "symbol": "600519.SH",
                                "period_end": "2025-03-31", "availability_status": "unknown", "net_income": 10})
    assert row["availability_status"] == "unknown"
    service = FundamentalDataService()
    monkeypatch.setattr(service, "_load_rows", lambda *args: [row])
    frame = pd.DataFrame({"close": [10]}, index=pd.to_datetime(["2026-11-15"]))
    assert "net_income" not in service.enrich_frame(market="CNStock", symbol="600519.SH", frame=frame)


def test_cn_history_runs_through_normal_sync_entry(monkeypatch):
    from app.data_sources import cn_fundamental_history as provider
    monkeypatch.setattr(provider, "fetch_cn_statement_history", lambda symbol: ({"income": pd.DataFrame([{
        "REPORT_DATE": "2025-03-31", "UPDATE_DATE": "2025-04-29", "PARENT_NETPROFIT": 20,
    }])}, "test"))
    stored = []
    service = FundamentalDataService()
    monkeypatch.setattr(service, "upsert", stored.append)
    result = service.sync_history(market="CNStock", symbol="600519.SH")
    assert result["observations"] == len(stored) == 1
    assert stored[0]["net_income"] == 20
