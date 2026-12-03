"""KCPQ local China A-share data management endpoints."""

from __future__ import annotations

import os
import re
from pathlib import Path
import tempfile

from flask import g, jsonify, request

from app.data_sources.local_cn_stock import LocalCNStockStore
from app.services.cn_data_profiles import current_profile
from app.openapi.blueprint import HumanBlueprint as Blueprint
from app.utils.auth import admin_required, login_required

kcpq_data_blp = Blueprint("kcpq_data", __name__)


@kcpq_data_blp.before_request
def select_data_profile():
    from app.services.cn_data_profiles import data_profile, current_profile

    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload if isinstance(payload, dict) or hasattr(payload, "get") else {}
    profile = request.args.get("data_profile") or payload.get("data_profile") or current_profile()
    if request.endpoint.endswith("initialize_demo_data"):
        profile = "acceptance"
    try:
        context = data_profile(profile)
        context.__enter__()
        g.cn_data_profile_context = context
    except ValueError as exc:
        return jsonify(code=0, msg=str(exc), data=None), 400


@kcpq_data_blp.teardown_request
def reset_data_profile(error):
    context = g.pop("cn_data_profile_context", None)
    if context is not None:
        context.__exit__(None, None, None)


@kcpq_data_blp.route("/status", methods=["GET"])
@login_required
def data_status():
    """Return local warehouse coverage and the effective offline policy."""
    from app.services.market_schedule import latest_completed_session

    store = LocalCNStockStore()
    try:
        if current_profile() == "production":
            coverage = store.coverage_page(int(request.args.get("page", 1)), int(request.args.get("page_size", 50)))
        else:
            coverage = store.coverage()
    except ValueError as exc:
        return jsonify(code=0, msg=str(exc), data=None), 400
    coverage["latest_completed_session"] = latest_completed_session("CNStock").date().isoformat()
    return jsonify(
        code=1,
        msg="success",
        data={
            **coverage,
            "mode": os.getenv("KCPQ_CN_DATA_MODE", "local"),
            "data_profile": current_profile(),
            "price_adjust": os.getenv("KCPQ_CN_PRICE_ADJUST", ""),
        },
    )


@kcpq_data_blp.route("/market-overview", methods=["GET"])
@kcpq_data_blp.doc(responses={"200": {
    "description": "Shared production index cache. Stale or unavailable inputs remain explicit. Collection runs in a finite worker.",
    "content": {"application/json": {"schema": {
        "type": "object",
        "properties": {
            "code": {"type": "integer", "enum": [1]},
            "msg": {"type": "string"},
            "data": {"type": "object", "properties": {
                "indices": {"type": "array", "maxItems": 8, "items": {
                    "type": "object", "properties": {
                        "code": {"type": "string"},
                        "name_cn": {"type": "string"},
                        "name_en": {"type": "string"},
                        "quote": {"type": "object", "nullable": True, "description": "Provider quote with observed_at, delayed flag and index-point prices"},
                        "quote_collected_at": {"type": "string", "format": "date-time", "nullable": True},
                        "history": {"type": "array", "items": {"type": "object"}},
                        "history_collected_at": {"type": "string", "format": "date-time", "nullable": True},
                        "features": {"type": "object", "additionalProperties": {"type": "number", "nullable": True}},
                        "stale": {"type": "boolean"},
                        "quote_error": {"type": "string", "nullable": True},
                        "history_error": {"type": "string", "nullable": True},
                        "source": {"type": "string", "enum": ["tencent"]},
                        "price_unit": {"type": "string", "enum": ["index_points"]},
                        "history_vintage": {"type": "string", "enum": ["latest_provider_revision_only"]},
                    },
                }},
                "references": {"type": "array", "items": {"type": "object"}, "description": "Overseas research factors visible by actual first collection time"},
                "market_state": {"type": "string", "enum": ["open", "closed"]},
                "latest_session": {"type": "string", "format": "date"},
                "refreshing": {"type": "boolean"},
                "refresh_error": {"type": "string", "nullable": True},
                "refresh_interval_seconds": {"type": "integer", "enum": [30]},
                "served_at": {"type": "string", "format": "date-time"},
            }},
        },
    }}},
}})
@login_required
def market_overview():
    """Read the public SQL index snapshot and request bounded background refresh."""
    from app.services.cn_market_overview import overview

    return jsonify(code=1, msg="success", data=overview())


