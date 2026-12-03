"""Controlled-clock regressions for the real-clock paper acceptance strategy."""

import pandas as pd
import pytest

from app.services.strategy_v2.runtime import StrategyV2LiveSession
from app.services.strategy_v2.contract import compile_strategy_v2
from scripts.verify_cn_paper_account import STRATEGY_SOURCE


SYMBOL = "CNStock:600001.SH"


@pytest.mark.parametrize("attribute", ["sellable_amount", "last_buy_date"])
def test_compiler_accepts_existing_a_share_position_fields(attribute):
    code = f'''
def initialize(context):
    context.set_universe(["CNStock:600001.SH"])
    context.subscribe(frequency="1d")
def handle_data(context, data):
    position = get_position("CNStock:600001.SH")
    g.value = position.{attribute}
'''
    assert compile_strategy_v2(code).manifest.primary_frequency == "1d"


def frames(*, include_monday=False):
    dates = ["2026-11-12T09:30:00+08:00", "2026-11-13T09:30:00+08:00"]
    if include_monday:
        dates.append("2026-11-16T09:30:00+08:00")
    return {SYMBOL: pd.DataFrame(
        {"open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "volume": 1000.0},
        index=pd.DatetimeIndex(dates),
    )}


def create_session(*, snapshot=None, start="2026-11-16T09:39:00+08:00"):
    history = frames(include_monday=pd.Timestamp(start).day >= 17)
    active = StrategyV2LiveSession(
        code=STRATEGY_SOURCE, frames=history, initial_capital=10000,
        schedule_timezone="Asia/Shanghai",
    )
    if snapshot is not None:
        active.restore_session_snapshot(snapshot)
    assert active.process(history, schedule_time=start)[0] == []
    return active


def poll(active, day, time):
    return active.process_schedules(schedule_time=f"2026-11-{day}T{time}+08:00")[0]


def synchronize_purchase(active):
    active.synchronize_positions({SYMBOL: {
        "amount": 100, "avg_cost": 10, "last_price": 10,
        "sellable_amount": 0, "last_buy_date": "2026-11-16",
    }}, available_cash=8994.99, total_value=9994.99)


def next_session(active):
    assert active.process(frames(include_monday=True), schedule_time="2026-11-17T09:39:00+08:00")[0] == []


def test_buy_submission_uses_stable_reference_without_claiming_purchase():
    active = create_session()
    buy, = poll(active, 16, "09:40:01")
    assert buy.symbol == SYMBOL
    assert buy.kind == "target_quantity"
    assert buy.value == 100
    assert buy.reason == "synthetic_wall_clock_buy"
    assert buy.client_order_id == active.program.state.buy_ref == "synthetic-buy-2026-11-16"
    assert buy.signal_time == pd.Timestamp("2026-11-16T09:40:01+08:00")
    assert active.program.state.buy_date == ""
    assert active.context.get_position(SYMBOL).amount == 0
    assert poll(active, 16, "09:41:00") == []
    assert poll(active, 16, "09:45:01") == []
    assert active.program.state.buy_date == ""


def test_confirmed_purchase_drives_same_day_attempt_and_later_session_exit():
    active = create_session()
    buy, = poll(active, 16, "09:40:01")
    active.context.update_order_statuses({buy.client_order_id: {"status": "filled", "filled_quantity": 100}})
    assert active.program.state.buy_date == ""
    synchronize_purchase(active)
    attempt, = poll(active, 16, "09:45:01")
    assert active.program.state.buy_date == "2026-11-16"
    assert active.context.get_position(SYMBOL).amount == 100
    assert active.context.get_position(SYMBOL).sellable_amount == 0
    assert attempt.value == 0
    assert attempt.reason == "synthetic_wall_clock_t_plus_one"
    assert attempt.client_order_id == "synthetic-t1-2026-11-16"
    assert attempt.signal_time == pd.Timestamp("2026-11-16T09:45:01+08:00")
    assert poll(active, 16, "09:50:01") == []
    next_session(active)
    assert poll(active, 17, "09:40:01") == []
    assert poll(active, 17, "09:45:01") == []
    sale, = poll(active, 17, "09:50:01")
    assert sale.value == 0
    assert sale.reason == "synthetic_wall_clock_later_sale"
    assert sale.client_order_id == "synthetic-exit-2026-11-17"
    assert sale.signal_time == pd.Timestamp("2026-11-17T09:50:01+08:00")
    active.synchronize_positions({})
    assert poll(active, 17, "09:51:00") == []


@pytest.mark.parametrize("status", ["unknown", "queued", "deferred", "submitted", "open", "partial"])
def test_pending_buy_is_retained_without_duplicate_next_session_submission(status):
    active = create_session()
    buy, = poll(active, 16, "09:40:01")
    active.context.update_order_statuses({buy.client_order_id: {"status": status}})
    next_session(active)
    assert poll(active, 17, "09:40:01") == []
    assert active.program.state.buy_ref == buy.client_order_id
    assert active.program.state.buy_date == ""


@pytest.mark.parametrize("status", ["rejected", "failed", "cancelled", "canceled", "expired"])
def test_terminal_unfilled_buy_can_retry_with_next_session_reference(status):
    active = create_session()
    original, = poll(active, 16, "09:40:01")
    active.context.update_order_statuses({original.client_order_id: {"status": status}})
    next_session(active)
    retry, = poll(active, 17, "09:40:01")
    assert retry.value == 100
    assert retry.client_order_id == "synthetic-buy-2026-11-17"
    assert retry.client_order_id != original.client_order_id
    assert active.program.state.buy_date == ""


def test_restored_pending_buy_waits_for_confirmed_position_before_advancing():
    active = create_session()
    buy, = poll(active, 16, "09:40:01")
    active.context.update_order_statuses({buy.client_order_id: {"status": "open"}})
    restored = create_session(snapshot=active.session_snapshot(), start="2026-11-16T09:41:00+08:00")
    assert restored.program.state.buy_ref == buy.client_order_id
    assert restored.program.state.buy_date == ""
    assert restored.context.get_order_status(buy.client_order_id)["status"] == "open"
    synchronize_purchase(restored)
    attempt, = poll(restored, 16, "09:45:01")
    assert attempt.reason == "synthetic_wall_clock_t_plus_one"
    assert restored.program.state.buy_date == "2026-11-16"
    snapshot = restored.session_snapshot()
    again = create_session(snapshot=snapshot, start="2026-11-16T09:45:30+08:00")
    synchronize_purchase(again)
    assert poll(again, 16, "09:46:00") == []


def test_recovery_without_strategy_checkpoint_uses_actual_position_purchase_date():
    active = create_session(start="2026-11-17T09:39:00+08:00")
    synchronize_purchase(active)
    assert active.program.state.buy_date == ""
    assert poll(active, 17, "09:40:01") == []
    assert active.program.state.buy_date == "2026-11-16"
    assert poll(active, 17, "09:45:01") == []
    sale, = poll(active, 17, "09:50:01")
    assert sale.reason == "synthetic_wall_clock_later_sale"
    assert active.program.state.buy_ref == ""
