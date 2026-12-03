"""Opt-in real PostgreSQL regression for durable market-import ownership and replay."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import inspect
import os
from pathlib import Path
import uuid

import pandas as pd
import pytest

from app.services import cn_market_import_jobs as jobs
from app.services.cn_market_import import import_symbol


def test_runtime_claim_priority_escapes_pyformat_like_pattern():
    source = inspect.getsource(jobs.run_one)
    assert "j.idempotency_key LIKE 'runtime:%%'" in source


@pytest.fixture
def isolated_import_db(monkeypatch, tmp_path):
    dsn = os.getenv("QD_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("QD_TEST_POSTGRES_DSN is required for isolated PostgreSQL tests")
    import psycopg2
    from psycopg2 import sql
    from psycopg2.extras import RealDictCursor

    schema = "cn_import_test_" + uuid.uuid4().hex
    try:
        admin = psycopg2.connect(dsn)
    except psycopg2.OperationalError:
        raise RuntimeError("Test PostgreSQL is unavailable") from None
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        cur.execute("CREATE TABLE qd_users(id BIGINT PRIMARY KEY)")
        cur.execute("INSERT INTO qd_users(id) VALUES(1),(2)")
        cur.execute((Path(__file__).parents[1] / "migrations/20261115_cn_market_import_jobs.sql").read_text())
        cur.execute((Path(__file__).parents[1] / "migrations/20261115_cn_import_generations.sql").read_text())

    @contextmanager
    def connection():
        try:
            native = psycopg2.connect(dsn, cursor_factory=RealDictCursor)
        except psycopg2.OperationalError:
            raise RuntimeError("Test PostgreSQL is unavailable") from None
        try:
            with native.cursor() as cur:
                cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
            yield native
        finally:
            native.rollback()
            native.close()

    monkeypatch.setattr(jobs, "get_db_connection", connection)
    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(tmp_path / "import.db"))
    try:
        yield connection
    finally:
        with admin.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        admin.close()


def test_postgres_concurrent_start_worker_replay_and_tenant_scope(isolated_import_db, monkeypatch):
    request = {
        "symbols": ["600000.SH", "000001.SZ"],
        "timeframe": "1d",
        "start_date": "2025-11-03",
        "end_date": "2025-11-03",
    }
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: jobs.start_job(1, request, "same-request"), range(4)))
    assert len({row["job_id"] for row in results}) == 1
    job_id = results[0]["job_id"]
    with pytest.raises(ValueError, match="different import"):
        jobs.start_job(1, {**request, "symbols": ["600519.SH"]}, "same-request")
    with pytest.raises(ValueError, match="not found"):
        jobs.status_for(2, job_id)
    calls = []

    def imported(store, **kwargs):
        calls.append(kwargs["symbol"])
        return import_symbol(
            store,
            **kwargs,
            fetcher=lambda *args: pd.DataFrame(
                [
                    {
                        "日期": "2025-11-03",
                        "开盘": 10,
                        "收盘": 10,
                        "最高": 11,
                        "最低": 9,
                        "成交量": 1,
                        "成交额": 1000,
                        "涨跌额": 0,
                    }
                ]
            ),
        )

    monkeypatch.setattr(jobs, "import_symbol", imported)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(pool.map(lambda _: jobs.run_one(), range(2)))
    assert jobs.run_one() is False
    result = jobs.status_for(1, job_id)
    assert result["status"] == "complete"
    assert len(calls) == 2
    assert all(item["attempts"] == 1 for item in result["items"])
    assert jobs.start_job(1, request, "same-request")["job_id"] == job_id


def test_postgres_expired_lease_and_failed_only_retry(isolated_import_db, monkeypatch):
    request = {
        "symbols": ["600000.SH"],
        "timeframe": "1d",
        "start_date": "2025-11-03",
        "end_date": "2025-11-03",
    }
    job_id = jobs.start_job(1, request, "interrupted")["job_id"]
    jobs.query(
        """UPDATE qd_cn_market_import_items SET status='running',attempts=2,claim_token='old',
        lease_until=NOW()-INTERVAL '1 minute' WHERE job_id=%s""",
        (job_id,),
    )
    monkeypatch.setattr(
        jobs,
        "import_symbol",
        lambda *args, **kwargs: {"status": "failed", "error": "test-provider-failure"},
    )
    assert jobs.run_one() is True
    assert jobs.status_for(1, job_id)["status"] == "failed"
    jobs.retry_failed(1, job_id)
    monkeypatch.setattr(
        jobs,
        "import_symbol",
        lambda *args, **kwargs: {"status": "complete", "inserted": 1},
    )
    assert jobs.run_one() is True
    assert jobs.status_for(1, job_id)["status"] == "complete"


def test_retry_rolls_back_item_reset_if_parent_requeue_fails(isolated_import_db):
    request = {
        "symbols": ["600000.SH"],
        "timeframe": "1d",
        "start_date": "2025-11-03",
        "end_date": "2025-11-03",
    }
    job_id = jobs.start_job(1, request, "atomic-retry")["job_id"]
    jobs.query(
        "UPDATE qd_cn_market_import_items SET status='failed',attempts=3 WHERE job_id=%s",
        (job_id,),
    )
    jobs.query("UPDATE qd_cn_market_import_jobs SET status='failed' WHERE id=%s", (job_id,))
    jobs.query("""CREATE FUNCTION reject_parent_requeue() RETURNS trigger AS $$
        BEGIN
            IF NEW.status='queued' THEN
                RAISE EXCEPTION 'test parent requeue failure';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql""")
    jobs.query(
        """CREATE TRIGGER block_requeue BEFORE UPDATE OF status ON qd_cn_market_import_jobs
        FOR EACH ROW EXECUTE FUNCTION reject_parent_requeue()"""
    )
    with pytest.raises(Exception, match="test parent requeue failure"):
        jobs.retry_failed(1, job_id)
    result = jobs.status_for(1, job_id)
    assert result["status"] == "failed"
    assert result["items"][0]["status"] == "failed"
    assert result["items"][0]["attempts"] == 3
    jobs.query("DROP TRIGGER block_requeue ON qd_cn_market_import_jobs")
    jobs.retry_failed(1, job_id)
    result = jobs.status_for(1, job_id)
    assert result["status"] == "queued"
    assert result["items"][0]["status"] == "pending"
    assert result["items"][0]["attempts"] == 0


@pytest.mark.parametrize("failure_stage", ["store_initialization", "import_execution"])
def test_unexpected_import_errors_release_claim_and_use_normal_retry(isolated_import_db, monkeypatch, failure_stage):
    request = {
        "symbols": ["600000.SH"],
        "timeframe": "1d",
        "start_date": "2025-11-03",
        "end_date": "2025-11-03",
    }
    job_id = jobs.start_job(1, request, "unexpected-error")["job_id"]

    def fail(*args, **kwargs):
        raise IsADirectoryError("private path and credential must stay out of reports")

    monkeypatch.setattr(
        jobs,
        ("LocalCNStockStore" if failure_stage == "store_initialization" else "import_symbol"),
        fail,
    )
    for attempt in range(1, 4):
        assert jobs.run_one() is True
        item = jobs.query("SELECT * FROM qd_cn_market_import_items WHERE job_id=%s", (job_id,))
        assert item["attempts"] == attempt
        assert item["status"] == ("failed" if attempt == 3 else "pending")
        assert item["claim_token"] is None
        assert item["lease_until"] is None
        assert item["report_json"] == {
            "status": "failed",
            "symbol": "600000.SH",
            "error": "cnMarketImport.unexpectedError",
            "error_type": "IsADirectoryError",
        }
        assert "credential" not in str(item["report_json"])
        jobs.query(
            "UPDATE qd_cn_market_import_items SET retry_at=NOW() WHERE job_id=%s",
            (job_id,),
        )
    assert jobs.status_for(1, job_id)["status"] == "failed"


def test_whole_universe_expands_durably_and_reports_paginated_progress(isolated_import_db, monkeypatch):
    from app.services import cn_mainboard

    symbols = ["600000.SH", "000001.SZ", "600519.SH"]
    monkeypatch.setattr(
        cn_mainboard, "refresh_catalog", lambda: {"symbols": symbols, "snapshot_id": "fixture", "symbol_count": 3}
    )
    monkeypatch.setattr(
        jobs, "import_symbol", lambda store, **kwargs: {"status": "complete", "symbol": kwargs["symbol"], "inserted": 3}
    )
    job = jobs.start_job(
        1, {"universe_scope": "cn_mainboard", "start_date": "2015-01-01", "end_date": "2026-11-13"}, "whole-mainboard"
    )
    assert jobs.run_one()
    receipt = jobs.status_for(1, job["job_id"], page_size=2)
    assert receipt["progress"]["total"] == 3 and len(receipt["items"]) == 2
    for _ in symbols:
        assert jobs.run_one()
    receipt = jobs.status_for(1, job["job_id"])
    assert receipt["status"] == "complete"
    assert receipt["progress"]["completed"] == 3 and receipt["progress"]["inserted"] == 9
    assert receipt["request_json"]["universe_snapshot_id"] == "fixture"


def test_legacy_job_preserves_warehouse_after_production_cutover(isolated_import_db, monkeypatch, tmp_path):
    request = {"symbols": ["830799.BJ"], "timeframe": "1d", "start_date": "2025-11-03", "end_date": "2025-11-03"}
    job = jobs.start_job(1, request, "before-cutover")
    monkeypatch.setenv("KCPQ_CN_DATA_PROFILE", "production")
    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(tmp_path / "production.db"))
    paths = []

    def imported(store, **kwargs):
        paths.append(store.db_path)
        return {"status": "complete", "inserted": 1}

    monkeypatch.setattr(jobs, "import_symbol", imported)
    assert jobs.run_one()
    assert paths == [(tmp_path / "import.db").resolve()]
    assert jobs.status_for(1, job["job_id"])["status"] == "complete"


def test_stale_runtime_completion_requeues_after_backoff_and_preserves_counts(isolated_import_db, monkeypatch):
    job = jobs.start_job(
        1,
        {
            "symbols": ["600000.SH"], "timeframe": "1d", "start_date": "2026-11-01",
            "end_date": "2026-12-02", "mode": "incremental",
        },
        "runtime:2026-12-02:stale-provider",
    )
    report = {"status": "complete", "actual_end": "2026-12-01", "inserted": 1}
    monkeypatch.setattr(jobs, "import_symbol", lambda *args, **kwargs: dict(report))
    assert jobs.run_one()
    assert jobs.status_for(1, job["job_id"])["status"] == "complete"
    assert jobs.retry_stale(1, job["job_id"], "2026-12-02") == 0

    jobs.query(
        "UPDATE qd_cn_market_import_jobs SET updated_at=NOW()-INTERVAL '6 minutes' WHERE id=%s",
        (job["job_id"],),
    )
    assert jobs.retry_stale(1, job["job_id"], "2026-12-02") == 1
    item = jobs.query("SELECT * FROM qd_cn_market_import_items WHERE job_id=%s", (job["job_id"],))
    assert item["status"] == "pending" and item["attempts"] == 0 and item["retry_generation"] == 1

    report["actual_end"] = "2026-12-02"
    assert jobs.run_one()
    result = jobs.status_for(1, job["job_id"])
    assert result["status"] == "complete" and result["progress"]["inserted"] == 2
    assert jobs.retry_stale(1, job["job_id"], "2026-12-02") == 0


def test_partial_retry_freezes_window_preserves_cumulative_counts_and_replays_after_commit(
    isolated_import_db, monkeypatch
):
    from app.data_sources.local_cn_stock import LocalCNStockStore

    request = {"symbols": ["600000.SH"], "timeframe": "1d", "start_date": "2025-11-03", "end_date": "2025-11-04"}
    job = jobs.start_job(1, request, "partial-repair")
    old_report = {
        "status": "partial",
        "inserted": 1,
        "rejected": [{"row": 1, "reason": "Daily previous close requires the provider change amount"}],
    }
    import json

    jobs.query(
        "UPDATE qd_cn_market_import_items SET status='partial',report_json=%s::jsonb WHERE job_id=%s",
        (json.dumps(old_report), job["job_id"]),
    )
    jobs.query("UPDATE qd_cn_market_import_jobs SET status='partial' WHERE id=%s", (job["job_id"],))
    store = LocalCNStockStore()
    store.write_bars(
        [
            {
                "day": "2025-11-04",
                "open": 10,
                "high": 11,
                "low": 9,
                "close": 10,
                "volume": 100,
                "amount": 1000,
                "previous_close": 10,
            }
        ],
        symbol="600000.SH",
        source="akshare-eastmoney",
    )
    calls = []

    def imported(store, **kwargs):
        calls.append(kwargs)
        return import_symbol(
            store,
            **kwargs,
            fetcher=lambda *args: pd.DataFrame(
                [
                    {
                        "日期": day,
                        "开盘": 10,
                        "最高": 11,
                        "最低": 9,
                        "收盘": 10,
                        "成交量": 1,
                        "成交额": 1000,
                        "涨跌额": change,
                    }
                    for day, change in [("2025-11-03", None), ("2025-11-04", 0)]
                ]
            ),
        )

    monkeypatch.setattr(jobs, "import_symbol", imported)
    jobs.retry_failed(1, job["job_id"], include_partial=True)
    assert jobs.run_one()
    first = jobs.status_for(1, job["job_id"])
    assert first["status"] == "complete" and first["progress"]["inserted"] == 2
    assert first["items"][0]["report_json"]["repair_window"]["end_date"] == "2025-11-04"
    jobs.query(
        """UPDATE qd_cn_market_import_items SET status='running',claim_token='crashed',
        lease_until=NOW()-INTERVAL '1 minute',report_json=%s::jsonb WHERE job_id=%s""",
        (json.dumps(old_report), job["job_id"]),
    )
    jobs.query("UPDATE qd_cn_market_import_jobs SET status='queued' WHERE id=%s", (job["job_id"],))
    assert jobs.run_one()
    replay = jobs.status_for(1, job["job_id"])
    assert replay["progress"]["inserted"] == 2 and replay["status"] == "complete"
    assert calls[0]["batch_key"] == calls[1]["batch_key"] and calls[0]["end_date"] == calls[1]["end_date"]
    assert len(store.get_kline("600000.SH", adjust="")) == 2
