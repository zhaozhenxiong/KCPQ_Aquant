"""Bounded reference capture independent of market-import task deadlines."""

from app.celery_app import celery_app


@celery_app.task(name="quantdinger.tasks.cn_reference_tick", soft_time_limit=110, time_limit=120)
def cn_reference_tick():
    from app.services.cn_reference_jobs import run_reference_one

    processed = run_reference_one()
    if processed:
        cn_reference_tick.apply_async(countdown=2)
    return {"processed": processed}
