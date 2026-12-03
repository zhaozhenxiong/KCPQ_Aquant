"""Real PostgreSQL accounting checks with isolated schema and controlled inputs."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services import virtual_trading
from app.utils import db_postgres as pg


@pytest.fixture
def ledger(monkeypatch):
    dsn = os.environ.get("QD_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("QD_TEST_POSTGRES_DSN is required")
    import psycopg2
    from psycopg2 import sql
    from psycopg2.pool import ThreadedConnectionPool

    schema = "kcpq_virtual_test_" + uuid4().hex
    try:
        admin = psycopg2.connect(dsn)
    except psycopg2.OperationalError:
        raise RuntimeError("PostgreSQL acceptance database is unavailable") from None
    admin.autocommit = True
    tables = (
        "qd_strategies_trading",
        "qd_strategy_virtual_accounts",
        "qd_strategy_virtual_orders",
        "qd_strategy_virtual_positions",
        "qd_strategy_virtual_trades",
        "pending_orders",
        "strategy_order_intents",
        "strategy_order_fills",
    )
    pool = None
    clock = {"now": datetime.fromisoformat("2026-11-16T10:00:00+08:00")}

    class ControlledDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"].astimezone(tz) if tz else clock["now"].replace(tzinfo=None)

    def execution_context(symbol, action, payload=None, **kwargs):
        return SimpleNamespace(
            status="ready",
            reason="",
            price=float((payload or {}).get("ref_price") or 10),
            observed_at=clock["now"].isoformat(),
            trade_date=clock["now"].date(),
            as_payload=lambda: {"source": "synthetic-postgres-test", "data_kind": "synthetic"},
            check_fill_price=lambda price: "",
        )

    try:
        with admin.cursor() as cur:
            cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            for table in tables:
                cur.execute(
                    sql.SQL("CREATE TABLE {}.{} (LIKE public.{} INCLUDING DEFAULTS INCLUDING INDEXES)").format(
                        sql.Identifier(schema), sql.Identifier(table), sql.Identifier(table)
                    )
                )
                if table != "qd_strategy_virtual_accounts":
                    sequence = table + "_test_id"
                    cur.execute(
                        sql.SQL("CREATE SEQUENCE {}.{}").format(sql.Identifier(schema), sql.Identifier(sequence))
                    )
                    cur.execute(
                        sql.SQL("ALTER TABLE {}.{} ALTER COLUMN id SET DEFAULT nextval(%s)").format(
                            sql.Identifier(schema), sql.Identifier(table)
                        ),
                        (schema + "." + sequence,),
                    )
        pool = ThreadedConnectionPool(1, 8, dsn, options=f"-c search_path={schema}")
        monkeypatch.setattr(pg, "_get_connection_pool", lambda: pool)
        monkeypatch.setattr(pg, "_acquire_conn_with_wait", lambda value: value.getconn())
        monkeypatch.setattr(virtual_trading, "datetime", ControlledDateTime)
        monkeypatch.setattr(virtual_trading, "is_equity_market_open", lambda market: True)
        monkeypatch.setattr(virtual_trading, "resolve_cn_execution_context", execution_context, raising=False)

        def query(statement, params=()):
            with pg.get_pg_connection() as db:
                cur = db.cursor()
                cur.execute(statement, params)
                rows = []
                if cur._cursor.description:
                    first = cur.fetchone()
                    rows = [first, *cur.fetchall()] if first is not None else []
                db.commit()
                cur.close()
                return rows

        query("""INSERT INTO qd_strategies_trading
            (id,user_id,strategy_name,market_category,execution_mode,initial_capital,market_type)
            VALUES (3,7,'Synthetic PostgreSQL acceptance','CNStock','signal',10000,'spot')""")

        def order(action="open_long", amount=100, price=10):
            key = uuid4().hex
            side = "sell" if action in {"close_long", "reduce_long"} else "buy"
            intent = query(
                """INSERT INTO strategy_order_intents
                (strategy_id,strategy_run_id,idempotency_key,symbol,side,quantity,market_type)
                VALUES (3,4,%s,'CNStock:600519.SH',%s,%s,'spot') RETURNING id""",
                (key, side, amount),
            )[0]["id"]
            payload = {
                "strategy_id": 3,
                "strategy_run_id": 4,
                "order_intent_id": intent,
                "execution_mode": "signal",
                "signal_type": action,
                "amount": amount,
                "symbol": "CNStock:600519.SH",
                "ref_price": price,
                "order_type": "market",
            }
            row = query(
                """INSERT INTO pending_orders
                (user_id,strategy_id,strategy_run_id,order_intent_id,idempotency_key,symbol,
                 signal_type,amount,price,execution_mode,payload_json,market_type)
                VALUES (7,3,4,%s,%s,'CNStock:600519.SH',%s,%s,%s,'signal',%s,'spot') RETURNING *""",
                (intent, key, action, amount, price, json.dumps(payload)),
            )[0]
            return row, payload

        yield SimpleNamespace(query=query, order=order, clock=clock)
    finally:
        if pool is not None:
            pool.closeall()
        with admin.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        admin.close()


def test_buy_commits_cny_fees_cash_and_unique_concurrent_fill(ledger):
    row, payload = ledger.order()
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(
            executor.map(lambda unused: virtual_trading.execute_virtual_signal_order(row, payload), range(4))
        )
    assert sum(not result["idempotent"] for result in results) == 1
    fill = ledger.query("SELECT * FROM strategy_order_fills")[0]
    account = ledger.query("SELECT * FROM qd_strategy_virtual_accounts")[0]
    position = ledger.query("SELECT * FROM qd_strategy_virtual_positions")[0]
    assert fill["fee_ccy"] == "CNY"
    assert float(fill["fee"]) == pytest.approx(float(fill["commission_quote"]))
    assert float(account["cash_balance"]) == pytest.approx(10000 - float(fill["notional"]) - float(fill["fee"]))
    assert float(position["size"]) == 100
    assert float(position["sellable_size"]) == 0
    assert len(ledger.query("SELECT * FROM qd_strategy_virtual_trades")) == 1
    assert ledger.query("SELECT status FROM pending_orders")[0]["status"] == "filled"


@pytest.mark.parametrize("failure_stage", ["standard_fill", "pending_order", "order_intent"])
def test_fill_failure_rolls_back_and_retry_commits_once(ledger, monkeypatch, failure_stage):
    row, payload = ledger.order()
    original = pg.PostgresCursor.execute
    failed_statement = {
        "standard_fill": "INSERT INTO strategy_order_fills",
        "pending_order": "UPDATE pending_orders",
        "order_intent": "UPDATE strategy_order_intents",
    }[failure_stage]

    def fail_fill(cursor, statement, params=None):
        if failed_statement in statement:
            raise RuntimeError("injected standard fill failure")
        return original(cursor, statement, params)

    with monkeypatch.context() as patch:
        patch.setattr(pg.PostgresCursor, "execute", fail_fill)
        with pytest.raises(RuntimeError, match="injected standard fill failure"):
            virtual_trading.execute_virtual_signal_order(row, payload)
    for table in (
        "qd_strategy_virtual_accounts",
        "qd_strategy_virtual_positions",
        "qd_strategy_virtual_orders",
        "qd_strategy_virtual_trades",
        "strategy_order_fills",
    ):
        assert ledger.query(f"SELECT count(*) AS total FROM {table}")[0]["total"] == 0
    assert ledger.query("SELECT status FROM pending_orders")[0]["status"] == "pending"
    assert virtual_trading.execute_virtual_signal_order(row, payload)["status"] == "filled"
    assert virtual_trading.execute_virtual_signal_order(row, payload)["idempotent"] is True
    assert len(ledger.query("SELECT * FROM strategy_order_fills")) == 1


def test_controlled_session_round_trip_keeps_same_day_new_shares_locked(ledger):
    buy = virtual_trading.execute_virtual_signal_order(*ledger.order())
    rejected = virtual_trading.execute_virtual_signal_order(*ledger.order("close_long"))
    assert rejected["status_reason"] == "t_plus_one_sellable_unavailable"
    assert rejected["cash_balance"] == pytest.approx(buy["cash_balance"])
    ledger.clock["now"] = datetime.fromisoformat("2026-11-17T10:00:00+08:00")
    sold = virtual_trading.execute_virtual_signal_order(*ledger.order("close_long", price=11))
    assert sold["status"] == "filled"
    assert sold["stamp_duty"] > 0
    assert ledger.query("SELECT * FROM qd_strategy_virtual_positions") == []
    fills = ledger.query("SELECT side,notional,fee FROM strategy_order_fills ORDER BY id")
    assert len(fills) == 2
    expected_cash = (
        10000
        - float(fills[0]["notional"])
        - float(fills[0]["fee"])
        + float(fills[1]["notional"])
        - float(fills[1]["fee"])
    )
    assert sold["cash_balance"] == pytest.approx(expected_cash)
    assert float(
        ledger.query("SELECT cash_balance FROM qd_strategy_virtual_accounts")[0]["cash_balance"]
    ) == pytest.approx(expected_cash)


def test_old_shares_remain_sellable_after_new_session_purchase(ledger):
    virtual_trading.execute_virtual_signal_order(*ledger.order())
    ledger.clock["now"] = datetime.fromisoformat("2026-11-17T10:00:00+08:00")
    added = virtual_trading.execute_virtual_signal_order(*ledger.order("add_long"))
    assert added["sellable_size"] == 100
    partial = virtual_trading.execute_virtual_signal_order(*ledger.order("close_long", amount=200))
    assert partial["fill_quantity"] == 100
    position = ledger.query("SELECT * FROM qd_strategy_virtual_positions")[0]
    assert float(position["size"]) == 100
    assert float(position["sellable_size"]) == 0
    rejected = virtual_trading.execute_virtual_signal_order(*ledger.order("close_long"))
    assert rejected["status_reason"] == "t_plus_one_sellable_unavailable"


def test_closed_session_records_open_order_without_debit(ledger, monkeypatch):
    monkeypatch.setattr(virtual_trading, "is_equity_market_open", lambda market: False)
    row, payload = ledger.order()
    result = virtual_trading.execute_virtual_signal_order(row, payload)
    assert result["status"] == "open"
    assert result["deferred_reason"] == "market_closed"
    assert ledger.query("SELECT * FROM strategy_order_fills") == []
    assert float(ledger.query("SELECT cash_balance FROM qd_strategy_virtual_accounts")[0]["cash_balance"]) == 10000
    monkeypatch.setattr(virtual_trading, "is_equity_market_open", lambda market: True)
    result = virtual_trading.execute_virtual_signal_order(row, dict(payload, _virtual_fill_price=10))
    assert result["status"] == "filled"
    assert len(ledger.query("SELECT * FROM strategy_order_fills")) == 1


def use_observation_store(ledger, monkeypatch, tmp_path):
    from app.services.cn_execution_context import CNMarketObservationStore, resolve_cn_execution_context

    store = CNMarketObservationStore(tmp_path / "observations.db")

    def resolve(symbol, action, payload=None, **kwargs):
        return resolve_cn_execution_context(
            symbol,
            action,
            payload,
            now=ledger.clock["now"],
            store=store,
            fetch_online=False,
        )

    monkeypatch.setattr(virtual_trading, "resolve_cn_execution_context", resolve)
    return store


def market_observation(*, price=10, observed_at="2026-11-16T10:00:00+08:00", suspended=False):
    return {
        "symbol": "600519.SH",
        "price": price,
        "observed_at": observed_at,
        "source": "synthetic-postgres-test",
        "data_kind": "synthetic",
        "status": {"suspended": suspended, "is_st": False, "limit_up_price": 11, "limit_down_price": 9},
    }


@pytest.mark.parametrize("runtime_prices", [{"600519.SH": 999}, {}])
def test_stale_input_defers_then_fresh_store_matches_and_audits_price(ledger, monkeypatch, tmp_path, runtime_prices):
    store = use_observation_store(ledger, monkeypatch, tmp_path)
    store.put_observation(market_observation(observed_at="2026-11-16T09:50:00+08:00"))
    row, payload = ledger.order(price=999)
    deferred = virtual_trading.execute_virtual_signal_order(row, payload)
    assert deferred["deferred_reason"] == "cn_market_observation_stale"
    assert ledger.query("SELECT * FROM strategy_order_fills") == []
    assert float(ledger.query("SELECT cash_balance FROM qd_strategy_virtual_accounts")[0]["cash_balance"]) == 10000
    store.put_observation(market_observation())
    results = virtual_trading.match_virtual_limit_orders(3, runtime_prices, strategy_run_id=4)
    assert len(results) == 1
    assert results[0]["status"] == "filled"
    fill = ledger.query("SELECT * FROM strategy_order_fills")[0]
    assert float(fill["price"]) == pytest.approx(10.005)
    assert fill["raw_json"]["market_observation"]["price"] == 10
    assert fill["raw_json"]["market_observation"]["data_kind"] == "synthetic"


@pytest.mark.parametrize(
    "action,price,suspended,reason",
    [
        ("open_long", 10, True, "suspended"),
        ("open_long", 11, False, "limit_up"),
        ("close_long", 9, False, "limit_down"),
    ],
)
def test_payload_status_rejection_preserves_cash_and_both_ledgers(
    ledger, monkeypatch, tmp_path, action, price, suspended, reason
):
    use_observation_store(ledger, monkeypatch, tmp_path)
    row, payload = ledger.order(action, price=price)
    payload["cn_market_observation"] = market_observation(price=price, suspended=suspended)
    result = virtual_trading.execute_virtual_signal_order(row, payload)
    assert result["status"] == "rejected"
    assert result["status_reason"] == reason
    assert result["cash_balance"] == 10000
    assert result["commission"] == 0
    assert ledger.query("SELECT * FROM strategy_order_fills") == []
    assert ledger.query("SELECT * FROM qd_strategy_virtual_trades") == []
    assert ledger.query("SELECT * FROM qd_strategy_virtual_positions") == []
    assert ledger.query("SELECT status FROM pending_orders")[0]["status"] == "rejected"