@kcpq_data_blp.route("/demo", methods=["POST"])
@login_required
@admin_required
def initialize_demo_data():
    """Initialize deterministic synthetic research bars, never real quotes."""
    from scripts.init_cn_data import default_demo_end_date, seed_demo

    payload = request.get_json(silent=True) or {}
    try:
        days = min(500, max(20, int(payload.get("days", 160))))
        end_date = str(payload.get("end_date") or default_demo_end_date())
        store = LocalCNStockStore()
        written = seed_demo(store, days, end_date)
    except (ValueError, TypeError, OSError) as exc:
        return jsonify({"code": 0, "msg": str(exc), "data": None}), 400
    return jsonify(
        {
            "code": 1,
            "msg": "Synthetic demo data initialized",
            "data": {
                "rows_written": written,
                "data_kind": "synthetic",
                "coverage": store.coverage(),
            },
        }
    )


@kcpq_data_blp.route("/import", methods=["POST"])
@kcpq_data_blp.doc(
    requestBody={
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "symbol": {"type": "string"},
                        "source": {
                            "type": "string",
                            "default": "csv",
                            "maxLength": 80,
                            "pattern": "^[A-Za-z0-9._-]+$",
                        },
                        "timeframe": {
                            "type": "string",
                            "default": "1d",
                            "enum": ["1d", "1m", "5m", "15m", "30m", "1h"],
                        },
                    },
                }
            }
        },
    }
)
@login_required
@admin_required
def import_csv_data():
    """Import an uploaded OHLCV CSV into the local warehouse."""
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return jsonify({"code": 0, "msg": "CSV file is required", "data": None}), 400
    symbol = request.form.get("symbol") or None
    source = request.form.get("source", "csv")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", source):
        return jsonify(code=0, msg="Invalid source identifier", data=None), 400
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="kcpq-cn-", suffix=".csv", delete=False) as handle:
            temporary_path = Path(handle.name)
        upload.save(temporary_path)
        result = LocalCNStockStore().import_csv(
            temporary_path,
            symbol=symbol,
            source=source,
            timeframe=request.form.get("timeframe", "1d"),
        )
        return jsonify({"code": 1, "msg": "CSV imported", "data": result})
    except (ValueError, KeyError, OSError) as exc:
        return jsonify({"code": 0, "msg": str(exc), "data": None}), 400
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


