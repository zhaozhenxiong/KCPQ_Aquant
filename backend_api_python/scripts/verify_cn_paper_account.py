"""Run a labeled synthetic paper-account acceptance flow on the real clock.

Use a local KCPQ HTTP endpoint and QD_TEST_POSTGRES_DSN for read-only account
evidence. Orders are created by the deployed strategy and executed by its worker.
The state file contains identifiers and accounting evidence, never credentials.
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg2
from psycopg2.extras import RealDictCursor
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.market_schedule import is_equity_market_open, latest_completed_session


STRATEGY_SOURCE = '''"""Synthetic wall-clock A-share accounting acceptance.
Schedules one 100-share buy, a same-day sell attempt, and a later-session exit.
Inputs and prices are synthetic. This strategy validates paper accounting.
"""
PERSIST_RUNTIME_STATE = True
DIRECTION_MODE = "long_only"

def initialize(context):
    g.symbol = "CNStock:600001.SH"
    g.buy_date = ""
    g.buy_ref = ""
    context.set_universe([g.symbol])
    context.subscribe(frequency="1d")
    context.set_warmup(1)
    run_daily(buy_once, time="09:40")
    run_daily(attempt_same_day_sale, time="09:45")
    run_daily(exit_later_session, time="09:50")

def buy_once(context, data):
    if get_position(g.symbol).amount > 0:
        observe_purchase(context)
        return
    if g.buy_date:
        return
    if g.buy_ref and get_order_status(g.buy_ref)["status"] in ("unknown", "queued", "deferred", "submitted", "open", "partial"):
        return
    g.buy_ref = order_target(g.symbol, 100, reason="synthetic_wall_clock_buy",
                            client_order_id="synthetic-buy-" + context.current_dt.date().isoformat())

def observe_purchase(context):
    position = get_position(g.symbol)
    if position.amount > 0 and position.last_buy_date:
        g.buy_date = position.last_buy_date

def attempt_same_day_sale(context, data):
    observe_purchase(context)
    if g.buy_date == context.current_dt.date().isoformat() and get_position(g.symbol).amount > 0:
        order_target(g.symbol, 0, reason="synthetic_wall_clock_t_plus_one",
                     client_order_id="synthetic-t1-" + g.buy_date)

def exit_later_session(context, data):
    observe_purchase(context)
    if g.buy_date and g.buy_date < context.current_dt.date().isoformat() and get_position(g.symbol).amount > 0:
        order_target(g.symbol, 0, reason="synthetic_wall_clock_later_sale",
                     client_order_id="synthetic-exit-" + context.current_dt.date().isoformat())
'''


class AcceptanceRun:
    def __init__(self, base_url: str, state_path: Path, worker_container: str = ""):
        self.base_url = base_url.rstrip("/")
        self.state_path = state_path
        self.session = requests.Session()
        self.worker_container = worker_container
        self.state = (
            json.loads(state_path.read_text())
            if state_path.exists()
            else {
                "name": "KCPQ synthetic wall-clock acceptance " + uuid4().hex[:10],
                "data_kind": "synthetic",
                "clock_mode": "wall_clock",
                "status": "initializing",
            }
        )
        self.save()

    def save(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state, ensure_ascii=False, indent=2, default=str) + "\n")
        temporary.replace(self.state_path)

    def request(self, method: str, path: str, **kwargs):
        if path.startswith('/api/kcpq/data/'):
            key = 'params' if method == 'GET' else 'data' if 'files' in kwargs else 'json'
            kwargs[key] = {**kwargs.get(key, {}), 'data_profile': 'acceptance'}
        response = self.session.request(method, self.base_url + path, timeout=30, **kwargs)
        if response.status_code == 401:
            self.login()
            response = self.session.request(method, self.base_url + path, timeout=30, **kwargs)
        payload = response.json()
        if not response.ok or payload.get("code") != 1:
            raise RuntimeError(f"{method} {path} failed ({response.status_code}): {payload.get('msg')}")
        return payload.get("data")

    def login(self):
        response = self.session.post(
            self.base_url + "/api/auth/local-auto-login",
            json={"client_type": "mobile"},
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()["data"]
        self.session.headers.update({"Authorization": "Bearer " + data["token"], "X-App-Timezone": "Asia/Shanghai"})
        self.user_id = int(data["userinfo"]["id"])
        timezone_name = data["userinfo"].get("timezone") or os.getenv("TZ", "UTC")
        if timezone_name != "Asia/Shanghai":
            raise RuntimeError("Acceptance strategy requires the account runtime timezone Asia/Shanghai")

    def setup(self):
        self.login()
        self.seed_completed_history()
        if not self.state.get("source_id"):
            sources = self.request("GET", "/api/strategies/script-sources")["items"]
            source = next((item for item in sources if item["name"] == self.state["name"]), None)
            source = source or self.request(
                "POST",
                "/api/strategies/script-sources/create",
                json={
                    "name": self.state["name"],
                    "code": STRATEGY_SOURCE,
                    "description": "Synthetic-input real-clock paper accounting acceptance",
                    "status": "ready",
                },
            )
            self.state["source_id"] = source["id"]
            self.save()
        if not self.state.get("strategy_id"):
            deployments = self.request("GET", "/api/strategies")
            strategy = next((item for item in deployments if item["strategy_name"] == self.state["name"]), None)
            strategy = strategy or self.request(
                "POST",
                "/api/strategies",
                json={
                    "sourceId": self.state["source_id"],
                    "name": self.state["name"],
                    "initialCapital": 10000,
                    "executionMode": "signal",
                },
            )
            self.state["strategy_id"] = strategy["id"]
            self.save()
        strategy_id = self.state["strategy_id"]
        strategy = self.request("GET", f"/api/strategies/{strategy_id}")
        if strategy["execution_mode"] != "signal":
            raise RuntimeError("Acceptance deployment must use signal execution")
        if strategy["status"] != "running":
            self.request("POST", f"/api/strategies/{strategy_id}/start", json={})

    def tick(self):
        now = datetime.now(ZoneInfo("Asia/Shanghai"))
        if is_equity_market_open("CNStock"):
            report = self.request(
                "POST",
                "/api/kcpq/data/observations",
                json={
                    "rows": [
                        {
                            "symbol": "600001.SH",
                            "price": 10,
                            "observed_at": now.isoformat(),
                            "source": "synthetic-wall-clock-acceptance",
                            "data_kind": "synthetic",
                            "status": {"suspended": False, "is_st": False, "limit_up_price": 11, "limit_down_price": 9},
                        }
                    ]
                },
            )
            if report["rows_rejected"]:
                raise RuntimeError("Synthetic observation import rejected")
            day = now.date().isoformat()
            self.state.setdefault("feed_sessions", {}).setdefault(
                day, {"price": 10, "first_observed_at": now.isoformat()}
            )
            self.state["feed_sessions"][day]["last_observed_at"] = now.isoformat()
        self.import_completed_feed_sessions(now)
        strategy_id = int(self.state["strategy_id"])
        strategy = self.request('GET', f'/api/strategies/{strategy_id}')
        if strategy['status'] in {'stopped','failed'}:
            self.request('POST',f'/api/strategies/{strategy_id}/start',json={})
        with psycopg2.connect(os.environ["QD_TEST_POSTGRES_DSN"]) as database:
            with database.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    "SELECT * FROM qd_strategy_virtual_accounts WHERE strategy_id=%s AND user_id=%s",
                    (strategy_id, self.user_id),
                )
                account = cursor.fetchone()
                cursor.execute(
                    "SELECT * FROM qd_strategy_virtual_orders WHERE strategy_id=%s AND user_id=%s ORDER BY id",
                    (strategy_id, self.user_id),
                )
                orders = cursor.fetchall()
                cursor.execute("SELECT * FROM strategy_order_fills WHERE strategy_id=%s ORDER BY id", (strategy_id,))
                fills = cursor.fetchall()
                cursor.execute(
                    "SELECT * FROM qd_strategy_virtual_positions WHERE strategy_id=%s AND user_id=%s",
                    (strategy_id, self.user_id),
                )
                positions = cursor.fetchall()
        self.state.update(
            {
                "checked_at": now.isoformat(),
                "account": account,
                "orders": orders,
                "fills": fills,
                "positions": positions,
            }
        )
        buys = [fill for fill in fills if fill["side"] == "buy"]
        sales = [fill for fill in fills if fill["side"] == "sell"]
        rejections = [order for order in orders if order["reason"] == "t_plus_one_sellable_unavailable"]
        expected_cash = 10000 + sum(
            (1 if fill["side"] == "sell" else -1) * float(fill["notional"]) - float(fill["fee"]) for fill in fills
        )
        if account and abs(float(account["cash_balance"]) - expected_cash) > 1e-6:
            raise RuntimeError("PostgreSQL cash reconciliation failed")
        if buys and not sales:
            if len(positions) != 1 or float(positions[0]["size"]) != 100:
                raise RuntimeError("Confirmed paper purchase must retain exactly 100 shares")
            buy_day = local_date(buys[0]["filled_at"])
            if now.date() == buy_day and float(positions[0]["sellable_size"]) != 0:
                raise RuntimeError("Newly purchased shares must have zero same-day sellable quantity")
            self.state["buy_assertions"] = {"quantity": 100, "checked_at": now.isoformat()}
            restart = self.state.get("worker_restart_after_buy", {})
            if self.worker_container and restart.get("status") != "complete":
                self.state["worker_restart_after_buy"] = {
                    "container": self.worker_container,
                    "requested_at": now.isoformat(),
                    "status": "requested",
                }
                self.save()
                subprocess.run(
                    ["docker", "restart", self.worker_container],
                    check=True,
                    timeout=60,
                    capture_output=True,
                )
                self.state["worker_restart_after_buy"].update(
                    {
                        "status": "complete",
                        "completed_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
                    }
                )
        if buys and sales and rejections and not positions:
            if len(buys) != 1 or len(sales) != 1:
                raise RuntimeError("Expected exactly one paper buy and one later-session sale")
            buy_day = local_date(buys[0]["filled_at"])
            sale_day = local_date(sales[0]["filled_at"])
            if sale_day <= buy_day:
                raise RuntimeError("Sale must fill on a later actual exchange session")
            if any(fill["fee_ccy"] != "CNY" for fill in fills):
                raise RuntimeError("Paper fill fees must be denominated in CNY")
            if not any(local_date(order["created_at"]) == buy_day for order in rejections):
                raise RuntimeError("T+1 rejection must be observed on the actual purchase date")
            if self.worker_container and self.state.get("worker_restart_after_buy", {}).get("status") != "complete":
                raise RuntimeError("Requested worker restart evidence is incomplete")
            self.state["status"] = "passed"
            self.state["reconciliation"] = "passed"
            self.request("POST", f"/api/strategies/{strategy_id}/stop", json={})
        else:
            self.state["status"] = "waiting_for_later_session_sale" if buys else "waiting_for_session_buy"
        self.state.pop("last_error", None)
        self.save()
        return self.state["status"]

    def import_completed_feed_sessions(self, now):
        completed_day = latest_completed_session("CNStock", now, data_delay_minutes=0).date().isoformat()
        for day, feed in self.state.get("feed_sessions", {}).items():
            if day > completed_day or feed.get("daily_bar_imported"):
                continue
            midnight = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo("Asia/Shanghai"))
            previous = self.request(
                "GET",
                "/api/kcpq/data/klines",
                params={
                    "symbol": "600001.SH",
                    "timeframe": "1d",
                    "limit": 1,
                    "before_time": int(midnight.timestamp()),
                },
            )
            price = feed["price"]
            content = io.StringIO()
            writer = csv.writer(content)
            writer.writerow(["date", "open", "high", "low", "close", "volume", "amount", "previous_close"])
            writer.writerow([day, price, price, price, price, 0, 0, previous[-1]["close"] if previous else price])
            self.request(
                "POST",
                "/api/kcpq/data/import",
                data={
                    "symbol": "600001.SH",
                    "timeframe": "1d",
                    "source": "synthetic-wall-clock-acceptance",
                },
                files={"file": ("synthetic-completed-session.csv", content.getvalue(), "text/csv")},
            )
            feed["daily_bar_imported"] = True
            feed["daily_bar_imported_at"] = now.isoformat()

    def seed_completed_history(self):
        if self.state.get("seeded_sessions"):
            return
        import exchange_calendars as calendars

        now = datetime.now(ZoneInfo("Asia/Shanghai"))
        completed = latest_completed_session("CNStock", now, data_delay_minutes=0).date()
        sessions = calendars.get_calendar("XSHG").sessions_in_range(completed - timedelta(days=10), completed)[-5:]
        content = io.StringIO()
        writer = csv.writer(content)
        writer.writerow(["date", "open", "high", "low", "close", "volume", "amount", "previous_close"])
        days = [session.date().isoformat() for session in sessions]
        for day in days:
            writer.writerow([day, 10, 10, 10, 10, 0, 0, 10])
        self.request(
            "POST",
            "/api/kcpq/data/import",
            data={
                "symbol": "600001.SH",
                "timeframe": "1d",
                "source": "synthetic-wall-clock-acceptance",
            },
            files={"file": ("synthetic-completed-history.csv", content.getvalue(), "text/csv")},
        )
        self.state["seeded_sessions"] = days
        self.save()


def local_date(value):
    stamp = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return stamp.astimezone(ZoneInfo("Asia/Shanghai")).date()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:18888")
    parser.add_argument("--state", type=Path, default=ROOT / "data/acceptance/cn-paper-wall-clock.json")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--restart-worker-container", default="")
    args = parser.parse_args()
    run = AcceptanceRun(args.base_url, args.state, args.restart_worker_container)
    if run.state["status"] == "passed":
        print("Paper-account real-clock acceptance already passed")
        return
    run.setup()
    previous = ""
    while True:
        try:
            status = run.tick()
            if status != previous:
                print(
                    json.dumps({"status": status, "strategy_id": run.state["strategy_id"], "state": str(args.state)}),
                    flush=True,
                )
                previous = status
            if status == "passed" or args.once:
                return
        except (requests.RequestException, RuntimeError, psycopg2.Error, subprocess.SubprocessError, OSError) as exc:
            run.state.update({"last_error": str(exc), "status": "retrying"})
            run.save()
            error_state = "retrying:" + str(exc)
            if previous != error_state:
                print(json.dumps({"status": "retrying", "reason": str(exc)}), flush=True)
                previous = error_state
            if args.once:
                raise
        time.sleep(30)


if __name__ == "__main__":
    main()
