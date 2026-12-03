"""Finite runtime synchronization for supported equity markets."""

from app.celery_app import celery_app


@celery_app.task(name="quantdinger.tasks.runtime_market_sync", soft_time_limit=150, time_limit=180)
def sync_runtime_market_data(force_history=False):
    from app.services.runtime_market_data import run_sync

    return run_sync(force_history=force_history)


@celery_app.task(
    bind=True,
    name="quantdinger.tasks.us_market_daily_sync",
    autoretry_for=(Exception,),
    retry_backoff=30,
    retry_jitter=True,
    retry_kwargs={"max_retries": 3},
    soft_time_limit=100,
    time_limit=120,
)
def sync_us_market_daily(self, symbol, force=False):
    from app.services.runtime_market_data import sync_us_daily

    return sync_us_daily(symbol, force=force)