@kcpq_data_blp.route("/klines", methods=["GET"])
@kcpq_data_blp.doc(
    parameters=[
        {
            "in": "query",
            "name": "symbol",
            "required": True,
            "schema": {"type": "string"},
        },
        {
            "in": "query",
            "name": "timeframe",
            "schema": {
                "type": "string",
                "default": "1d",
                "enum": ["1m", "3m", "5m", "15m", "30m", "1h", "1d", "1w", "1mo", "3mo", "6mo"],
            },
        },
        {
            "in": "query",
            "name": "adjust",
            "schema": {
                "type": "string",
                "default": "",
                "enum": ["", "none", "qfq", "hfq"],
            },
        },
        {
            "in": "query",
            "name": "limit",
            "schema": {
                "type": "integer",
                "minimum": 1,
                "maximum": 5000,
                "default": 300,
            },
        },
        {
            "in": "query",
            "name": "before_time",
            "schema": {"type": "integer"},
            "description": "Unix-second availability cutoff",
        },
        {"in": "query", "name": "after_time", "schema": {"type": "integer"}},
        {
            "in": "query",
            "name": "data_profile",
            "schema": {"type": "string", "enum": ["production", "acceptance", "legacy"]},
        },
    ],
    responses={
        "200": {
            "description": "Bounded bars from the selected SQL warehouse with continuous cursors and provenance",
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "code": {"type": "integer"},
                            "msg": {"type": "string"},
                            "data": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
                            "meta": {
                                "type": "object",
                                "properties": {
                                    "symbol": {"type": "string"},
                                    "data_profile": {"type": "string"},
                                    "dataset_version": {"type": "string"},
                                    "volume_unit": {"type": "string", "enum": ["share"]},
                                    "amount_unit": {"type": "string", "enum": ["CNY"]},
                                    "has_more": {"type": "boolean"},
                                    "next_after_time": {"type": "integer", "nullable": True},
                                    "next_before_time": {"type": "integer", "nullable": True},
                                    "missing_ranges": {
                                        "type": "array",
                                        "items": {"type": "object", "additionalProperties": True},
                                    },
                                    "source_metadata": {
                                        "type": "object",
                                        "nullable": True,
                                        "additionalProperties": True,
                                    },
                                    "coverage_scope": {"type": "string", "enum": ["returned_page"]},
                                    "coverage_state": {"type": "string", "enum": ["gap_audit_required"]},
                                },
                                "additionalProperties": True,
                            },
                        },
                    }
                }
            },
        }
    },
)
@login_required
def local_klines():
    """Read local daily, complete-week and minute bars with availability bounds."""
    symbol = request.args.get("symbol", "")
    adjust = request.args.get("adjust", "")
    timeframe = request.args.get("timeframe", "1d")
    try:
        limit = min(5000, max(1, int(request.args.get("limit", 300))))
        store = LocalCNStockStore()
        rows = store.get_kline(
            symbol,
            timeframe=timeframe,
            limit=limit + 1,
            before_time=(int(request.args["before_time"]) if request.args.get("before_time") else None),
            after_time=(int(request.args["after_time"]) if request.args.get("after_time") else None),
            adjust=adjust,
        )
        has_more = len(rows) > limit
        forward = bool(request.args.get("after_time"))
        rows = rows[:limit] if forward else rows[-limit:]
        from app.services.cn_market import canonical_cn_symbol
        from app.services.cn_data_profiles import current_profile, warehouse_cache_identity
        from app.data_sources.local_cn_stock import _session_days

        missing = []
        if rows and timeframe == "1d":
            observed = {row["date"] for row in rows}
            missing = [
                {"start_date": day, "end_date": day, "reason": "unverified_missing_session"}
                for day in _session_days(rows[0]["date"], rows[-1]["date"])
                if day not in observed
            ]
        elif rows and timeframe in {"1m", "3m", "5m", "15m", "30m", "1h"}:
            missing = [
                {"start_time": stamp, "end_time": stamp, "reason": "unverified_missing_session"}
                for stamp in store._missing_minute_times(rows, timeframe, within_page=True)
            ]
        meta = {
            "symbol": canonical_cn_symbol(symbol),
            "market": "CNStock",
            "timeframe": timeframe,
            "data_profile": current_profile(),
            "dataset_version": warehouse_cache_identity(),
            "volume_unit": "share",
            "amount_unit": "CNY",
            "adjust": adjust,
            "coverage_scope": "returned_page",
            "coverage_state": "gap_audit_required",
            "source_metadata": store.source_metadata(symbol, timeframe),
            "missing_ranges": missing,
            "has_more": has_more,
            "next_after_time": rows[-1]["time"] + 1 if rows and forward and has_more else None,
            "next_before_time": rows[0]["time"] if rows and not forward and has_more else None,
            "as_of": request.args.get("before_time"),
            "watermark": rows[-1].get("closed_at") if rows else None,
        }
        return jsonify({"code": 1, "msg": "success", "data": rows, "meta": meta})
    except ValueError as exc:
        return jsonify({"code": 0, "msg": str(exc), "data": None}), 400


