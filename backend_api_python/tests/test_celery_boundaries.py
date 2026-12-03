"""Celery routing and durable task boundary tests."""

from __future__ import annotations


def test_celery_queues_keep_trading_outside_task_system():
    from app.celery_app import celery_app

    routes = celery_app.conf.task_routes
    assert routes["quantdinger.tasks.agent_job"]["queue"] == "backtest"
    assert routes["quantdinger.tasks.fast_analysis"]["queue"] == "ai"
    assert "strategy" not in " ".join(routes).lower()


def test_celery_beat_owns_periodic_maintenance():
    from app.celery_app import celery_app

    schedule = celery_app.conf.beat_schedule
    assert schedule["reflection-cycle"]["task"] == "quantdinger.tasks.reflection"
    assert schedule["ai-calibration-cycle"]["task"] == "quantdinger.tasks.ai_calibration"
    assert schedule["runtime-market-data"]["task"] == "quantdinger.tasks.runtime_market_sync"
    assert schedule["runtime-market-data"]["schedule"] == 60.0
    assert schedule["cn-reference"]["task"] == "quantdinger.tasks.cn_reference_tick"
    assert schedule["cn-market-import"]["task"] == "quantdinger.tasks.cn_market_import_tick"
    assert "market-catalog-sync" not in schedule


def test_fast_analysis_dispatches_to_celery(monkeypatch):
    from app.services import fast_analysis_tasks
    from app.tasks.fast_analysis import execute_fast_analysis

    calls = []
    monkeypatch.setenv("CELERY_TASKS_ENABLED", "true")
    monkeypatch.setattr(execute_fast_analysis, "delay", lambda *args, **kwargs: calls.append((args, kwargs)))

    fast_analysis_tasks.start_async_analysis_task(1, "Crypto", "BTC/USDT")

    assert calls == [((1, "Crypto", "BTC/USDT"), {})]
