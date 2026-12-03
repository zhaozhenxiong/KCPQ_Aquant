"""
中国A股数据源 — 多层 fallback

有 TWELVE_DATA_API_KEY:
  所有周期 → Twelve Data（主） → 腾讯日/周线 → yfinance → AkShare

无 API Key:
  分钟/小时 → yfinance → AkShare
  日/周线 → 腾讯 fqkline → yfinance → AkShare
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Dict, List, Any, Optional

from app.data_sources.base import BaseDataSource
from app.data_sources.local_cn_stock import LocalCNStockStore
from app.data_sources.tencent import (
    normalize_cn_code,
    fetch_quote,
    parse_quote_to_ticker,
    fetch_kline,
    tencent_kline_rows_to_dicts,
)
from app.data_sources.asia_stock_kline import (
    normalize_chart_timeframe,
    fetch_twelvedata_klines,
    fetch_yfinance_klines,
    fetch_akshare_minute_klines,
    fetch_akshare_weekly_klines,
)
from app.utils.logger import get_logger

logger = get_logger(__name__)


class CNStockDataSource(BaseDataSource):
    """A股数据源（TwelveData + Tencent + yfinance + AkShare）"""

    name = "CNStock/multi-source"

    def get_ticker(self, symbol: str) -> Dict[str, Any]:
        from app.services.cn_data_profiles import current_profile

        if current_profile() == "production":
            LocalCNStockStore().validate_symbol(symbol)
        code = normalize_cn_code(symbol)
        if os.getenv("KCPQ_CN_DATA_MODE", "local").strip().lower() == "local":
            from app.services.cn_execution_context import CNMarketObservationStore

            observation = CNMarketObservationStore().latest_observation(symbol)
            if observation:
                previous = observation.get("previous_close")
                return {
                    **observation,
                    "last": observation["price"],
                    "change": observation["price"] - previous if previous else 0,
                    "changePercent": (observation["price"] / previous - 1) * 100 if previous else 0,
                    "open": observation.get("open", 0),
                    "high": observation.get("high", 0),
                    "low": observation.get("low", 0),
                    "previousClose": previous or 0,
                    "symbol": code,
                    "timestamp": int(datetime.fromisoformat(observation["observed_at"]).timestamp()),
                }
            rows = LocalCNStockStore().get_kline(symbol, limit=1, adjust="")
            if rows:
                latest = rows[-1]
                previous = latest["previous_close"]
                return {
                    "last": latest["close"],
                    "change": latest["close"] - previous if previous is not None else None,
                    "changePercent": (latest["close"] / previous - 1) * 100 if previous is not None else None,
                    "high": latest["high"],
                    "low": latest["low"],
                    "open": latest["open"],
                    "previousClose": previous,
                    "previous_close_basis": latest.get("previous_close_basis"),
                    "name": "",
                    "symbol": code,
                    "dataDate": latest["date"],
                    "source": latest["source"],
                    "price_kind": "daily_close",
                    "data_kind": latest.get("data_kind", "historical"),
                    "available_at": latest.get("available_at"),
                    "delayed": True,
                }
            return {"last": 0, "symbol": code, "source": "local", "delayed": True}
        parts = fetch_quote(code)
        if not parts:
            return {"last": 0, "symbol": code}
        t = parse_quote_to_ticker(parts)
        return {
            "last": t.get("last", 0),
            "change": t.get("change", 0),
            "changePercent": t.get("changePercent", 0),
            "high": t.get("high", 0),
            "low": t.get("low", 0),
            "open": t.get("open", 0),
            "previousClose": t.get("previousClose", 0),
            "name": t.get("name", ""),
            "symbol": code,
            "source": t.get("source"),
            "data_kind": t.get("data_kind"),
            "observed_at": t.get("observed_at"),
            "available_at": t.get("available_at"),
            "timestamp": t.get("timestamp"),
            "delayed": t.get("delayed", True),
        }

    def get_kline(
        self,
        symbol: str,
        timeframe: str,
        limit: int,
        before_time: Optional[int] = None,
        after_time: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        from app.services.cn_data_profiles import current_profile

        if current_profile() == "production":
            return LocalCNStockStore().get_kline(
                symbol,
                timeframe=timeframe,
                limit=limit,
                before_time=before_time,
                after_time=after_time,
                adjust=os.getenv("KCPQ_CN_PRICE_ADJUST", ""),
            )
        code = normalize_cn_code(symbol)
        tf = normalize_chart_timeframe(timeframe)
        lim = max(int(limit or 300), 1)
        mode = os.getenv("KCPQ_CN_DATA_MODE", "local").strip().lower()
        if mode in {"local", "hybrid"}:
            rows = LocalCNStockStore().get_kline(
                symbol,
                timeframe=tf,
                limit=lim,
                before_time=before_time,
                after_time=after_time,
                adjust=os.getenv("KCPQ_CN_PRICE_ADJUST", ""),
            )
            if rows or mode == "local":
                return rows

        # Tier 1: Twelve Data (paid, most reliable)
        rows = fetch_twelvedata_klines(is_hk=False, tencent_code=code, timeframe=tf, limit=lim, before_time=before_time)
        if rows:
            return self.filter_and_limit(
                rows,
                limit=lim,
                before_time=before_time,
                after_time=after_time,
                truncate=(after_time is None),
            )

        # Tier 2: Tencent for daily/weekly (fast, free)
        if tf in ("1D", "1W"):
            tf_map = {"1D": "day", "1W": "week"}
            period = tf_map.get(tf, "day")
            raw_rows = fetch_kline(code, period=period, count=lim, adj="qfq")
            out = tencent_kline_rows_to_dicts(raw_rows)
            if out:
                return self.filter_and_limit(
                    out,
                    limit=lim,
                    before_time=before_time,
                    after_time=after_time,
                    truncate=(after_time is None),
                )

        # Tier 3: yfinance (works when Yahoo not rate-limited)
        rows = fetch_yfinance_klines(
            is_hk=False,
            tencent_code=code,
            timeframe=tf,
            limit=lim,
            before_time=before_time,
            after_time=after_time,
        )
        if rows:
            return self.filter_and_limit(
                rows,
                limit=lim,
                before_time=before_time,
                after_time=after_time,
                truncate=(after_time is None),
            )

        # Tier 4: AkShare (fragile overseas, last resort)
        if tf in ("1m", "5m", "15m", "30m", "1H", "4H"):
            rows = fetch_akshare_minute_klines(
                is_hk=False,
                tencent_code=code,
                timeframe=tf,
                limit=lim,
                before_time=before_time,
                after_time=after_time,
            )
        elif tf == "1W":
            rows = fetch_akshare_weekly_klines(is_hk=False, tencent_code=code, limit=lim, before_time=before_time)
        else:
            rows = []

        return self.filter_and_limit(
            rows,
            limit=lim,
            before_time=before_time,
            after_time=after_time,
            truncate=(after_time is None),
        )