@kcpq_data_blp.route("/online-import", methods=["POST"])
@kcpq_data_blp.doc(
    requestBody={
        "required": True,
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "required": ["start_date", "end_date"],
                    "properties": {
                        "universe_scope": {"type": "string", "enum": ["cn_mainboard"]},
                        "data_profile": {"type": "string", "enum": ["production", "acceptance", "legacy"]},
                        "mode": {"type": "string", "enum": ["backfill", "incremental", "repair"]},
                        "symbols": {
                            "oneOf": [
                                {
                                    "type": "array",
                                    "minItems": 1,
                                    "maxItems": 100,
                                    "items": {"type": "string"},
                                },
                                {"type": "string"},
                            ]
                        },
                        "start_date": {"type": "string", "format": "date"},
                        "end_date": {"type": "string", "format": "date"},
                        "timeframe": {
                            "type": "string",
                            "default": "1d",
                            "enum": ["1d", "1m", "5m", "15m", "30m", "1h"],
                        },
                        "idempotency_key": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 120,
                        },
                        "incremental": {"type": "boolean", "default": True},
                        "overlap_sessions": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 20,
                            "default": 5,
                        },
                    },
                }
            }
        },
    },
    parameters=[
        {
            "in": "header",
            "name": "Idempotency-Key",
            "schema": {"type": "string", "maxLength": 120},
            "description": "Required in the header or JSON body",
        }
    ],
)
@login_required
@admin_required
def start_online_import():
    """Queue an idempotent, bounded AKShare import owned by the authenticated administrator."""
    from app.services.cn_market_import_jobs import start_job

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return (
            jsonify(code=0, msg="Import request must be a JSON object", data=None),
            400,
        )
    try:
        result = start_job(
            g.user_id,
            payload,
            request.headers.get("Idempotency-Key") or payload.get("idempotency_key"),
        )
    except (ValueError, TypeError) as exc:
        return jsonify(code=0, msg=str(exc), data=None), 400
    return jsonify(code=1, msg="success", data=result)


@kcpq_data_blp.route("/online-import/<int:job_id>", methods=["GET"])
@kcpq_data_blp.doc(responses={"404": {"description": "Import job not found for the current administrator"}})
@login_required
@admin_required
def online_import_status(job_id):
    """Read the current administrator's import job and per-symbol diagnostics."""
    from app.services.cn_market_import_jobs import status_for

    try:
        pagination = {}
        if "page" in request.args or "page_size" in request.args:
            pagination = {
                "page": int(request.args.get("page", 1)),
                "page_size": int(request.args.get("page_size", 100)),
            }
        return jsonify(code=1, msg="success", data=status_for(g.user_id, job_id, **pagination))
    except ValueError as exc:
        return jsonify(code=0, msg=str(exc), data=None), 404


@kcpq_data_blp.route("/online-import/latest", methods=["GET"])
@login_required
@admin_required
def latest_online_import():
    """Recover progress across browser sessions using the authenticated owner."""
    from app.services.cn_data_profiles import current_profile
    from app.services.cn_market_import_jobs import query, status_for

    row = query(
        """SELECT id FROM qd_cn_market_import_jobs WHERE user_id=%s
        AND COALESCE(request_json->>'data_profile','legacy')=%s
        ORDER BY CASE WHEN status='running' THEN 0 WHEN status='queued' THEN 1 ELSE 2 END,id DESC LIMIT 1""",
        (g.user_id, current_profile()),
    )
    return jsonify(code=1, msg="success", data=status_for(g.user_id, row["id"]) if row else None)


@kcpq_data_blp.route("/online-import/<int:job_id>/retry", methods=["POST"])
@kcpq_data_blp.doc(
    requestBody={
        "content": {
            "application/json": {
                "schema": {"type": "object", "properties": {"include_partial": {"type": "boolean", "default": False}}}
            }
        }
    }
)
@login_required
@admin_required
def retry_online_import(job_id):
    """Start a new bounded retry generation for selected incomplete items."""
    from app.services.cn_market_import_jobs import retry_failed

    try:
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            raise ValueError("cnMarketImport.invalidRetryPayload")
        options = {"include_partial": payload["include_partial"]} if "include_partial" in payload else {}
        return jsonify(code=1, msg="success", data=retry_failed(g.user_id, job_id, **options))
    except ValueError as exc:
        return jsonify(code=0, msg=str(exc), data=None), 400


