"""Real PostgreSQL checks for compatible immutable PIT revisions."""

import os
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pandas as pd
import pytest

from app.services.fundamental_data import FundamentalDataService
from app.utils import db_postgres as pg


@pytest.fixture
def pit_store(monkeypatch):
    dsn = os.environ.get("QD_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("QD_TEST_POSTGRES_DSN is required")
    import psycopg2
    from psycopg2 import sql
    from psycopg2.pool import ThreadedConnectionPool

    schema = "kcpq_pit_test_" + uuid4().hex
    try:
        admin = psycopg2.connect(dsn)
    except psycopg2.Error:
        pytest.fail("Configured PostgreSQL integration target is unavailable", pytrace=False)
    admin.autocommit = True
    pool = None
    migrations = Path(__file__).resolve().parents[2] / "migrations"
    try:
        with admin.cursor() as cur:
            cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
            cur.execute((migrations / "20260712_fundamental_snapshots.sql").read_text())
            cur.execute("""INSERT INTO qd_fundamental_snapshots
                (market,symbol,period_end,available_at,source,net_income)
                VALUES ('CNStock','000001.SZ','2025-03-31','2025-04-30','legacy',7)""")
            migration = (migrations / "20261115_fundamental_pit_versions.sql").read_text()
            cur.execute(migration)
            cur.execute(migration)
            cur.execute("CREATE TABLE qd_users (id BIGINT PRIMARY KEY)")
            cur.execute("CREATE TABLE qd_universes (id BIGINT PRIMARY KEY)")
            cur.execute("INSERT INTO qd_users VALUES (1)")
            cur.execute("INSERT INTO qd_universes VALUES (1)")
            cur.execute((migrations / "20260913_fundamental_sync.sql").read_text())
            cur.execute((migrations / "20261115_cn_original_filing_archive.sql").read_text())
        pool = ThreadedConnectionPool(1, 3, dsn, options=f"-c search_path={schema}")
        monkeypatch.setattr(pg, "_get_connection_pool", lambda: pool)
        monkeypatch.setattr(pg, "_acquire_conn_with_wait", lambda p: p.getconn())
        FundamentalDataService.ensure_schema.cache_clear()
        service = FundamentalDataService()
        service.ensure_schema()

        def query(statement, params=()):
            with pg.get_pg_connection() as db:
                cur = db.cursor()
                cur.execute(statement, params)
                rows = cur.fetchall() if cur._cursor.description else []
                db.commit()
                cur.close()
                return rows

        yield service, query
    finally:
        FundamentalDataService.ensure_schema.cache_clear()
        if pool is not None:
            pool.closeall()
        with admin.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        admin.close()


def observation(**overrides):
    return {
        "market": "CNStock", "symbol": "600519.SH", "period_end": "2025-03-31",
        "available_at": "2025-04-30", "available_time": "2025-04-30T10:00:00+08:00",
        "announced_at": "2025-04-29T18:00:00+08:00", "source": "verified_csv",
        "net_income": 20, "shares_outstanding": 10, "shareholder_equity": 100,
        **overrides,
    }


def test_migration_preserves_legacy_rows_and_append_only_revision_replays(pit_store):
    service, query = pit_store
    legacy = query("SELECT net_income, revision_id, available_time FROM qd_fundamental_snapshots WHERE source='legacy'")[0]
    assert legacy["net_income"] == 7
    assert legacy["revision_id"] == ""
    assert legacy["available_time"] is None
    service.upsert(observation())
    service.upsert(observation())
    assert query("SELECT COUNT(*) AS count FROM qd_fundamental_snapshots WHERE source='verified_csv'")[0]["count"] == 1
    service.upsert(observation(net_income=25, available_time="2025-05-06T10:00:00+08:00", available_at="2025-05-06"))
    rows = service._load_rows("CNStock", "600519.SH", "2025-05-07")
    assert [row["net_income"] for row in rows] == [20, 25]
    assert len({row["revision_id"] for row in rows}) == 2


def test_intraday_announcement_revision_and_ingestion_cutoffs(pit_store):
    service, query = pit_store
    service.upsert(observation())
    recorded_before = query("SELECT clock_timestamp() AS stamp")[0]["stamp"]
    service.upsert(observation(net_income=30, available_time="2025-04-30T13:00:00+08:00"))
    frame = pd.DataFrame({"close": [10, 10, 10]}, index=pd.to_datetime([
        "2025-04-30T09:30:00+08:00", "2025-04-30T11:00:00+08:00", "2025-04-30T14:00:00+08:00",
    ]))
    current = service.enrich_frame(market="CNStock", symbol="600519.SH", frame=frame)
    assert pd.isna(current.iloc[0]["net_income"])
    assert list(current["net_income"].iloc[1:]) == [20, 30]
    replay = service.enrich_frame(market="CNStock", symbol="600519.SH", frame=frame, known_at=recorded_before)
    assert replay.iloc[-1]["net_income"] == 20
    assert len([row for row in current.attrs["fundamental_provenance"] if "revision_id" in row]) == 2


def test_unknown_availability_is_retained_and_excluded_from_queries(pit_store):
    service, query = pit_store
    service.upsert(observation(availability_status="unknown"))
    assert query("SELECT COUNT(*) AS count FROM qd_fundamental_snapshots WHERE availability_status='unknown'")[0]["count"] == 1
    assert service._load_rows("CNStock", "600519.SH", datetime.now(timezone.utc)) == []


def test_history_coverage_exposes_revision_precision_and_source_quality(pit_store):
    from app.services.fundamental_coverage import member_coverage

    service, query = pit_store
    service.upsert(observation(source="akshare_cn_statements", metadata={
        "availabilitySource": "provider_update_timestamp", "vintageCoverage": "latest_provider_revision_only",
    }))
    rows = member_coverage([{"market": "CNStock", "symbol": "600519.SH"}], ["net_income"], date(2025, 5, 1), source="history")
    assert rows[0]["missing"] == []
    assert rows[0]["vintage_coverage"] == "latest_provider_revision_only"
    assert rows[0]["available_time"] is not None
    assert rows[0]["revision_id"]


def test_cn_history_uses_durable_jobs_and_incremental_source_coverage(pit_store, monkeypatch):
    from app.data_sources import cn_fundamental_history as provider
    from app.services import fundamental_sync as sync

    service, query = pit_store
    monkeypatch.setattr(sync, "members_for", lambda *args: [{"market": "CNStock", "symbol": "600519.SH"}])
    monkeypatch.setattr(sync, "get_fundamental_data_service", lambda: service)
    monkeypatch.setattr(provider, "fetch_cn_statement_history", lambda symbol: ({"income": pd.DataFrame([{
        "REPORT_DATE": "2025-03-31", "NOTICE_DATE": "2025-04-29", "UPDATE_DATE": "2025-04-29",
        "PARENT_NETPROFIT": 20,
    }])}, "test"))
    first = sync.start_job(1, 1, mode="history", fields=["net_income"], incremental=False)
    duplicate = sync.start_job(1, 1, mode="history", fields=["net_income"], incremental=False)
    assert first["started"]
    assert not duplicate["started"]
    assert duplicate["job_id"] == first["job_id"]
    assert sync.run_one()
    job = sync.status_for(1, 1)["job"]
    assert job["status"] == "complete"
    assert job["items"][0]["status"] == "success"
    assert job["items"][0]["attempts"] == 1
    sync.set_schedule(1, 1, True, "history", ["net_income"])
    sync.start_job(1, 1, mode="history", fields=["net_income"], incremental=True)
    newest = sync.status_for(1, 1)["job"]
    assert newest["status"] == "complete"
    assert newest["skipped_count"] == 1


def test_normal_daily_frame_exposes_midday_report_at_close_and_keeps_open_phase_safe(pit_store, monkeypatch, tmp_path):
    from app.data_sources.local_cn_stock import LocalCNStockStore
    from app.services.strategy_v2 import market_data
    from app.services.strategy_v2.data import MultiAssetDataPortal

    service, query = pit_store
    for period, day, clock, income in [
        ("2025-06-30", "2025-11-12", "10:00", 10),
        ("2025-09-30", "2025-11-14", "10:00", 20),
        ("2025-09-30", "2025-11-14", "15:30", 30),
    ]:
        service.upsert(observation(period_end=period, available_at=day,
                                   available_time=f"{day}T{clock}:00+08:00", announced_at=None, net_income=income))
    store = LocalCNStockStore(tmp_path / "pit-clock.db")
    store.write_bars([
        {"day": day, "open": 10, "high": 11, "low": 9, "close": 10.5,
         "volume": 100, "amount": 1000, "previous_close": 10}
        for day in ("2025-11-13", "2025-11-14")
    ], symbol="600519.SH", source="synthetic-pit-clock")
    monkeypatch.setattr(market_data, "_cache", SimpleNamespace(get=lambda *args: None, put=lambda *args: None))
    monkeypatch.setattr(market_data.DataSourceFactory, "get_kline", lambda **kwargs: store.get_kline(
        kwargs["symbol"], kwargs["timeframe"], limit=0, before_time=kwargs.get("before_time"),
        after_time=kwargs.get("after_time"), adjust="",
    ))
    frame = market_data._load_strategy_frame_uncached(
        "CNStock", "600519.SH", "1d", datetime(2025, 11, 13), datetime(2025, 11, 14, 23, 59),
    )
    enriched = service.enrich_frame(market="CNStock", symbol="600519.SH", frame=frame)
    portal = MultiAssetDataPortal({"CNStock:600519.SH": enriched}, driving_frequency="1d")
    portal.set_clock(frame.index[-1], include_current=False)
    assert portal.visible_frame("CNStock:600519.SH", count=1).iloc[-1]["net_income"] == 10
    portal.set_clock(frame.index[-1], include_current=True)
    assert portal.visible_frame("CNStock:600519.SH", count=1).iloc[-1]["net_income"] == 20


def test_original_archive_normal_jobs_resume_and_expose_immutable_source_coverage(pit_store, monkeypatch, tmp_path):
    import hashlib
    from app.data_sources import cn_public_filings, cn_filing_facts
    from app.services import fundamental_sync as sync
    from app.services.cn_fundamental_archive import CNFundamentalArchive
    from app.services.fundamental_coverage import coverage_for

    service, query = pit_store
    monkeypatch.setenv('KCPQ_FILING_ARCHIVE_DIR', str(tmp_path / 'originals'))
    monkeypatch.setenv('KCPQ_CN_DATA_DB', str(tmp_path / 'prices.db'))
    monkeypatch.setattr(sync, 'members_for', lambda *args: [{'market': 'CNStock', 'symbol': '600519.SH'}])
    import app.services.fundamental_coverage as coverage_module
    monkeypatch.setattr(coverage_module, 'members_for', sync.members_for)
    filings = [{
        'announcement_id': str(index), 'symbol': '600519.SH', 'title': f'Original report {index}',
        'announced_date': day, 'source': 'cninfo_original_filings', 'document_type': 'quarterly',
        'url': f'https://www.cninfo.com.cn/disclosure/{index}',
        'document_url': f'https://static.cninfo.com.cn/{index}.PDF',
    } for index, day in enumerate(['2025-04-30', '2025-08-30', '2025-10-30', '2026-04-30'], 1)]

    def listing(symbol, **kwargs):
        assert kwargs['limit'] == 100
        return filings

    monkeypatch.setattr(cn_public_filings, 'fetch_public_filings', listing)
    monkeypatch.setattr(cn_public_filings, 'fetch_share_history', lambda *args, **kwargs: [])

    def download(filing):
        content = b'%PDF-1.7 fixture ' + filing['announcement_id'].encode()
        return {'content': content, 'document_url': f"https://www.moutaichina.com/fixture/{filing['announcement_id']}.pdf",
                'sha256': hashlib.sha256(content).hexdigest(), 'historical_content_verified': False,
                'collected_at': f"2026-11-14T18:20:0{filing['announcement_id']}Z"}

    def parse(content, **kwargs):
        number = int(kwargs['announcement_id'])
        periods = ['2025-03-31', '2025-06-30', '2025-09-30', '2025-12-31']
        return {'symbol': '600519.SH', 'announcement_id': str(number), 'period_end': periods[number - 1],
                'frequency': 'annual' if number == 4 else 'quarterly', 'parser_version': cn_filing_facts.PARSER_VERSION,
                'source_sha256': hashlib.sha256(content).hexdigest(),
                'values': {'revenue': number * 100, 'net_income': number * 10, 'parent_equity': 200,
                           'operating_cash_flow': number * 30, 'capex_cash_flow': number * 5,
                           'shares_total': 100 if number == 4 else None},
                'missing_fields': ['total_debt'], 'field_evidence': {}}

    monkeypatch.setattr(cn_public_filings, 'download_public_document', download)
    monkeypatch.setattr(cn_filing_facts, 'parse_original_filing', parse)
    options = {'start_date': '2025-01-01', 'end_date': '2026-11-15', 'document_limit': 2}
    first = sync.start_job(1, 1, 'archive', ['net_income_ttm'], incremental=False, archive_options=options)
    assert sync.run_one()
    state = sync.status_for(1, 1)
    assert state['job']['status'] == 'complete'
    assert state['job']['items'][0]['result_json']['coverage']['cached_documents'] == 2
    assert state['job']['items'][0]['result_json']['coverage']['remaining_documents'] == 2
    sync.start_job(1, 1, 'archive', ['net_income_ttm'], incremental=True, archive_options=options)
    assert sync.run_one()
    archived = CNFundamentalArchive.coverage('600519.SH', options)
    assert archived['cached_documents'] == archived['announcements'] == 4
    assert archived['remaining_documents'] == archived['failed_documents'] == 0
    assert archived['shares']['unit_verified_records'] == 1
    doc, path = CNFundamentalArchive().read_document(archived['items'][0]['document_id'])
    assert hashlib.sha256(path.read_bytes()).hexdigest() == doc['content_hash']
    assert doc['availability_status'] == 'observed_original_copy'
    assert doc['available_time'].year == 2026
    assert service._load_rows('CNStock', '600519.SH', '2025-12-31') == []
    source = service.latest_for_analysis(market='CNStock', symbol='600519.SH')
    assert source['payload']['roe'] == pytest.approx(20)
    coverage = coverage_for(1, 1, ['net_income_ttm'], as_of='2026-11-15', mode='archive', archive_options=options)
    assert coverage['archive_summary']['cached_documents'] == 4
    assert coverage['items'][0]['source'] == 'cninfo_original_filings'
    sync.set_schedule(1, 1, True, 'archive', ['net_income_ttm'], archive_options=options)
    assert sync.status_for(1, 1)['schedule']['options_json']['document_limit'] == 2


def test_share_archive_retains_unknown_unit_corrections_and_asof_cutoffs(pit_store):
    from app.services.cn_fundamental_archive import CNFundamentalArchive
    service, query = pit_store
    archive = CNFundamentalArchive()
    base = {'effective_date': '2025-03-31', 'announced_date': '2025-04-30', 'source': 'cninfo_share_change',
            'source_record_id': 'same-source-record', 'total_shares': None, 'raw_total_shares': 100,
            'raw_unit': 'provider_unspecified', 'raw_metadata': {'F003N': 100}}
    first = archive.record_shares('600519.SH', base)
    replay = archive.record_shares('600519.SH', base)
    corrected = archive.record_shares('600519.SH', dict(base, raw_total_shares=101, raw_metadata={'F003N': 101}))
    assert first['id'] == replay['id']
    assert corrected['id'] != first['id']
    assert corrected['availability_status'] == 'observed_correction'
    assert archive.shares_as_of('600519.SH', '2026-11-15T00:00:00Z') is None
    verified = archive.record_shares('600519.SH', {'effective_date': '2025-12-31',
        'announced_date': '2026-04-30', 'announced_at': '2026-04-30T10:00:00+08:00',
        'total_shares': 1000, 'source': 'cninfo_original_filings', 'source_record_id': 'verified-original',
        'metadata': {'content_hash': 'verified-file', 'evidence': {'unit': 'shares', 'page': 47}}})
    assert archive.shares_as_of('600519.SH', '2026-04-30T01:00:00Z') is None
    assert archive.shares_as_of('600519.SH', '2026-04-30T03:00:00Z')['total_shares'] == 1000
