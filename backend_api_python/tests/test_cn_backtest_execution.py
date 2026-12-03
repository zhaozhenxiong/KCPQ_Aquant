"""Order-level China A-share backtest execution tests."""

import pandas as pd
import pytest

from app.services.strategy_v2.data import MultiAssetDataPortal
from app.services.strategy_v2.runtime import MultiAssetSimulationBroker, OrderIntent, Position


def portal_for(symbol="CNStock:600519.SH", prices=(10.0, 11.0, 12.0), **columns):
    index = pd.date_range("2026-01-05", periods=len(prices), freq="D")
    data = {
        "open": prices,
        "high": [price * 1.01 for price in prices],
        "low": [price * 0.99 for price in prices],
        "close": prices,
        "volume": [1_000_000] * len(prices),
    }
    data.update(columns)
    return MultiAssetDataPortal({symbol: pd.DataFrame(data, index=index)})


def broker(capital=10_000):
    return MultiAssetSimulationBroker(initial_capital=capital, commission=0, slippage=0)


def test_t_plus_one_lot_rounding_and_fee_ledger():
    symbol = "CNStock:600519.SH"
    portal = portal_for(symbol)
    instance = broker()
    timestamp = portal.timestamps[0]
    instance.execute([OrderIntent(symbol, "quantity", 250)], portal, timestamp)
    assert len(instance.executions) == 1
    assert instance.executions[0]["quantity"] == 200
    assert instance.executions[0]["commission"] == pytest.approx(5.02)
    assert instance.portfolio.available_cash == pytest.approx(7994.98)
    assert instance.portfolio.positions[symbol].sellable_amount == 0

    instance.execute([OrderIntent(symbol, "target_quantity", 0)], portal, timestamp)
    assert len(instance.executions) == 1
    assert instance.order_ledger[-1]["statusReason"] == "t_plus_one"

    instance.execute([OrderIntent(symbol, "target_quantity", 0)], portal, portal.timestamps[1])
    assert len(instance.executions) == 2
    sale = instance.executions[-1]
    assert sale["quantity"] == 200
    assert sale["stamp_duty"] == pytest.approx(1.1)
    assert sale["transfer_fee"] == pytest.approx(0.022)
    assert symbol not in instance.portfolio.positions


def test_settled_odd_lot_can_be_sold_in_one_order():
    symbol = "CNStock:000001.SZ"
    portal = portal_for(symbol)
    instance = broker()
    instance.portfolio.positions[symbol] = Position(symbol, amount=150, avg_cost=10, last_price=10)
    instance.portfolio.available_cash -= 1500
    instance.execute([OrderIntent(symbol, "target_quantity", 0)], portal, portal.timestamps[0])
    assert instance.executions[0]["quantity"] == 150
    assert instance.executions[0]["sub_lot_reconciled"] is True
    assert symbol not in instance.portfolio.positions


def test_star_market_minimum_and_single_share_increment():
    symbol = "CNStock:688981.SH"
    portal = portal_for(symbol)
    rejected = broker()
    rejected.execute([OrderIntent(symbol, "quantity", 199)], portal, portal.timestamps[0])
    assert rejected.executions == []
    assert rejected.order_ledger[-1]["statusReason"] == "minimum_trade_unit"

    accepted = broker()
    accepted.execute([OrderIntent(symbol, "quantity", 201)], portal, portal.timestamps[0])
    assert accepted.executions[0]["quantity"] == 201


def test_long_only_and_cash_including_minimum_commission_are_enforced():
    symbol = "CNStock:600519.SH"
    portal = portal_for(symbol)
    short = broker()
    short.portfolio.positions[symbol] = Position(symbol, amount=100, avg_cost=10, last_price=10)
    short.execute([OrderIntent(symbol, "quantity", -150)], portal, portal.timestamps[0])
    assert short.executions == []
    assert short.order_ledger[-1]["statusReason"] == "long_only"

    underfunded = broker(capital=600)
    underfunded.execute([OrderIntent(symbol, "quantity", 100)], portal, portal.timestamps[0])
    assert underfunded.executions == []
    assert underfunded.order_ledger[-1]["statusReason"] == "insufficient_cash"


def test_cn_bar_flags_still_block_execution():
    symbol = "CNStock:600519.SH"
    portal = portal_for(symbol, limit_up=[True, False, False])
    instance = broker()
    instance.execute([OrderIntent(symbol, "quantity", 100)], portal, portal.timestamps[0])
    assert instance.executions == []
    assert instance.order_ledger[-1]["statusReason"] == "limit_up"