@kcpq_data_blp.route("/observations", methods=["POST"])
@kcpq_data_blp.doc(
    requestBody={
        "required": True,
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "required": ["rows"],
                    "properties": {
                        "rows": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 1000,
                            "items": {
                                "type": "object",
                                "required": [
                                    "symbol",
                                    "source",
                                    "data_kind",
                                    "observed_at",
                                ],
                                "properties": {
                                    "symbol": {"type": "string"},
                                    "source": {"type": "string"},
                                    "data_kind": {
                                        "type": "string",
                                        "enum": ["synthetic", "market_observation"],
                                    },
                                    "observed_at": {
                                        "type": "string",
                                        "format": "date-time",
                                    },
                                    "available_at": {
                                        "type": "string",
                                        "format": "date-time",
                                    },
                                    "price": {
                                        "type": "number",
                                        "minimum": 0,
                                        "exclusiveMinimum": True,
                                    },
                                    "trade_date": {"type": "string", "format": "date"},
                                    "suspended": {"type": "boolean"},
                                    "is_st": {"type": "boolean"},
                                    "limit_up_price": {"type": "number"},
                                    "limit_down_price": {"type": "number"},
                                    "no_price_limit": {"type": "boolean"},
                                    "status": {
                                        "type": "object",
                                        "additionalProperties": True,
                                    },
                                },
                            },
                        }
                    },
                }
            }
        },
    }
)
@login_required
@admin_required
def import_market_observations():
    """Import explicitly sourced intraday observations and dated trading states."""
    from app.services.cn_execution_context import CNMarketObservationStore

    payload = request.get_json(silent=True) or {}
    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
        return (
            jsonify(code=0, msg="Supply between 1 and 1000 observation rows", data=None),
            400,
        )
    result = CNMarketObservationStore().import_rows(rows)
    return jsonify(code=1, msg="success", data=result)


@kcpq_data_blp.route("/observations", methods=["GET"])
@kcpq_data_blp.doc(
    parameters=[
        {
            "in": "query",
            "name": "symbol",
            "required": True,
            "schema": {"type": "string"},
        }
    ]
)
@login_required
def market_observations():
    """Read provenance for the most recent local intraday observation."""
    from app.services.cn_execution_context import CNMarketObservationStore

    store = CNMarketObservationStore()
    try:
        latest = store.latest_observation(request.args.get("symbol", ""))
    except ValueError as exc:
        return jsonify(code=0, msg=str(exc), data=None), 400
    return jsonify(code=1, msg="success", data={"observation": latest, **store.coverage()})


@kcpq_data_blp.route("/update-schedules", methods=["GET", "POST"])
@kcpq_data_blp.doc(
    requestBody={
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "required": ["start_date", "end_date"],
                    "properties": {
                        "name": {"type": "string", "maxLength": 80},
                        "enabled": {"type": "boolean"},
                        "local_time": {
                            "type": "string",
                            "pattern": "^[0-2][0-9]:[0-5][0-9]$",
                            "description": "Asia/Shanghai",
                        },
                        "weekdays": {
                            "type": "array",
                            "minItems": 1,
                            "items": {"type": "integer", "minimum": 0, "maximum": 6},
                            "description": "Monday=0, Sunday=6",
                        },
                        "mode": {"type": "string", "enum": ["incremental", "repair"]},
                        "universe_scope": {"type": "string", "enum": ["cn_mainboard"]},
                        "symbols": {"type": "array", "maxItems": 100, "items": {"type": "string"}},
                        "start_date": {"type": "string", "format": "date"},
                        "end_date": {"type": "string", "format": "date"},
                        "timeframe": {"type": "string", "enum": ["1d", "1m", "5m", "15m", "30m", "1h"]},
                    },
                }
            }
        }
    }
)
@login_required
@admin_required
def market_update_schedules():
    """Inspect or configure durable, tenant-owned Shanghai-time update plans."""
    from app.services.cn_market_update_schedules import save_schedule, schedules

    try:
        if request.method == "POST":
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                raise ValueError("JSON update plan is required")
            save_schedule(g.user_id, payload)
        return jsonify(code=1, msg="success", data=schedules(g.user_id))
    except (ValueError, TypeError) as exc:
        return jsonify(code=0, msg=str(exc), data=None), 400


