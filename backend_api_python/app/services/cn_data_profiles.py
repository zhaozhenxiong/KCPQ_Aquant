"""Server-owned warehouse routing for production and acceptance data."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import inspect
import os
from pathlib import Path

_profile = ContextVar("cn_data_profile", default=None)


def current_profile():
    value = _profile.get() or os.getenv("KCPQ_CN_DATA_PROFILE", "legacy")
    if value not in {"legacy", "production", "acceptance"}:
        raise ValueError("Invalid CN data profile")
    return value


def profile_path(profile=None):
    profile = profile or current_profile()
    if profile not in {"legacy", "production", "acceptance"}:
        raise ValueError("Invalid CN data profile")
    root = Path(__file__).resolve().parents[2] / "data"
    legacy = Path(
        os.getenv("KCPQ_CN_ACCEPTANCE_DB", "").strip()
        or os.getenv("KCPQ_CN_DATA_DB", "").strip()
        or root / "kcpq_cn_market.db"
    )
    production = Path(os.getenv("KCPQ_CN_PRODUCTION_DB", "").strip() or legacy.parent / "kcpq_cn_mainboard.db")
    return (production if profile == "production" else legacy).expanduser().resolve()


@contextmanager
def data_profile(profile):
    profile_path(profile)
    token = _profile.set(profile)
    try:
        yield
    finally:
        _profile.reset(token)


def strategy_data_profile(function):
    """Resolve persisted strategy configuration within the executing thread."""

    @wraps(function)
    def wrapped(*args, **kwargs):
        if os.getenv("KCPQ_CN_DATA_PROFILE", "legacy") != "production":
            return function(*args, **kwargs)
        from app.utils.db import get_db_connection

        if function.__name__ == "execute_virtual_signal_order":
            row = args[0] if args else kwargs["order_row"]
            strategy_id = int(row.get("strategy_id") or 0)
        else:
            strategy_id = int(kwargs.get("strategy_id") or args[1 if function.__name__ == "_run_strategy_loop" else 0])
        with get_db_connection() as db:
            cursor = db.cursor()
            cursor.execute("SELECT trading_config FROM qd_strategies_trading WHERE id=%s", (strategy_id,))
            row = cursor.fetchone() or {}
            cursor.close()
        import json

        config = row.get("trading_config") or {}
        if isinstance(config, str):
            config = json.loads(config)
        profile = config.get("cn_data_profile", "production")
        with data_profile(profile):
            result = function(*args, **kwargs)
        if inspect.isgenerator(result):
            return _profiled_generator(result, profile)
        return result

    return wrapped


def _profiled_generator(iterator, profile):
    """Restore routing for each cooperative scheduler step, then release it."""
    try:
        while True:
            with data_profile(profile):
                try:
                    delay = next(iterator)
                except StopIteration:
                    return
            yield delay
    finally:
        with data_profile(profile):
            iterator.close()


def warehouse_cache_identity():
    path = profile_path()
    versions = []
    for candidate in (path, Path(str(path) + "-wal")):
        try:
            stat = candidate.stat()
            versions.append(str(stat.st_mtime_ns))
        except FileNotFoundError:
            versions.append("missing")
    return str(path) + ":" + ":".join(versions)
