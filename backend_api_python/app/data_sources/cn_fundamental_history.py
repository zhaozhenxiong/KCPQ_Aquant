"""Dated A-share statements with conservative provider-revision availability.

AKShare returns the provider's latest report revisions. Imported observations
therefore retain the latest update date and explicitly report vintage coverage.
Verified original announcements and revisions can also enter through CSV.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import subprocess
import sys
from typing import Any, Mapping

import pandas as pd

from app.services.cn_market import canonical_cn_symbol

SOURCE = "akshare_cn_statements"


@lru_cache(maxsize=1)
def _history_calendar():
    import exchange_calendars as xcals

    return xcals.get_calendar("XSHG", start="1991-01-01")


def _number(row: Mapping[str, Any], *names: str) -> float | None:
    for name in names:
        try:
            number = float(row.get(name))
        except (TypeError, ValueError):
            continue
        if pd.notna(number) and abs(number) != float("inf"):
            return number
    return None


def _stamp(value: Any) -> pd.Timestamp | None:
    if value is None or str(value) in {"", "NaT", "nan", "None"}:
        return None
    stamp = pd.to_datetime(value, errors="coerce")
    if pd.isna(stamp):
        return None
    return stamp.tz_localize("Asia/Shanghai") if stamp.tzinfo is None else stamp.tz_convert("Asia/Shanghai")


def _available(row: Mapping[str, Any], collected_at: datetime) -> tuple[pd.Timestamp, pd.Timestamp | None, str]:
    announced = _stamp(row.get("NOTICE_DATE"))
    updated = _stamp(row.get("UPDATE_DATE"))
    # Latest-only tables cannot establish a historical revision's availability
    # without the provider's update timestamp, even when NOTICE_DATE exists.
    if updated is None:
        return pd.Timestamp(collected_at), announced, "observed_at_sync"
    effective = max(stamp for stamp in (announced, updated) if stamp is not None)
    if effective.time() == datetime.min.time():
        calendar = _history_calendar()
        session = calendar.date_to_session(effective.date() + timedelta(days=1), direction="next")
        effective = calendar.session_open(session)
        basis = "provider_update_next_session"
    else:
        basis = "provider_update_timestamp"
    return effective.tz_convert("UTC"), announced, basis


_STATEMENT_FETCH_SCRIPT = """
import contextlib
from datetime import date, datetime
import io
import json
import math
import sys
import akshare as ak
import pandas as pd


def safe(value):
    if value is None or value is pd.NaT or value is pd.NA:
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): safe(child) for key, child in value.items()}
    if isinstance(value, list):
        return [safe(child) for child in value]
    return value


try:
    methods = {'income': 'stock_profit_sheet_by_report',
               'balance': 'stock_balance_sheet_by_report',
               'cashflow': 'stock_cash_flow_sheet_by_report'}
    frames = {}
    with contextlib.redirect_stdout(io.StringIO()):
        for kind, name in methods.items():
            frame = getattr(ak, name + sys.argv[2])(symbol=sys.argv[1])
            frames[kind] = {'columns': [str(column) for column in frame.columns],
                            'records': safe(frame.to_dict('records'))}
    print(json.dumps({'frames': frames, 'provider_version': str(getattr(ak, '__version__', 'unknown'))},
                     default=str, allow_nan=False))
except Exception as exc:
    print(json.dumps({'error_type': type(exc).__name__[:80]}))
    raise SystemExit(2)
