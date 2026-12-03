"""Finite, resumable CNStock import work on the maintenance queue."""

from app.celery_app import celery_app


@celery_app.task(name="quantdinger.tasks.cn_market_import_tick", soft_time_limit=110, time_limit=120)
def cn_market_import_tick():
    from app.services.cn_market_import_jobs import run_one

    from app.services.cn_market_update_schedules import enqueue_due

    enqueue_due()
    processed = run_one()
    return {"processed": processed}
