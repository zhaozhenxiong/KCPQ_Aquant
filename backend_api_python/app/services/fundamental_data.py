"""Point-in-time fundamental observations and panel enrichment."""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping
from zoneinfo import ZoneInfo

import pandas as pd

from app.utils.db import get_db_connection
from app.utils.logger import get_logger

logger = get_logger(__name__)

FUNDAMENTAL_FIELDS = (
    "revenue",
    "net_income",
    "net_income_ttm",
    "book_value",
    "shareholder_equity",
    "total_debt",
    "free_cash_flow",
    "shares_outstanding",
    "market_cap",
    "pe_ratio",
    "pb_ratio",
    "return_on_equity",
    "revenue_growth",
    "debt_to_equity",
)

_ANALYSIS_FIELD_ALIASES = {
    "return_on_equity": "roe",
}

_ANALYSIS_FIELD_UNITS = {
    "revenue": "currency",
    "net_income": "currency",
    "net_income_ttm": "currency",
    "book_value": "currency_per_share",
    "shareholder_equity": "currency",
    "total_debt": "currency",
    "free_cash_flow": "currency",
    "shares_outstanding": "shares",
    "market_cap": "currency",
    "pe_ratio": "multiple",
    "pb_ratio": "multiple",
    "return_on_equity": "percent",
    "revenue_growth": "percent",
    "debt_to_equity": "multiple",
}


