"""Finite leased reference-series capture on the maintenance worker."""

from datetime import datetime, timezone
import json
from zoneinfo import ZoneInfo
import uuid

from app.services.cn_market_import_jobs import query


def start_reference_job(user_id, key, enabled=None):
    if not isinstance(key, str) or not 1 <= len(key) <= 120:
        raise ValueError("A bounded idempotency key is required")
    if enabled is not None:
        if not isinstance(enabled, bool):
            raise ValueError("Invalid reference update flag")
        query(
            """INSERT INTO qd_cn_reference_settings(user_id,enabled) VALUES (%s,%s)
            ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,updated_at=NOW()""",
            (user_id, enabled),
        )
    row = query(
        """INSERT INTO qd_cn_reference_jobs(user_id,idempotency_key) VALUES (%s,%s)
        ON CONFLICT(user_id,idempotency_key) DO UPDATE SET idempotency_key=excluded.idempotency_key RETURNING id,status""",
        (user_id, key),
    )
    return row


def reference_job_status(user_id, job_id=None):
    if job_id is None:
        return query(
            "SELECT id,status,attempts,result_json,updated_at FROM qd_cn_reference_jobs WHERE user_id=%s ORDER BY id DESC LIMIT 1",
            (user_id,),
        )
    return query(
        "SELECT id,status,attempts,result_json,updated_at FROM qd_cn_reference_jobs WHERE user_id=%s AND id=%s",
        (user_id, job_id),
    )


def run_reference_one():
    query("""UPDATE qd_cn_reference_jobs SET status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'pending' END,
        token=NULL WHERE status='running' AND lease_until<NOW()""")
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    if now.weekday() < 5:
        slot = "13" if now.hour >= 13 else "08" if (now.hour, now.minute) >= (8, 30) else None
        if slot:
            for row in query("SELECT user_id FROM qd_cn_reference_settings WHERE enabled", many=True):
                start_reference_job(row["user_id"], f"reference:{now.date().isoformat()}:{slot}")
    token = uuid.uuid4().hex
    job = query(
        """UPDATE qd_cn_reference_jobs SET status='running',attempts=attempts+1,token=%s,
        lease_until=NOW()+INTERVAL '3 minutes',updated_at=NOW() WHERE id=(
        SELECT id FROM qd_cn_reference_jobs WHERE status='pending' AND retry_at<=NOW()
        ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *""",
        (token,),
    )
    if not job:
        return False
    try:
        from app.services.cn_reference_data import sync_references

        result = sync_references()
        status = "complete"
    except Exception as exc:
        result = {"error": "reference_capture_failed", "error_type": type(exc).__name__}
        status = "pending" if job["attempts"] < 3 else "failed"
    query(
        """UPDATE qd_cn_reference_jobs SET status=%s,result_json=%s::jsonb,token=NULL,
        retry_at=NOW()+INTERVAL '2 minutes',updated_at=NOW() WHERE id=%s AND token=%s""",
        (status, json.dumps(result), job["id"], token),
    )
    return True
