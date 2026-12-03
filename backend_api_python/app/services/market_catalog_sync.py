"""Disabled legacy catalog synchronization and CNStock/USStock catalog status."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from app.utils.db import get_db_connection
from app.utils.logger import get_logger


logger = get_logger(__name__)
MARKET_CATALOG_SCHEMA_VERSION = 3
_DISABLED_RESULT = {"started": False, "reason": "only_cn_us_equities_supported"}


def _json_value(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return {}
    return value or {}


def _claim_run(trigger: str):
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            cur.execute(
                """
                UPDATE qd_market_sync_runs
                   SET status = 'failed', finished_at = NOW(),
                       result = '{"error":"interrupted"}'::jsonb
                 WHERE status = 'running'
                   AND started_at < NOW() - INTERVAL '1 hour'
                """
            )
            cur.execute(
                """
                INSERT INTO qd_market_sync_runs (trigger_type, status)
                VALUES (?, 'running')
                RETURNING id
                """,
                (trigger,),
            )
            row = cur.fetchone()
            db.commit()
            return int(row["id"])
        except Exception:
            db.rollback()
            return None
        finally:
            cur.close()


def _finish_run(run_id: int, status: str, result: dict) -> None:
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            cur.execute(
                """
                UPDATE qd_market_sync_runs
                   SET status = ?, finished_at = NOW(), result = ?::jsonb
                 WHERE id = ?
                """,
                (status, json.dumps(result, ensure_ascii=False), run_id),
            )
            db.commit()
        finally:
            cur.close()


def _run_sync(run_id: int) -> None:
    """Retire queued legacy catalog jobs without recreating removed markets."""
    _finish_run(run_id, "success", {
        "catalog_schema_version": MARKET_CATALOG_SCHEMA_VERSION,
        "status": "disabled", "supported_markets": ["CNStock", "USStock"],
        "rows": 0, "upserted": 0, "contexts": [],
    })
    logger.info("Legacy market catalog sync is disabled; only CNStock/USStock are supported")


def start_market_catalog_sync(trigger: str = "manual") -> dict:
    return dict(_DISABLED_RESULT)


def run_market_catalog_sync_inline(trigger: str = "scheduled") -> dict:
    """Claim and retire one queued legacy sync in the durable worker."""
    run_id = _claim_run(trigger)
    if run_id is None:
        return {"started": False, "reason": "already_running"}
    _run_sync(run_id)
    return {"started": True, "run_id": run_id, "status": "disabled"}


def start_market_catalog_sync_on_boot() -> dict:
    return dict(_DISABLED_RESULT)


def get_market_catalog_overview() -> dict:
    """Return CNStock/USStock totals and the most recent legacy run status."""
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            cur.execute(
                """
                SELECT market, COUNT(*) AS total,
                       COUNT(*) FILTER (WHERE is_active = 1) AS active
                  FROM qd_market_symbols
                 WHERE market IN ('CNStock', 'USStock')
                 GROUP BY market
                 ORDER BY market
                """
            )
            markets = [dict(row) for row in cur.fetchall()]
            cur.execute(
                """
                SELECT id, trigger_type, status, started_at, finished_at, result
                  FROM qd_market_sync_runs
                 ORDER BY id DESC LIMIT 1
                """
            )
            latest = cur.fetchone()
            if latest:
                latest = dict(latest)
                latest["result"] = _json_value(latest.get("result"))
            return {
                "markets": markets,
                "crypto": {},
                "venues": [],
                "latest_sync": latest,
                "server_time": datetime.now(timezone.utc).isoformat(),
            }
        finally:
            cur.close()
