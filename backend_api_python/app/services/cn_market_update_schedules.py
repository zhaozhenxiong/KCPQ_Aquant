"""Durable local-time market update plans dispatch finite import jobs."""

from datetime import datetime, timedelta, timezone
import json
import re
from zoneinfo import ZoneInfo

from app.services.cn_market_import import validate_request
from app.services.cn_market_import_jobs import query, start_job
from app.utils.db import get_db_connection


def _next_time(clock, now=None, weekdays=(0, 1, 2, 3, 4)):
    now = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("Asia/Shanghai"))
    hour, minute = map(int, clock.split(":"))
    next_at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if next_at <= now:
        next_at += timedelta(days=1)
    while next_at.weekday() not in weekdays:
        next_at += timedelta(days=1)
    return next_at


def save_schedule(user_id, payload):
    name = str(payload.get("name", "daily-mainboard"))
    clock = str(payload.get("local_time", "18:30"))
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", clock):
        raise ValueError("Invalid update schedule")
    enabled = payload.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("Invalid enabled flag")
    weekdays = payload.get("weekdays", [0, 1, 2, 3, 4])
    if (
        not isinstance(weekdays, list)
        or not weekdays
        or any(type(day) is not int or not 0 <= day <= 6 for day in weekdays)
    ):
        raise ValueError("Invalid schedule weekdays")
    weekdays = sorted(set(weekdays))
    mode = payload.get("mode", "incremental")
    if mode not in {"incremental", "repair"}:
        raise ValueError("Invalid scheduled import mode")
    request = validate_request({**payload, "mode": mode, "data_profile": "production"})
    row = query(
        """INSERT INTO qd_cn_market_update_schedules(user_id,name,enabled,request_json,local_time,next_at,weekdays)
        VALUES (%s,%s,%s,%s::jsonb,%s,%s,%s) ON CONFLICT(user_id,name) DO UPDATE SET
        enabled=excluded.enabled,request_json=excluded.request_json,local_time=excluded.local_time,
        next_at=excluded.next_at,weekdays=excluded.weekdays,updated_at=NOW() RETURNING id""",
        (user_id, name, enabled, json.dumps(request), clock, _next_time(clock, weekdays=weekdays), weekdays),
    )
    return row


def schedules(user_id):
    return query("SELECT * FROM qd_cn_market_update_schedules WHERE user_id=%s ORDER BY id", (user_id,), many=True)


def enqueue_due():
    from app.services.market_schedule import latest_completed_session

    now = datetime.now(timezone.utc)
    # Hold the schedule row until its idempotent command is durably inserted.
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            cur.execute(
                "SELECT * FROM qd_cn_market_update_schedules WHERE enabled AND next_at<=NOW() ORDER BY next_at FOR UPDATE SKIP LOCKED LIMIT 1"
            )
            row = cur.fetchone()
            if not row:
                return
            request = dict(row["request_json"])
            request["end_date"] = latest_completed_session("CNStock", now).date().isoformat()
            cur.execute(
                """SELECT id FROM qd_cn_market_import_jobs WHERE user_id=%s AND status IN ('queued','running')
                AND request_json->>'data_profile'='production' AND request_json->>'timeframe'=%s LIMIT 1""",
                (row["user_id"], request["timeframe"]),
            )
            if cur.fetchone():
                cur.execute(
                    "UPDATE qd_cn_market_update_schedules SET next_at=NOW()+INTERVAL '10 minutes' WHERE id=%s",
                    (row["id"],),
                )
            else:
                job = start_job(row["user_id"], request, f"schedule:{row['id']}:{row['next_at'].isoformat()}")
                cur.execute(
                    "UPDATE qd_cn_market_update_schedules SET next_at=%s,last_job_id=%s,last_error='',updated_at=NOW() WHERE id=%s",
                    (_next_time(row["local_time"], now, row["weekdays"]), job["job_id"], row["id"]),
                )
            db.commit()
        finally:
            cur.close()