class FundamentalDataService:
    """Load only observations that were public at each simulated date."""

    @staticmethod
    @lru_cache(maxsize=1)
    def ensure_schema() -> None:
        with get_db_connection() as db:
            cur = db.cursor()
            for field in FUNDAMENTAL_FIELDS:
                cur.execute(
                    f"ALTER TABLE qd_fundamental_snapshots ADD COLUMN IF NOT EXISTS {field} DOUBLE PRECISION"
                )
            db.commit()
            cur.close()

    def enrich_panel(
        self,
        frames: Mapping[str, pd.DataFrame],
        members: list[dict],
    ) -> dict[str, pd.DataFrame]:
        self.ensure_schema()
        identities = {}
        for item in members:
            symbol = str(item.get("symbol") or "").upper()
            market = str(item.get("market") or "")
            key = str(item.get("key") or "")
            fundamental_market = str(item.get("underlying_market") or market)
            fundamental_symbol = str(item.get("underlying_symbol") or symbol).upper()
            identities[symbol] = (fundamental_market, fundamental_symbol)
            if key:
                identities[key] = (fundamental_market, fundamental_symbol)
        output = {}
        for key, frame in frames.items():
            market, symbol = identities.get(key, identities.get(str(key).upper(), ("", str(key))))
            output[key] = self.enrich_frame(
                market=market,
                symbol=symbol,
                frame=frame,
            )
        return output

    def enrich_frame(
        self, *, market: str, symbol: str, frame: pd.DataFrame, known_at: datetime | None = None,
    ) -> pd.DataFrame:
        if frame.empty or not market or not symbol:
            return frame
        dates = _frame_as_of_times(frame)
        try:
            if known_at:
                rows = self._load_rows(market, symbol, dates.max(), known_at=known_at)
            else:
                rows = self._load_rows(market, symbol, dates.max())
        except Exception as exc:
            logger.warning("fundamental point-in-time load failed market=%s symbol=%s: %s", market, symbol, exc)
            return frame
        if not rows:
            return frame
        enriched = frame.copy()
        visible = _visible_observations(rows)
        if not visible:
            return frame
        observations = pd.DataFrame(visible)
        observations["available_at"] = pd.to_datetime(observations["available_at"], utc=True).dt.tz_localize(None)
        observations = observations.set_index("available_at")
        for field in FUNDAMENTAL_FIELDS:
            source = observations[field] if field in observations.columns else pd.Series(index=observations.index, dtype=float)
            values = pd.to_numeric(source, errors="coerce")
            enriched[field] = values.reindex(dates, method="ffill").to_numpy()
        derived_market_cap = pd.to_numeric(enriched["close"], errors="coerce") * pd.to_numeric(
            enriched["shares_outstanding"], errors="coerce"
        )
        enriched["market_cap"] = derived_market_cap.where(derived_market_cap > 0).fillna(
            pd.to_numeric(enriched["market_cap"], errors="coerce")
        )
        for target, denominator in (("pe_ratio", "net_income_ttm"), ("pb_ratio", "shareholder_equity")):
            values = pd.to_numeric(enriched[denominator], errors="coerce")
            enriched[target] = (enriched["market_cap"] / values.where(values != 0)).where(
                values.notna(), enriched[target]
            )
        provenance = []
        for row in rows:
            metadata = _mapping_value(row.get("metadata_json"))
            provenance.append({"id": row.get("id"), "revision_id": row.get("revision_id"),
                "period_end": str(row["period_end"]), "source": row.get("source"),
                "available_at": str(row.get("available_time") or row["available_at"]),
                "content_hash": metadata.get("contentHash"), "announcement_id": metadata.get("announcementId"),
                "vintage_coverage": metadata.get("vintageCoverage")})
        if pd.to_numeric(enriched["shares_outstanding"], errors="coerce").notna().any():
            sources = sorted({str(value) for value in enriched.get("source", pd.Series(dtype=str)).dropna()})
            kinds = sorted({str(value) for value in enriched.get("data_kind", pd.Series(dtype=str)).dropna()})
            synthetic = "synthetic" in kinds or any(value.startswith("synthetic") for value in sources)
            provenance.append({"kind": "valuation_price_inputs", "sources": sources, "data_kinds": kinds,
                "basis": "frame_close_x_pit_shares", "usage": "simulation_valuation" if synthetic else "frame_valuation"})
        enriched.attrs["fundamental_provenance"] = provenance
        return enriched

    @staticmethod
    def _load_rows(market: str, symbol: str, end: Any, *, known_at: datetime | None = None) -> list[dict]:
        FundamentalDataService.ensure_schema()
        with get_db_connection() as db:
            cur = db.cursor()
            cur.execute(
                f"""
                SELECT id, period_end, available_at, available_time, availability_status,
                       revision_id, ingested_at, source, source_version, metadata_json, {', '.join(FUNDAMENTAL_FIELDS)}
                FROM qd_fundamental_snapshots
                WHERE market = ? AND symbol = ?
                  AND COALESCE(available_time, available_at::timestamp AT TIME ZONE 'UTC') <= ?
                  AND availability_status <> 'unknown'
                  AND ingested_at <= ?
                ORDER BY COALESCE(available_time, available_at::timestamp AT TIME ZONE 'UTC'),
                         period_end, ingested_at, id
                """,
                (market, symbol, _datetime_value(end), known_at or datetime.now(timezone.utc)),
            )
            rows = cur.fetchall() or []
            cur.close()
        return rows

    @staticmethod
    def upsert(payload: dict) -> None:
        """Append an immutable revision, replaying identical observations safely."""
        FundamentalDataService.ensure_schema()
        observation = _prepare_observation(payload)
        values = [observation.get(field) for field in FUNDAMENTAL_FIELDS]
        with get_db_connection() as db:
            cur = db.cursor()
            cur.execute(
                f"""
                INSERT INTO qd_fundamental_snapshots
                  (market, symbol, period_end, available_at, frequency, currency,
                   {', '.join(FUNDAMENTAL_FIELDS)}, source, source_version, metadata_json,
                   announced_at, available_time, collected_at, availability_status, revision_id)
                VALUES (?, ?, ?, ?, ?, ?, {', '.join(['?'] * len(FUNDAMENTAL_FIELDS))}, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (market, symbol, period_end, available_at, source, revision_id) DO NOTHING
                """,
                (
                    observation["market"], observation["symbol"], observation["period_end"],
                    observation["available_at"], observation["frequency"], observation["currency"],
                    *values, observation["source"], observation["source_version"],
                    json.dumps(observation["metadata"], ensure_ascii=False),
                    observation["announced_at"], observation["available_time"], observation["collected_at"],
                    observation["availability_status"], observation["revision_id"],
                ),
            )
            db.commit()
            cur.close()

    def coverage(self) -> dict[str, Any]:
        self.ensure_schema()
        with get_db_connection() as db:
            cur = db.cursor()
            cur.execute(
                """
                SELECT market, COUNT(*) AS observations, COUNT(DISTINCT symbol) AS symbols,
                       MIN(available_at) AS first_available_at, MAX(available_at) AS last_available_at,
                       MAX(ingested_at) AS last_ingested_at
                FROM qd_fundamental_snapshots
                GROUP BY market
                ORDER BY market
                """
            )
            rows = cur.fetchall() or []
            cur.close()
        return {
            "available": bool(rows),
            "fields": list(FUNDAMENTAL_FIELDS),
            "markets": rows,
        }

    def latest_for_analysis(
        self,
        *,
        market: str,
        symbol: str,
        as_of: date | None = None,
        max_age_seconds: int = 86_400,
        stale_report_days: int = 200,
    ) -> dict[str, Any] | None:
        """Return the newest persisted payload and its refresh state for AI analysis."""
        normalized_market = str(market or "").strip()
        normalized_symbol = _fundamental_symbol(normalized_market, symbol)
        if normalized_market not in {"USStock", "CNStock", "HKStock"} or not normalized_symbol:
            return None
        self.ensure_schema()
        now = datetime.now(timezone.utc)
        local_now = now.astimezone(ZoneInfo("Asia/Shanghai")) if normalized_market in {"CNStock", "HKStock"} else now
        cutoff = as_of or local_now.date()
        with get_db_connection() as db:
            cur = db.cursor()
            cur.execute(
                f"""
                SELECT period_end, available_at, frequency, currency,
                       {', '.join(FUNDAMENTAL_FIELDS)}, source, source_version,
                       metadata_json, ingested_at, available_time, announced_at, revision_id
                FROM qd_fundamental_snapshots
                WHERE market = ? AND symbol = ? AND available_at <= ?
                  AND COALESCE(available_time, available_at::timestamp AT TIME ZONE 'UTC') <= ?
                  AND availability_status <> 'unknown'
                ORDER BY CASE
                           WHEN jsonb_typeof(metadata_json -> 'analysisPayload') = 'object'
                            AND metadata_json -> 'analysisPayload' <> '{{}}'::jsonb
                           THEN 0 ELSE 1
                         END,
                         ingested_at DESC, available_at DESC, period_end DESC
                LIMIT 1
                """,
                (normalized_market, normalized_symbol, cutoff,
                 _as_of_time(cutoff, market=normalized_market) if as_of else now),
            )
            row = cur.fetchone()
            cur.close()
        if not row:
            return None

        row = dict(row)
        metadata = _mapping_value(row.get("metadata_json"))
        stored_payload = metadata.get("analysisPayload")
        has_provider_payload = isinstance(stored_payload, dict) and bool(stored_payload)
        payload = _json_safe(stored_payload) if has_provider_payload else {}
        if not isinstance(payload, dict):
            payload = {}

        source = str(payload.get("source") or row.get("source") or "local_snapshot")
        period_end = _date_value(row.get("period_end"))
        available_at = _date_value(row.get("available_at"))
        is_history = str(row.get("source") or "") in {"yfinance_quarterly", "akshare_cn_statements", "cninfo_original_filings"}
        field_metadata = dict(payload.get("field_metadata") or {})
        for field in FUNDAMENTAL_FIELDS:
            value = _finite_or_none(row.get(field))
            if value is None:
                continue
            analysis_key = _ANALYSIS_FIELD_ALIASES.get(field, field)
            if analysis_key not in payload or payload.get(analysis_key) is None:
                if is_history and field in {"return_on_equity", "revenue_growth"}:
                    value *= 100.0
                payload[analysis_key] = value
            field_metadata.setdefault(
                analysis_key,
                {
                    "source": str(row.get("source") or "local_snapshot"),
                    "unit": _ANALYSIS_FIELD_UNITS.get(field),
                    "period_type": str(row.get("frequency") or "snapshot"),
                    "period_end": period_end.isoformat() if period_end else None,
                    "as_of": available_at.isoformat() if available_at else None,
                    "currency": str(row.get("currency") or "") or None,
                },
            )
        payload["field_metadata"] = field_metadata
        payload["source"] = source

        ingested_at = _datetime_value(row.get("ingested_at"))
        now = datetime.now(timezone.utc)
        cache_age_seconds = max(0.0, (now - ingested_at).total_seconds()) if ingested_at else None
        report_age_days = (cutoff - period_end).days if period_end else None
        stale_reasons = []
        if cache_age_seconds is None or cache_age_seconds > max(60, int(max_age_seconds)):
            stale_reasons.append("snapshot_age")
        if report_age_days is None or report_age_days > max(1, int(stale_report_days)):
            stale_reasons.append("report_age")
        refresh_required = "snapshot_age" in stale_reasons

        data_quality = dict(payload.get("data_quality") or {})
        data_quality["storage"] = {
            "source": "qd_fundamental_snapshots",
            "persisted_source": str(row.get("source") or ""),
            "ingested_at": ingested_at.isoformat() if ingested_at else None,
            "available_at": available_at.isoformat() if available_at else None,
            "period_end": period_end.isoformat() if period_end else None,
            "cache_age_seconds": cache_age_seconds,
            "report_age_days": report_age_days,
            "fresh": not stale_reasons,
            "stale_reasons": stale_reasons,
            "refresh_required": refresh_required,
            "vintage_coverage": metadata.get("vintageCoverage"),
            "announcement_id": metadata.get("announcementId"),
            "content_hash": metadata.get("contentHash"),
            "source_url": metadata.get("sourceUrl"),
        }
        payload["data_quality"] = data_quality
        return {
            "payload": payload,
            "fresh": not stale_reasons,
            "has_provider_payload": has_provider_payload,
            "stale_reasons": stale_reasons,
            "refresh_required": refresh_required,
        }

    def persist_analysis_payload(self, *, market: str, symbol: str, raw: dict[str, Any]) -> dict[str, Any]:
        """Persist an externally collected analysis payload as the current snapshot."""
        normalized_market = str(market or "").strip()
        normalized_symbol = _fundamental_symbol(normalized_market, symbol)
        if normalized_market not in {"USStock", "CNStock", "HKStock"} or not normalized_symbol:
            raise ValueError("factor.fundamentalMarketUnsupported")
        if not isinstance(raw, dict) or not raw:
            raise ValueError("factor.fundamentalDataUnavailable")

        statements = raw.get("financial_statements") if isinstance(raw.get("financial_statements"), dict) else {}
        latest_quarter = statements.get("latest_quarter") if isinstance(statements.get("latest_quarter"), dict) else {}
        income = latest_quarter.get("income_statement") if isinstance(latest_quarter.get("income_statement"), dict) else {}
        balance = latest_quarter.get("balance_sheet") if isinstance(latest_quarter.get("balance_sheet"), dict) else {}
        cashflow = latest_quarter.get("cash_flow") if isinstance(latest_quarter.get("cash_flow"), dict) else {}
        if not any((income, balance, cashflow)):
            income = statements.get("income_statement") if isinstance(statements.get("income_statement"), dict) else {}
            balance = statements.get("balance_sheet") if isinstance(statements.get("balance_sheet"), dict) else {}
            cashflow = statements.get("cash_flow") if isinstance(statements.get("cash_flow"), dict) else {}
        collected_at = datetime.now(timezone.utc)
        local_collected = collected_at.astimezone(ZoneInfo("Asia/Shanghai")) if normalized_market in {"CNStock", "HKStock"} else collected_at
        today = local_collected.date()
        period_end = (
            latest_quarter.get("period_end")
            or income.get("latest_date")
            or balance.get("latest_date")
            or cashflow.get("latest_date")
            or today
        )
        values = {
            "revenue": income.get("total_revenue") if income.get("total_revenue") is not None else raw.get("revenue"),
            "net_income": income.get("net_income") if income.get("net_income") is not None else raw.get("net_income"),
            "net_income_ttm": raw.get("net_income_ttm") if raw.get("net_income_ttm") is not None else raw.get("trailing_net_income"),
            "book_value": raw.get("book_value"),
            "shareholder_equity": _first_present(
                raw.get("shareholder_equity"),
                balance.get("total_equity"),
                balance.get("stockholders_equity"),
            ),
            "total_debt": _first_present(raw.get("total_debt"), raw.get("debt"), balance.get("debt")),
            "free_cash_flow": cashflow.get("free_cash_flow") if cashflow.get("free_cash_flow") is not None else raw.get("free_cash_flow"),
            "shares_outstanding": raw.get("shares_outstanding"),
            "market_cap": raw.get("market_cap"),
            "pe_ratio": raw.get("pe_ratio"),
            "pb_ratio": raw.get("pb_ratio"),
            "return_on_equity": raw.get("return_on_equity") if raw.get("return_on_equity") is not None else raw.get("roe"),
            "revenue_growth": raw.get("revenue_growth"),
            "debt_to_equity": raw.get("debt_to_equity"),
        }
        usable = {key: _finite_or_none(value) for key, value in values.items()}
        if not any(value is not None for value in usable.values()):
            raise ValueError("factor.fundamentalDataUnavailable")
        payload = {
            "market": normalized_market,
            "symbol": normalized_symbol,
            "period_end": pd.Timestamp(period_end).date(),
            "available_at": today,
            "available_time": collected_at,
            "collected_at": collected_at,
            "availability_status": "observed_at_sync",
            "frequency": "quarterly" if latest_quarter else "snapshot",
            "currency": latest_quarter.get("currency") or (statements.get("_meta") or {}).get("currency") or "",
            "source": str(raw.get("source") or "market_data_collector")[:80],
            "source_version": today.isoformat(),
            "metadata": {
                "pointInTime": True,
                "availabilitySource": "observed_at_sync",
                "collectedAt": pd.Timestamp.now(tz="UTC").isoformat(),
                "periodBasis": "latest_reported_quarter" if latest_quarter else "provider_latest",
                "dataQuality": _json_safe(raw.get("data_quality") or {}),
                "identity": _json_safe(raw.get("identity") or {}),
                "analysisPayload": _json_safe(raw),
            },
            **usable,
        }
        self.upsert(payload)
        return payload

    def sync_current(self, *, market: str, symbol: str) -> dict[str, Any]:
        normalized_market = str(market or "").strip()
        normalized_symbol = _fundamental_symbol(normalized_market, symbol)
        if normalized_market not in {"USStock", "CNStock", "HKStock"} or not normalized_symbol:
            raise ValueError("factor.fundamentalMarketUnsupported")
        from app.services.market_data_collector import MarketDataCollector

        raw = MarketDataCollector()._fetch_fundamental_uncached(normalized_market, normalized_symbol) or {}
        return self.persist_analysis_payload(
            market=normalized_market,
            symbol=normalized_symbol,
            raw=raw,
        )

    def sync_history(self, *, market: str, symbol: str) -> dict[str, Any]:
        normalized_market = str(market or "").strip()
        normalized_symbol = _fundamental_symbol(normalized_market, symbol)
        if normalized_market not in {"USStock", "HKStock", "CNStock"} or not normalized_symbol:
            raise ValueError("factor.fundamentalHistoryMarketUnsupported")
        if normalized_market == "CNStock":
            return self._sync_cn_history(normalized_symbol)

        import yfinance as yf

        provider_symbol = _yfinance_history_symbol(normalized_market, normalized_symbol)
        ticker = yf.Ticker(provider_symbol)
        quote_currency, financial_currency = _ticker_currencies(ticker)
        income = ticker.quarterly_income_stmt
        balance = ticker.quarterly_balance_sheet
        cashflow = ticker.quarterly_cash_flow
        periods = sorted(
            {
                pd.Timestamp(column).tz_localize(None).normalize()
                for frame in (income, balance, cashflow)
                if frame is not None and not frame.empty
                for column in frame.columns
                if pd.Timestamp(column).date() <= date.today()
            }
        )
        if not periods:
            raise ValueError("factor.fundamentalDataUnavailable")

        earnings_dates = _earnings_dates(ticker)
        prices = ticker.history(
            start=(periods[0] + pd.Timedelta(days=1)).date().isoformat(),
            end=(date.today() + timedelta(days=1)).isoformat(),
            auto_adjust=False,
        )
        fx_prices = _currency_history(
            yf,
            financial_currency,
            quote_currency,
            start=(periods[0] + pd.Timedelta(days=1)).date(),
            end=date.today() + timedelta(days=1),
        )
        stored = 0
        stored_dates = []
        for index, period in enumerate(periods):
            available_at, availability_source = _availability_date(period, earnings_dates)
            revenue = _statement_value(income, period, "Total Revenue", "Revenue")
            net_income = _statement_value(
                income,
                period,
                "Net Income",
                "Net Income Common Stockholders",
            )
            quarters = periods[max(0, index - 3):index + 1]
            quarterly_income = [_statement_value(income, item, "Net Income", "Net Income Common Stockholders") for item in quarters]
            contiguous = len(quarters) == 4 and all(60 <= (right - left).days <= 120 for left, right in zip(quarters, quarters[1:]))
            net_income_ttm = sum(quarterly_income) if contiguous and all(value is not None for value in quarterly_income) else None
            year_ago = periods[index - 4] if index >= 4 else None
            previous_revenue = _statement_value(income, year_ago, "Total Revenue", "Revenue") if year_ago is not None else None
            revenue_growth = (
                revenue / previous_revenue - 1.0
                if revenue is not None and previous_revenue not in (None, 0)
                and 330 <= (period - year_ago).days <= 400 else None
            )
            equity = _statement_value(balance, period, "Stockholders Equity", "Total Equity Gross Minority Interest")
            debt = _statement_value(balance, period, "Total Debt")
            shares = _statement_value(
                balance,
                period,
                "Ordinary Shares Number",
                "Share Issued",
            ) or _statement_value(income, period, "Diluted Average Shares", "Basic Average Shares")
            free_cash_flow = _statement_value(cashflow, period, "Free Cash Flow")
            close = _close_as_of(prices, available_at)
            fx_rate = _close_as_of(fx_prices, available_at)
            conversion_required = bool(
                quote_currency and financial_currency and quote_currency != financial_currency
            )
            conversion_available = not conversion_required or fx_rate is not None
            if conversion_required and fx_rate is not None:
                revenue = _scale_value(revenue, fx_rate)
                net_income = _scale_value(net_income, fx_rate)
                net_income_ttm = _scale_value(net_income_ttm, fx_rate)
                equity = _scale_value(equity, fx_rate)
                debt = _scale_value(debt, fx_rate)
                free_cash_flow = _scale_value(free_cash_flow, fx_rate)
            market_cap = close * shares if close is not None and shares is not None else None
            if conversion_required and not conversion_available:
                market_cap = None
            annual_income = net_income_ttm if net_income_ttm is not None else net_income * 4.0 if net_income is not None else None
            roe = annual_income / equity if annual_income is not None and equity not in (None, 0.0) else None
            pe_ratio = market_cap / net_income_ttm if market_cap is not None and net_income_ttm not in (None, 0.0) else None
            pb_ratio = market_cap / equity if market_cap is not None and equity not in (None, 0.0) else None
            payload = {
                "market": normalized_market,
                "symbol": normalized_symbol,
                "period_end": period.date(),
                "available_at": available_at,
                "frequency": "quarterly",
                "currency": quote_currency or financial_currency,
                "revenue": revenue,
                "net_income": net_income,
                "net_income_ttm": net_income_ttm,
                "revenue_growth": revenue_growth,
                "book_value": equity / shares if equity is not None and shares not in (None, 0.0) else None,
                "shareholder_equity": equity,
                "total_debt": debt,
                "free_cash_flow": free_cash_flow,
                "shares_outstanding": shares,
                "market_cap": market_cap,
                "pe_ratio": pe_ratio,
                "pb_ratio": pb_ratio,
                "return_on_equity": roe,
                "debt_to_equity": debt / equity if debt is not None and equity not in (None, 0.0) else None,
                "source": "yfinance_quarterly",
                "source_version": date.today().isoformat(),
                "metadata": {
                    "pointInTime": True,
                    "availabilitySource": availability_source,
                    "marketCapMethod": "close_on_or_before_available_at_x_reported_shares",
                    "quoteCurrency": quote_currency or None,
                    "financialCurrency": financial_currency or None,
                    "financialToQuoteFxRate": fx_rate if conversion_required else 1.0,
                    "currencyConversion": (
                        "financial_to_quote"
                        if conversion_required and conversion_available
                        else "unavailable" if conversion_required else "not_required"
                    ),
                },
            }
            if any(_finite_or_none(payload.get(field)) is not None for field in FUNDAMENTAL_FIELDS):
                self.upsert(payload)
                stored += 1
                stored_dates.append(available_at)
        if not stored:
            raise ValueError("factor.fundamentalDataUnavailable")
        return {
            "market": normalized_market,
            "symbol": normalized_symbol,
            "providerSymbol": provider_symbol,
            "observations": stored,
            "firstAvailableAt": min(stored_dates).isoformat(),
            "lastAvailableAt": max(stored_dates).isoformat(),
        }


    def _sync_cn_history(self, symbol: str) -> dict[str, Any]:
        from app.data_sources.cn_fundamental_history import (
            fetch_cn_statement_history, normalize_cn_statement_history,
        )
        frames, version = fetch_cn_statement_history(symbol)
        observations = normalize_cn_statement_history(symbol, frames, provider_version=version)
        if not observations:
            raise ValueError("factor.fundamentalDataUnavailable")
        for observation in observations:
            self.upsert(observation)
        return {
            "market": "CNStock", "symbol": observations[0]["symbol"],
            "observations": len(observations),
            "firstAvailableAt": min(item["available_at"] for item in observations).isoformat(),
            "lastAvailableAt": max(item["available_at"] for item in observations).isoformat(),
            "source": "akshare_cn_statements", "sourceVersion": version,
            "vintageCoverage": "latest_provider_revision_only",
            "fields": list(FUNDAMENTAL_FIELDS),
        }


