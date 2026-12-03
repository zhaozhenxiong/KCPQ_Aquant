"""PostgreSQL-owned finite market-import jobs with leased item claims."""

from __future__ import annotations

import json
import uuid

from app.data_sources.local_cn_stock import LocalCNStockStore
from app.services.cn_market_import import (
    import_symbol,
    request_digest,
    validate_request,
)
from app.utils.db import get_db_connection


def query(sql, params=(), many=False):
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            cur.execute(sql, params)
            returns_rows = sql.lstrip().upper().startswith("SELECT") or "RETURNING" in sql.upper()
            rows = (cur.fetchall() if many else cur.fetchone()) if returns_rows else None
            db.commit()
            return rows
        finally:
            cur.close()


def start_job(user_id, payload, idempotency_key):
    if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 120:
        raise ValueError("A bounded idempotency_key is required")
    request = validate_request(payload)
    digest = request_digest(request)
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            cur.execute(
                """INSERT INTO qd_cn_market_import_jobs(user_id,idempotency_key,request_hash,request_json)
                VALUES (%s,%s,%s,%s::jsonb) ON CONFLICT(user_id,idempotency_key) DO NOTHING RETURNING id""",
                (user_id, idempotency_key, digest, json.dumps(request)),
            )
            row = cur.fetchone()
            if row:
                for symbol in ["__catalog__"] if request.get("universe_scope") else request["symbols"]:
                    cur.execute(
                        "INSERT INTO qd_cn_market_import_items(job_id,symbol) VALUES (%s,%s)",
                        (row["id"], symbol),
                    )
            else:
                cur.execute(
                    "SELECT id,status,request_hash FROM qd_cn_market_import_jobs WHERE user_id=%s AND idempotency_key=%s",
                    (user_id, idempotency_key),
                )
                row = cur.fetchone()
                if row["request_hash"] != digest:
                    raise ValueError("Idempotency key was used for a different import request")
            db.commit()
            return {"job_id": row["id"], "status": row.get("status", "queued")}
        finally:
            cur.close()


def status_for(user_id, job_id, *, page=1, page_size=100):
    if not 1 <= page_size <= 100 or page < 1:
        raise ValueError("Invalid job pagination")
    job = query(
        "SELECT id,status,request_json,created_at,updated_at FROM qd_cn_market_import_jobs WHERE id=%s AND user_id=%s",
        (job_id, user_id),
    )
    if not job:
        raise ValueError("Import job not found")
    job["progress"] = query(
        """SELECT COUNT(*) FILTER(WHERE symbol<>'__catalog__') AS total,
        COUNT(*) FILTER(WHERE status IN ('complete','partial') AND symbol<>'__catalog__') AS completed,
        COUNT(*) FILTER(WHERE status='failed') AS failed,
        COUNT(*) FILTER(WHERE status='partial') AS partial,
        COUNT(*) FILTER(WHERE status='running') AS running,
        COALESCE(SUM(COALESCE((report_json->>'cumulative_inserted')::bigint,(report_json->>'inserted')::bigint)),0)::bigint AS inserted,
        COALESCE(SUM(COALESCE((report_json->>'cumulative_updated')::bigint,(report_json->>'updated')::bigint)),0)::bigint AS updated,
        COALESCE(SUM(COALESCE((report_json->>'cumulative_skipped')::bigint,(report_json->>'skipped')::bigint)),0)::bigint AS unchanged
        FROM qd_cn_market_import_items WHERE job_id=%s""",
        (job_id,),
    )
    job["items"] = query(
        "SELECT symbol,status,attempts,report_json,updated_at FROM qd_cn_market_import_items WHERE job_id=%s ORDER BY symbol LIMIT %s OFFSET %s",
        (job_id, page_size, (page - 1) * page_size),
        many=True,
    )
    job.update(page=page, page_size=page_size)
    return job


