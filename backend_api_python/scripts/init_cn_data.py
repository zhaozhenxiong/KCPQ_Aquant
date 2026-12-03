"""Initialize, inspect, or import the KCPQ offline A-share database."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.data_sources.local_cn_stock import LocalCNStockStore
from app.services.cn_market import price_limit_values

DEMO_SYMBOLS = (
    ("600519.SH", "离线样本酒业", 20.0),
    ("000001.SZ", "离线样本银行", 10.0),
    ("830799.BJ", "离线样本制造", 8.0),
)


def default_demo_end_date(now: datetime | None = None) -> str:
    from app.services.market_schedule import latest_completed_session

    configured = os.getenv("KCPQ_DEMO_END_DATE", "").strip()
    if configured:
        return configured
    return latest_completed_session("CNStock", now or datetime.now(timezone.utc)).date().isoformat()


def seed_demo(store: LocalCNStockStore, days: int, end_date: str) -> int:
    import exchange_calendars as xcals

    calendar = xcals.get_calendar("XSHG")
    sessions = calendar.sessions_in_range("2020-01-01", end_date)[-days:]
    if len(sessions) < days:
        raise ValueError("Not enough exchange sessions for the requested demo")
    total = 0
    for symbol_index, (symbol, name, base) in enumerate(DEMO_SYMBOLS):
        previous = base
        rows = []
        for index, session in enumerate(sessions):
            day = session.date().isoformat()
            close = round(base * (1 + 0.015 * math.sin((index + symbol_index * 7) / 9)), 2)
            row = {
                "day": day,
                "open": round(previous * 1.001, 2),
                "high": round(max(previous, close) * 1.01, 2),
                "low": round(min(previous, close) * 0.99, 2),
                "close": close,
                "previous_close": previous,
                "volume": 100_000 + index * 100,
                "amount": close * (100_000 + index * 100),
                "name": name,
                "source": "synthetic-demo",
            }
            rows.append(row)
            previous = close
        if len(rows) >= 6:
            rows[-5].update({"suspended": True, "volume": 0, "amount": 0})
            prior_close = rows[-5]["previous_close"]
            upper, _ = price_limit_values(symbol, rows[-4]["day"], prior_close)
            if symbol != "830799.BJ":
                rows[-4].update({"open": upper, "high": upper, "low": upper, "close": upper})
            rows[-3]["is_st"] = symbol == "600519.SH"
        total += store.write_bars(rows, symbol=symbol, source="synthetic-demo")
    return total


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", help="SQLite path; defaults to KCPQ_CN_DATA_DB or backend data directory")
    parser.add_argument("--demo", action="store_true", help="Write clearly labelled deterministic synthetic bars")
    parser.add_argument("--csv", type=Path, help="Import English or Chinese OHLCV CSV columns")
    parser.add_argument("--symbol", help="Symbol override for CSV files without a code column")
    parser.add_argument("--source", default="csv", help="Provenance identifier for CSV imports")
    parser.add_argument("--days", type=int, default=160)
    parser.add_argument("--end-date", default=None, help="Defaults to KCPQ_DEMO_END_DATE or the latest completed CN session")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--online", action="store_true", help="Import explicitly requested AKShare history")
    parser.add_argument("--start-date", help="Online import start date YYYY-MM-DD")
    parser.add_argument("--timeframe", default="1d", help="1d, 1m, 5m, 15m, 30m or 1h")
    parser.add_argument("--batch-key", help="Stable import key for idempotent retries")
    parser.add_argument("--full", action="store_true", help="Re-fetch the full requested interval")
    args = parser.parse_args()
    if not any((args.demo, args.csv, args.status, args.online)):
        parser.error("choose --demo, --csv, or --status")
    store = LocalCNStockStore(args.db)
    if args.online:
        import uuid
        from app.services.cn_market_import import import_symbol

        if not args.symbol or not args.start_date or not args.end_date:
            parser.error("--online requires --symbol, --start-date and --end-date")
        result = import_symbol(store, symbol=args.symbol, timeframe=args.timeframe,
                               start_date=args.start_date, end_date=args.end_date,
                               batch_key=args.batch_key or uuid.uuid4().hex, incremental=not args.full)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result["status"] == "failed":
            return 1
    if args.demo:
        written = seed_demo(store, args.days, args.end_date or default_demo_end_date())
        print(json.dumps({"demo_rows_written": written, "data_kind": "synthetic"}, ensure_ascii=False))
    if args.csv:
        print(json.dumps(store.import_csv(args.csv, symbol=args.symbol, source=args.source, timeframe=args.timeframe), ensure_ascii=False, indent=2))
    if args.status or args.demo:
        print(json.dumps(store.coverage(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
