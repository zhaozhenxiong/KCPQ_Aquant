"""Real PostgreSQL regressions for reference leases and durable update plans."""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests.test_cn_market_import_jobs_postgres import isolated_import_db  # noqa: F401
from app.services import cn_market_import_jobs as jobs
from app.services import cn_market_update_schedules as schedules
from app.services import cn_reference_jobs as references


@pytest.fixture
def updates_db(isolated_import_db, monkeypatch):
    root = Path(__file__).parents[1] / "migrations"
    with isolated_import_db() as connection:
        with connection.cursor() as cursor:
            for name in (
                "20261115_cn_mainboard_updates.sql",
                "20261115_cn_update_weekdays.sql",
                "20261115_cn_reference_jobs.sql",
            ):
                cursor.execute((root / name).read_text())
        connection.commit()
    monkeypatch.setattr(schedules, "get_db_connection", isolated_import_db)
    return isolated_import_db


def test_reference_tenant_idempotency_retry_and_expired_lease(updates_db, monkeypatch):
    from app.services import cn_reference_data

    job = references.start_reference_job(1, "first", False)
    assert references.start_reference_job(1, "first")["id"] == job["id"]
    assert references.reference_job_status(2, job["id"]) is None

    def unavailable():
        raise ConnectionError("private upstream detail")

    monkeypatch.setattr(cn_reference_data, "sync_references", unavailable)
    assert references.run_reference_one()
    receipt = references.reference_job_status(1, job["id"])
    assert receipt["status"] == "pending" and receipt["attempts"] == 1
    assert receipt["result_json"] == {"error": "reference_capture_failed", "error_type": "ConnectionError"}
    jobs.query(
        "UPDATE qd_cn_reference_jobs SET status='running',token='expired',lease_until=NOW()-INTERVAL '1 minute',retry_at=NOW() WHERE id=%s",
        (job["id"],),
    )
    monkeypatch.setattr(cn_reference_data, "sync_references", lambda: {"status": "complete"})
    assert references.run_reference_one()
    receipt = references.reference_job_status(1, job["id"])
    assert receipt["status"] == "complete" and receipt["attempts"] == 2
    assert references.run_reference_one() is False


def test_schedule_persists_weekdays_repair_and_dispatches_once(updates_db, monkeypatch):
    from app.services import market_schedule

    monkeypatch.setattr(
        market_schedule, "latest_completed_session", lambda *args: datetime(2026, 11, 13, tzinfo=timezone.utc)
    )
    row = schedules.save_schedule(
        1,
        {
            "name": "repair",
            "universe_scope": "cn_mainboard",
            "start_date": "2015-01-01",
            "end_date": "2026-11-13",
            "local_time": "03:00",
            "mode": "repair",
            "weekdays": [6],
        },
    )
    jobs.query("UPDATE qd_cn_market_update_schedules SET next_at=NOW()-INTERVAL '1 minute' WHERE id=%s", (row["id"],))
    schedules.enqueue_due()
    plan = schedules.schedules(1)[0]
    assert plan["weekdays"] == [6] and plan["request_json"]["mode"] == "repair"
    assert plan["last_job_id"] is not None
    assert schedules.schedules(2) == []
    schedules.enqueue_due()
    assert jobs.query("SELECT COUNT(*) AS n FROM qd_cn_market_import_jobs")["n"] == 1
    schedules.save_schedule(
        1,
        {
            "name": "repair",
            "universe_scope": "cn_mainboard",
            "start_date": "2015-01-01",
            "end_date": "2026-11-13",
            "enabled": False,
        },
    )
    assert schedules.schedules(1)[0]["enabled"] is False


def test_market_wakeups_are_expiring_and_do_not_fork_chains(monkeypatch):
    from app.tasks.cn_market_import import cn_market_import_tick
    from app.celery_app import celery_app

    monkeypatch.setattr(jobs, "run_one", lambda: True)
    monkeypatch.setattr(schedules, "enqueue_due", lambda: None)
    monkeypatch.setattr(
        cn_market_import_tick,
        "apply_async",
        lambda **kwargs: pytest.fail("A finite tick must not create a perpetual chain"),
    )
    assert cn_market_import_tick.run() == {"processed": True}
    configured = celery_app.conf.beat_schedule["cn-market-import"]
    assert configured["schedule"] == 1.0 and configured["options"]["expires"] == 5