def retry_failed(user_id, job_id, *, include_partial=False):
    if not isinstance(include_partial, bool):
        raise ValueError("Invalid partial retry flag")
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            cur.execute(
                "SELECT status FROM qd_cn_market_import_jobs WHERE id=%s AND user_id=%s FOR UPDATE",
                (job_id, user_id),
            )
            job = cur.fetchone()
            if not job:
                raise ValueError("Import job not found")
            if job["status"] not in {"failed", "partial"}:
                raise ValueError("Only completed jobs with failed items can be retried")
            cur.execute(
                """UPDATE qd_cn_market_import_items SET status='pending',attempts=0,retry_at=NOW(),updated_at=NOW(),
                retry_generation=retry_generation+1,work_request_json='{}'::jsonb
                WHERE job_id=%s AND (status='failed' OR (%s AND status='partial')) RETURNING id""",
                (job_id, include_partial),
            )
            if not cur.fetchall():
                raise ValueError("This import has no failed symbols to retry")
            cur.execute(
                "UPDATE qd_cn_market_import_jobs SET status='queued',updated_at=NOW() WHERE id=%s",
                (job_id,),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            cur.close()
    return {"job_id": job_id, "status": "queued"}


def retry_stale(user_id, job_id, target):
    """Requeue a completed runtime item when the provider has not published target yet."""
    from datetime import date

    target = date.fromisoformat(target).isoformat()
    with get_db_connection() as db:
        cur = db.cursor()
        try:
            cur.execute(
                "SELECT status FROM qd_cn_market_import_jobs WHERE id=%s AND user_id=%s FOR UPDATE",
                (job_id, user_id),
            )
            job = cur.fetchone()
            if not job:
                raise ValueError("Import job not found")
            if job["status"] not in {"complete", "partial"}:
                db.rollback()
                return 0
            cur.execute(
                """UPDATE qd_cn_market_import_items SET status='pending',attempts=0,claim_token=NULL,lease_until=NULL,
                retry_at=NOW(),updated_at=NOW(),retry_generation=retry_generation+1,work_request_json='{}'::jsonb
                WHERE job_id=%s AND status='complete' AND COALESCE(report_json->>'actual_end','')<%s
                AND EXISTS(SELECT 1 FROM qd_cn_market_import_jobs j WHERE j.id=%s
                    AND j.idempotency_key LIKE 'runtime:%%' AND j.updated_at<=NOW()-INTERVAL '5 minutes')
                RETURNING id""",
                (job_id, target, job_id),
            )
            requeued = len(cur.fetchall())
            if requeued:
                cur.execute(
                    "UPDATE qd_cn_market_import_jobs SET status='queued',updated_at=NOW() WHERE id=%s",
                    (job_id,),
                )
            db.commit()
            return requeued
        except Exception:
            db.rollback()
            raise
        finally:
            cur.close()


def _prepare_repair_window(store, item, request, token):
    window = item.get("work_request_json") or {}
    previous = item.get("report_json") or {}
    rejected = previous.get("rejected") or []
    if window or not item.get("retry_generation") or not rejected:
        return window
    if any(row.get("reason") != "Daily previous close requires the provider change amount" for row in rejected):
        return {}
    with store._connect() as connection:
        first = connection.execute("SELECT MIN(day) FROM daily_bars WHERE symbol=?", (item["symbol"],)).fetchone()[0]
        listing = connection.execute("SELECT list_date FROM securities WHERE symbol=?", (item["symbol"],)).fetchone()
    start = (
        max(request["start_date"], listing["list_date"] or request["start_date"]) if listing else request["start_date"]
    )
    if not first or start > first:
        return {}
    window = {"start_date": start, "end_date": min(first, request["end_date"]), "incremental": False}
    if not query(
        "UPDATE qd_cn_market_import_items SET work_request_json=%s::jsonb WHERE id=%s AND claim_token=%s RETURNING id",
        (json.dumps(window), item["id"], token),
    ):
        raise ValueError("Import lease was superseded before repair preparation")
    return window


def run_one():
    query(
        """UPDATE qd_cn_market_import_items SET status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'pending' END,
        claim_token=NULL,lease_until=NULL,retry_at=NOW(),updated_at=NOW()
        WHERE status='running' AND lease_until<NOW()"""
    )
    token = uuid.uuid4().hex
    with get_db_connection() as db:
        cursor = db.cursor()
        try:
            cursor.execute("SELECT pg_advisory_xact_lock(7263311501)")
            cursor.execute(
                """UPDATE qd_cn_market_import_items SET status='running',attempts=attempts+1,
                claim_token=%s,lease_until=NOW()+INTERVAL '3 minutes',updated_at=NOW()
                WHERE id=(SELECT i.id FROM qd_cn_market_import_items i JOIN qd_cn_market_import_jobs j ON i.job_id=j.id
                    WHERE i.status='pending' AND i.retry_at<=NOW() AND j.status IN ('queued','running')
                    AND (SELECT COUNT(*) FROM qd_cn_market_import_items WHERE status='running' AND lease_until>NOW())<2
                    ORDER BY CASE WHEN j.idempotency_key LIKE 'runtime:%%' THEN 0 ELSE 1 END,
                    CASE j.request_json->>'mode' WHEN 'incremental' THEN 0 WHEN 'repair' THEN 1 WHEN 'backfill' THEN 2 ELSE 3 END,
                    i.id FOR UPDATE OF i SKIP LOCKED LIMIT 1) RETURNING *""",
                (token,),
            )
            item = cursor.fetchone()
            db.commit()
        finally:
            cursor.close()
    if item:
        job = query(
            "UPDATE qd_cn_market_import_jobs SET status='running',updated_at=NOW() WHERE id=%s RETURNING request_json",
            (item["job_id"],),
        )
        request = job["request_json"]
        try:
            if item["symbol"] == "__catalog__":
                from app.services.cn_mainboard import refresh_catalog

                snapshot = refresh_catalog()
                symbols = (
                    snapshot.get("update_symbols", snapshot["symbols"])
                    if request.get("mode") == "incremental"
                    else snapshot["symbols"]
                )
                with get_db_connection() as db:
                    cur = db.cursor()
                    cur.execute(
                        "SELECT claim_token FROM qd_cn_market_import_items WHERE id=%s FOR UPDATE", (item["id"],)
                    )
                    claimed = cur.fetchone()
                    if not claimed or claimed["claim_token"] != token:
                        raise ValueError("Catalog lease was superseded")
                    for symbol in symbols:
                        cur.execute(
                            "INSERT INTO qd_cn_market_import_items(job_id,symbol) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                            (item["job_id"], symbol),
                        )
                    request.update(universe_snapshot_id=snapshot["snapshot_id"])
                    cur.execute(
                        "UPDATE qd_cn_market_import_jobs SET request_json=%s::jsonb WHERE id=%s",
                        (json.dumps(request), item["job_id"]),
                    )
                    db.commit()
                    cur.close()
                report = {**snapshot, "status": "complete"}
                report.pop("symbols", None)
                report.pop("update_symbols", None)
            else:
                from app.services.cn_data_profiles import profile_path

                store = LocalCNStockStore(profile_path(request.get("data_profile", "legacy")))
                window = _prepare_repair_window(store, item, request, token)
                generation = int(item.get("retry_generation") or 0)
                batch_key = f"job:{item['job_id']}:{item['symbol']}"
                if generation:
                    batch_key += f":generation:{generation}"
                report = import_symbol(
                    store,
                    symbol=item["symbol"],
                    timeframe=request["timeframe"],
                    start_date=window.get("start_date", request["start_date"]),
                    end_date=window.get("end_date", request["end_date"]),
                    batch_key=batch_key,
                    attempts=1,
                    incremental=window.get("incremental", request.get("incremental", True)),
                    overlap_sessions=request.get("overlap_sessions", 5),
                    repair_gaps=request.get("mode") != "incremental",
                )
                if window:
                    report["repair_window"] = window
            if report.get("status") not in {"complete", "partial", "failed"}:
                raise ValueError("Invalid import result status")
        except Exception as exc:
            report = {
                "status": "failed",
                "symbol": item["symbol"],
                "error": "cnMarketImport.unexpectedError",
                "error_type": type(exc).__name__[:80],
            }
        if item.get("retry_generation"):
            previous = item.get("report_json") or {}
            report["retry_generation"] = item["retry_generation"]
            for key in ("inserted", "updated", "skipped"):
                report["cumulative_" + key] = int(previous.get("cumulative_" + key, previous.get(key, 0)) or 0) + int(
                    report.get(key, 0) or 0
                )
        status = report["status"]
        if status == "failed" and item["attempts"] < 3:
            status = "pending"
        query(
            """UPDATE qd_cn_market_import_items SET status=%s,report_json=%s::jsonb,claim_token=NULL,
            lease_until=NULL,retry_at=NOW()+INTERVAL '1 minute',updated_at=NOW() WHERE id=%s AND claim_token=%s""",
            (status, json.dumps(report), item["id"], token),
        )
    query(
        """UPDATE qd_cn_market_import_jobs j SET status=CASE
        WHEN EXISTS(SELECT 1 FROM qd_cn_market_import_items i WHERE i.job_id=j.id AND i.status='failed') THEN
            CASE WHEN EXISTS(SELECT 1 FROM qd_cn_market_import_items i WHERE i.job_id=j.id AND i.status IN ('complete','partial')) THEN 'partial' ELSE 'failed' END
        WHEN EXISTS(SELECT 1 FROM qd_cn_market_import_items i WHERE i.job_id=j.id AND i.status='partial') THEN 'partial'
        ELSE 'complete' END,updated_at=NOW()
        WHERE status IN ('queued','running') AND NOT EXISTS(
            SELECT 1 FROM qd_cn_market_import_items i WHERE i.job_id=j.id AND i.status IN ('pending','running'))"""
    )
    return bool(item)
