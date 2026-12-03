"""Finite A-share index snapshot collection."""

from app.celery_app import celery_app


@celery_app.task(name="quantdinger.tasks.cn_market_overview_refresh", soft_time_limit=110, time_limit=120)
def refresh_cn_market_overview(token, history_only=False):
    from app.services.cn_market_overview import collect_overview

    return collect_overview(token, history_only=history_only)