def _fundamental_symbol(market: str, symbol: Any) -> str:
    normalized = str(symbol or "").strip().upper()
    if market == "CNStock" and normalized:
        from app.services.cn_market import canonical_cn_symbol
        return canonical_cn_symbol(normalized)
    return normalized


def _frame_as_of_times(frame: pd.DataFrame) -> pd.DatetimeIndex:
    """Evaluate completed bars at their explicit availability, preserving labels."""
    labels = pd.DatetimeIndex(pd.to_datetime(frame.index, utc=True))
    effective = list(labels)
    current = pd.Timestamp.now(tz="UTC")
    for column in ("closed_at", "available_at"):
        if column not in frame:
            continue
        for position, value in enumerate(frame[column]):
            number = _finite_or_none(value)
            if number is not None:
                try:
                    stamp = pd.to_datetime(number, unit="ms" if abs(number) > 10_000_000_000 else "s", utc=True)
                except (ValueError, OverflowError):
                    continue
            else:
                parsed = _datetime_value(value)
                stamp = pd.Timestamp(parsed) if parsed is not None else None
            if stamp is not None and labels[position] <= stamp <= current:
                effective[position] = max(effective[position], stamp)
    return pd.DatetimeIndex(effective).tz_localize(None)


def _as_of_time(value: Any, *, market: str = "") -> datetime:
    stamp = pd.Timestamp(value)
    if isinstance(value, date) and not isinstance(value, datetime):
        stamp = stamp.tz_localize("Asia/Shanghai" if market in {"CNStock", "HKStock"} else "UTC")
        stamp += pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)
    return _datetime_value(stamp)