"""


def fetch_cn_statement_history(symbol: str, *, delisted: bool = False) -> tuple[dict[str, pd.DataFrame], str]:
    """Fetch all statements in one bounded interpreter, preserving their schema."""
    code = canonical_cn_symbol(symbol)
    provider_symbol = code[-2:] + code[:6]
    suffix = "_delisted_em" if delisted else "_em"
    try:
        process = subprocess.run(
            [sys.executable, "-c", _STATEMENT_FETCH_SCRIPT, provider_symbol, suffix],
            timeout=90, capture_output=True, text=True, check=False,
        )
    except subprocess.TimeoutExpired:
        raise TimeoutError("AKShare statement fetch exceeded 90 seconds") from None
    try:
        payload = json.loads(process.stdout)
        if process.returncode:
            error_type = str(payload.get("error_type", "ProviderError"))
            if not error_type.isidentifier() or len(error_type) > 80:
                error_type = "ProviderError"
            raise RuntimeError(f"AKShare statement fetch failed ({error_type})")
        frames = {
            kind: pd.DataFrame(payload["frames"][kind]["records"], columns=payload["frames"][kind]["columns"])
            for kind in ("income", "balance", "cashflow")
        }
        version = str(payload["provider_version"])[:120]
    except (ValueError, TypeError, KeyError):
        raise RuntimeError("Invalid AKShare statement subprocess response") from None
    return frames, version


def normalize_cn_statement_history(
    symbol: str,
    frames: Mapping[str, pd.DataFrame],
    *,
    provider_version: str,
    collected_at: datetime | None = None,
) -> list[dict[str, Any]]:
    """Build snapshots using only statement dependencies known at each event."""
    collected = collected_at or datetime.now(timezone.utc)
    collected = collected.replace(tzinfo=timezone.utc) if collected.tzinfo is None else collected
    events = []
    for kind, frame in frames.items():
        if frame is None or frame.empty:
            continue
        for row in frame.to_dict("records"):
            period = _stamp(row.get("REPORT_DATE"))
            if period is None:
                continue
            available, announced, basis = _available(row, collected)
            updated = _stamp(row.get("UPDATE_DATE"))
            if period.date() >= available.date() or (updated is not None and updated > pd.Timestamp(collected)):
                continue
            events.append((available, period.date(), kind, row, announced, basis))
    events.sort(key=lambda item: (item[0], item[1], item[2]))
    known: dict[Any, dict[str, dict]] = {}
    observations = []
    for available, period, kind, row, announced, basis in events:
        known.setdefault(period, {})[kind] = row
        # An older report correction can change the newest report's TTM.
        period = max(known)
        statements = known[period]
        income = statements.get("income", {})
        balance = statements.get("balance", {})
        cashflow = statements.get("cashflow", {})
        cumulative_income = _number(income, "PARENT_NETPROFIT", "NETPROFIT")
        cumulative_revenue = _number(income, "TOTAL_OPERATE_INCOME", "OPERATE_INCOME")
        previous_period = pd.Timestamp(period) - pd.offsets.QuarterEnd()
        previous = known.get(previous_period.date(), {}).get("income", {})
        income_previous = _number(previous, "PARENT_NETPROFIT", "NETPROFIT")
        revenue_previous = _number(previous, "TOTAL_OPERATE_INCOME", "OPERATE_INCOME")
        first_quarter = period.month == 3
        net_income = cumulative_income if first_quarter else _subtract(cumulative_income, income_previous)
        revenue = cumulative_revenue if first_quarter else _subtract(cumulative_revenue, revenue_previous)
        year_ago = period.replace(year=period.year - 1)
        previous_year = known.get(year_ago, {}).get("income", {})
        previous_annual = known.get(period.replace(year=period.year - 1, month=12, day=31), {}).get("income", {})
        if period.month == 12:
            ttm = cumulative_income
        else:
            ttm = _add_subtract(
                cumulative_income,
                _number(previous_annual, "PARENT_NETPROFIT", "NETPROFIT"),
                _number(previous_year, "PARENT_NETPROFIT", "NETPROFIT"),
            )
        equity = _number(balance, "TOTAL_PARENT_EQUITY", "TOTAL_EQUITY")
        # Paid-in monetary capital does not establish the number of shares.
        shares = _number(balance, "TOTAL_SHARES", "TOTAL_SHARE")
        debt_items = [_number(balance, name) for name in ("SHORT_LOAN", "LONG_LOAN", "BOND_PAYABLE", "LEASE_LIAB")]
        debt = _number(balance, "TOTAL_DEBT", "INTEREST_DEBT")
        if debt is None and all(value is not None for value in debt_items):
            debt = sum(debt_items)
        free_cash_flow_ytd = _subtract(_number(cashflow, "NETCASH_OPERATE"), _number(cashflow, "CONSTRUCT_LONG_ASSET"))
        previous_cashflow = known.get(previous_period.date(), {}).get("cashflow", {})
        previous_fcf = _subtract(_number(previous_cashflow, "NETCASH_OPERATE"), _number(previous_cashflow, "CONSTRUCT_LONG_ASSET"))
        free_cash_flow = free_cash_flow_ytd if first_quarter else _subtract(free_cash_flow_ytd, previous_fcf)
        previous_revenue = _number(previous_year, "TOTAL_OPERATE_INCOME", "OPERATE_INCOME")
        values = {
            "revenue": revenue,
            "net_income": net_income,
            "net_income_ttm": ttm,
            "book_value": _ratio(equity, shares),
            "shareholder_equity": equity,
            "total_debt": debt,
            "free_cash_flow": free_cash_flow,
            "shares_outstanding": shares,
            "market_cap": None,
            "pe_ratio": None,
            "pb_ratio": None,
            "return_on_equity": _ratio(ttm, equity),
            "revenue_growth": _ratio(cumulative_revenue, previous_revenue),
            "debt_to_equity": _ratio(debt, equity),
        }
        if values["revenue_growth"] is not None:
            values["revenue_growth"] -= 1
        if not any(value is not None for value in values.values()):
            continue
        observations.append({
            "market": "CNStock",
            "symbol": canonical_cn_symbol(symbol),
            "period_end": period,
            "available_at": available.tz_convert("Asia/Shanghai").date(),
            "available_time": available.isoformat(),
            "announced_at": announced.isoformat() if announced is not None else None,
            "collected_at": collected.isoformat(),
            "availability_status": basis,
            "frequency": "quarterly",
            "currency": "CNY",
            "source": SOURCE,
            "source_version": provider_version,
            "metadata": {
                "pointInTime": True,
                "observationType": "historical_report",
                "availabilitySource": basis,
                "vintageCoverage": "latest_provider_revision_only",
                "statementBasis": "consolidated_ytd_to_single_quarter",
                "freeCashFlowBasis": "single_quarter_operating_cash_less_capex",
                "revenueGrowthBasis": "year_on_year_cumulative_revenue",
                "ratioUnit": "fraction",
                "currencyUnit": "yuan",
                "shareUnit": "shares",
                "missingFields": [name for name, value in values.items() if value is None],
                "statementKinds": sorted(statements),
                "triggerStatement": kind,
                "triggerReportPeriod": str(row.get("REPORT_DATE")),
            },
            **values,
        })
    return observations


def _subtract(left: float | None, right: float | None) -> float | None:
    return left - right if left is not None and right is not None else None


def _add_subtract(current: float | None, annual: float | None, previous: float | None) -> float | None:
    return current + annual - previous if all(value is not None for value in (current, annual, previous)) else None


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    return numerator / denominator if numerator is not None and denominator not in (None, 0) else None