@kcpq_data_blp.route("/mainboard-catalog", methods=["GET"])
@login_required
def mainboard_catalog():
    from app.services.cn_mainboard import catalog

    return jsonify(code=1, msg="success", data=catalog())


@kcpq_data_blp.route("/mainboard-catalog/import", methods=["POST"])
@kcpq_data_blp.doc(
    requestBody={
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["source_kind", "file"],
                    "properties": {
                        "source_kind": {"type": "string", "enum": ["sse_mainboard", "szse_current", "szse_delisted"]},
                        "file": {"type": "string", "format": "binary"},
                        "data_profile": {"type": "string", "enum": ["production"]},
                    },
                }
            }
        },
    }
)
@login_required
@admin_required
def import_exchange_catalog():
    """Archive bounded original exchange roster bytes and publish verified metadata."""
    from app.services.cn_exchange_catalog import record_capture, MAX_SOURCE_BYTES
    from app.services.cn_mainboard import apply_exchange_captures
    from app.services.cn_data_profiles import current_profile

    try:
        if current_profile() != "production" or "file" not in request.files:
            raise ValueError("A production exchange roster file is required")
        store = LocalCNStockStore()
        content = request.files["file"].read(MAX_SOURCE_BYTES + 1)
        capture = record_capture(store, request.form.get("source_kind"), content)
        published = apply_exchange_captures(store)
        capture.pop("records", None)
        published.pop("symbols", None)
        published.pop("update_symbols", None)
        return jsonify(code=1, msg="success", data={"capture": capture, "catalog": published})
    except (ValueError, TypeError, KeyError) as exc:
        return jsonify(code=0, msg=str(exc), data=None), 400


@kcpq_data_blp.route("/strategy-profile/<int:strategy_id>", methods=["POST"])
@login_required
@admin_required
def strategy_market_data_profile(strategy_id):
    from app.services.strategy import get_strategy_service

    payload = request.get_json(silent=True) or {}
    try:
        profile = payload.get("data_profile")
        if profile not in {"production", "acceptance", "legacy"}:
            raise ValueError("Invalid CN data profile")
        if not get_strategy_service().patch_trading_config(
            strategy_id, {"cn_data_profile": profile}, user_id=g.user_id
        ):
            return jsonify(code=0, msg="Strategy not found", data=None), 404
        return jsonify(code=1, msg="success", data={"strategy_id": strategy_id, "data_profile": profile})
    except (ValueError, TypeError) as exc:
        return jsonify(code=0, msg=str(exc), data=None), 400


@kcpq_data_blp.route("/reference-sync", methods=["GET", "POST"])
@kcpq_data_blp.doc(
    requestBody={
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 120},
                        "schedule_enabled": {"type": "boolean"},
                    },
                }
            }
        }
    },
    parameters=[
        {"in": "query", "name": "job_id", "schema": {"type": "integer"}},
        {"in": "header", "name": "Idempotency-Key", "schema": {"type": "string", "maxLength": 120}},
    ],
)
@login_required
@admin_required
def global_reference_sync():
    from app.services.cn_reference_jobs import start_reference_job, reference_job_status
    from app.services.cn_reference_data import reference_timeline

    try:
        if request.method == "POST":
            payload = request.get_json(silent=True) or {}
            key = request.headers.get("Idempotency-Key") or payload.get("idempotency_key")
            job = start_reference_job(g.user_id, key, payload.get("schedule_enabled"))
            return jsonify(code=1, msg="success", data=job)
        job_id = int(request.args["job_id"]) if request.args.get("job_id") else None
        job = reference_job_status(g.user_id, job_id)
        if job_id and job is None:
            return jsonify(code=0, msg="Reference job not found", data=None), 404
        return jsonify(code=1, msg="success", data={"job": job, "factors": reference_timeline(latest_only=True)})
    except (ValueError, TypeError) as exc:
        return jsonify(code=0, msg=str(exc), data=None), 400