def _prepare_observation(payload: dict) -> dict[str, Any]:
    observation = dict(payload)
    market = str(payload.get("market") or "").strip()
    symbol = str(payload.get("symbol") or "").strip().upper()
    if market not in {"USStock", "HKStock", "CNStock"} or not symbol:
        raise ValueError("factor.fundamentalMarketUnsupported")
    if market == "CNStock":
        from app.services.cn_market import canonical_cn_symbol
        symbol = canonical_cn_symbol(symbol)
    period = _date_value(payload.get("period_end"))
    available_date = _date_value(payload.get("available_at"))
    timestamps = {key: _datetime_value(payload.get(key)) for key in ("available_time", "announced_at", "collected_at")}
    for key, value in timestamps.items():
        if payload.get(key) not in (None, "") and value is None:
            raise ValueError("factor.fundamentalAvailabilityInvalid")
    available_time = timestamps["available_time"]
    availability_zone = ZoneInfo("Asia/Shanghai") if market in {"CNStock", "HKStock"} else timezone.utc
    precise_date = available_time.astimezone(availability_zone).date() if available_time else None
    status = str(payload.get("availability_status") or ("timestamp" if available_time else "legacy_date"))
    if status == "unknown" and available_date is None and available_time is None:
        available_date = datetime.now(timezone.utc).date()
    if period is None or (available_date is None and available_time is None):
        raise ValueError("factor.fundamentalAvailabilityRequired")
    if available_date and precise_date and available_date != precise_date:
        raise ValueError("factor.fundamentalAvailabilityInvalid")
    available_date = available_date or precise_date
    if status not in {"legacy_date", "timestamp", "unknown", "observed_at_sync", "provider_update_next_session", "provider_update_timestamp",
                      "publication_next_session", "original_publication_timestamp", "issuer_mirror_next_session", "observed_original_copy", "observed_correction"}:
        raise ValueError("factor.fundamentalAvailabilityInvalid")
    announced = timestamps["announced_at"]
    if available_date < period or (precise_date and precise_date < period):
        raise ValueError("factor.fundamentalAvailabilityInvalid")
    if announced and announced.astimezone(availability_zone).date() > available_date:
        raise ValueError("factor.fundamentalAvailabilityInvalid")
    if announced and available_time and announced > available_time:
        raise ValueError("factor.fundamentalAvailabilityInvalid")
    if announced and available_time is None:
        # A known same-day announcement cannot become visible at midnight.
        midnight = datetime.combine(available_date, datetime.min.time(), availability_zone)
        available_time = max(announced, midnight).astimezone(timezone.utc)
        if status == "legacy_date":
            status = "timestamp"
    metadata = _mapping_value(payload.get("metadata"))
    metadata["availabilityPrecision"] = "timestamp" if available_time else "date"
    observation.update({
        "market": market, "symbol": symbol, "period_end": period,
        "available_at": available_date, "available_time": available_time,
        "announced_at": announced,
        "collected_at": timestamps["collected_at"] or datetime.now(timezone.utc),
        "availability_status": status, "frequency": str(payload.get("frequency") or "quarterly"),
        "currency": str(payload.get("currency") or ("CNY" if market == "CNStock" else "")),
        "source": str(payload.get("source") or "manual"),
        "source_version": str(payload.get("source_version") or ""), "metadata": metadata,
        **{field: _finite_or_none(payload.get(field)) for field in FUNDAMENTAL_FIELDS},
    })
    identity = {key: observation[key] for key in (
        "market", "symbol", "period_end", "available_at", "available_time", "announced_at",
        "availability_status", "frequency", "currency", "source", *FUNDAMENTAL_FIELDS,
    )}
    if observation["source"] == "cninfo_original_filings":
        identity["source_version"] = observation["source_version"]
        identity["archive_provenance"] = {key: metadata.get(key) for key in (
            "announcementId", "contentHash", "componentDocuments", "componentAvailability", "fieldEvidence",
            "sharesRevision", "valuationPrice", "vintageCoverage",
        )}
    observation["revision_id"] = hashlib.sha256(
        json.dumps(_json_safe(identity), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    metadata["missingFields"] = [field for field in FUNDAMENTAL_FIELDS if observation[field] is None]
    return observation


def _visible_observations(rows: list[dict]) -> list[dict]:
    """Select the latest report at every event, retaining its latest revision."""
    events = []
    for sequence, row in enumerate(rows):
        if row.get("availability_status") == "unknown":
            continue
        stamp = _datetime_value(row.get("available_time") or row["available_at"])
        events.append((stamp, str(row["period_end"]), sequence, row))
    events.sort(key=lambda item: item[:3])
    known = {}
    output = {}
    for stamp, period, sequence, row in events:
        known[period] = row
        visible = dict(known[max(known)])
        visible["available_at"] = stamp
        output[stamp] = visible
    return list(output.values())


def _yfinance_history_symbol(market: str, symbol: str) -> str:
    normalized = str(symbol or "").strip().upper()
    if market != "HKStock":
        return normalized
    if normalized.endswith(".HK"):
        normalized = normalized[:-3]
    if normalized.startswith("HK") and normalized[2:].isdigit():
        normalized = normalized[2:]
    if normalized.isdigit():
        return f"{str(int(normalized)).zfill(4)}.HK"
    return normalized


def _ticker_currencies(ticker: Any) -> tuple[str, str]:
    try:
        info = ticker.get_info()
    except Exception:
        try:
            info = ticker.info
        except Exception:
            info = {}
    info = info if isinstance(info, dict) else {}
    return (
        str(info.get("currency") or "").strip().upper(),
        str(info.get("financialCurrency") or info.get("financial_currency") or "").strip().upper(),
    )


def _currency_history(
    yf: Any,
    financial_currency: str,
    quote_currency: str,
    *,
    start: date,
    end: date,
) -> pd.DataFrame:
    if not financial_currency or not quote_currency or financial_currency == quote_currency:
        return pd.DataFrame()
    try:
        frame = yf.download(
            f"{financial_currency}{quote_currency}=X",
            start=start.isoformat(),
            end=end.isoformat(),
            auto_adjust=False,
            progress=False,
            threads=False,
        )
    except Exception:
        return pd.DataFrame()
    if frame is None or frame.empty:
        return pd.DataFrame()
    if isinstance(frame.columns, pd.MultiIndex):
        close_columns = [item for item in frame.columns if str(item[0]).lower() == "close"]
        if not close_columns:
            return pd.DataFrame()
        return pd.DataFrame({"Close": frame[close_columns[0]]}, index=frame.index)
    return frame if "Close" in frame.columns else pd.DataFrame()


def _scale_value(value: float | None, rate: float) -> float | None:
    return value * rate if value is not None else None


def _mapping_value(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}


def _first_present(*values: Any) -> Any:
    return next((value for value in values if value is not None), None)


def _date_value(value: Any) -> date | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        stamp = pd.Timestamp(value)
        return None if pd.isna(stamp) else stamp.date()
    except (TypeError, ValueError, OverflowError):
        return None


def _datetime_value(value: Any) -> datetime | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        stamp = pd.Timestamp(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if pd.isna(stamp):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    else:
        stamp = stamp.tz_convert("UTC")
    return stamp.to_pydatetime().astimezone(timezone.utc)


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if value == value and abs(value) != float("inf") else None
    if isinstance(value, Mapping):
        return {str(key): _json_safe(child) for key, child in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(child) for child in value]
    if isinstance(value, (date, datetime, pd.Timestamp)):
        return pd.Timestamp(value).isoformat()
    finite = _finite_or_none(value)
    if finite is not None:
        return finite
    return str(value)


def _finite_or_none(value: Any) -> float | None:
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _statement_value(frame: pd.DataFrame, period: pd.Timestamp, *names: str) -> float | None:
    if frame is None or frame.empty:
        return None
    column = next(
        (
            item for item in frame.columns
            if pd.Timestamp(item).tz_localize(None).normalize() == period
        ),
        None,
    )
    if column is None:
        return None
    for name in names:
        if name in frame.index:
            value = _finite_or_none(frame.loc[name, column])
            if value is not None:
                return value
    return None


def _earnings_dates(ticker: Any) -> list[date]:
    try:
        values = ticker.get_earnings_dates(limit=32)
    except Exception:
        return []
    if values is None or values.empty:
        return []
    return sorted({pd.Timestamp(item).date() for item in values.index})


def _availability_date(period: pd.Timestamp, earnings_dates: list[date]) -> tuple[date, str]:
    period_date = period.date()
    candidates = [item for item in earnings_dates if period_date < item <= period_date + timedelta(days=120)]
    if candidates:
        # Date-only observations cannot safely enter a pre-open handler on the
        # earnings day: US companies commonly report after the market closes.
        return candidates[0] + timedelta(days=1), "reported_earnings_date"
    conservative_date = period_date + timedelta(days=91)
    if conservative_date <= date.today():
        return conservative_date, "conservative_91_day_lag"
    return date.today(), "observed_at_sync"


def _close_as_of(prices: pd.DataFrame, available_at: date) -> float | None:
    if prices is None or prices.empty or "Close" not in prices.columns:
        return None
    index = pd.DatetimeIndex(prices.index)
    if index.tz is not None:
        index = index.tz_localize(None)
    visible = prices.copy()
    visible.index = index
    visible = visible.loc[visible.index.normalize() <= pd.Timestamp(available_at)]
    if visible.empty:
        return None
    return _finite_or_none(visible["Close"].iloc[-1])


_service: FundamentalDataService | None = None


def get_fundamental_data_service() -> FundamentalDataService:
    global _service
    if _service is None:
        _service = FundamentalDataService()
    return _service
