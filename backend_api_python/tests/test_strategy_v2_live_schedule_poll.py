"""Wall-clock callbacks keep running between closed daily-bar events."""

from types import SimpleNamespace

import pandas as pd

from app.services.strategy_runtime.live_portfolio import positions_by_symbol
from app.services.strategy_v2.runtime import StrategyV2LiveSession
from app.services.trading_executor import TradingExecutor


CODE = '''
PERSIST_RUNTIME_STATE = True
DIRECTION_MODE = "long_only"

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    g.bar_calls = 0
    g.schedule_calls = 0
    g.observed_close = 0
    context.set_universe([g.symbol])
    context.subscribe(frequency="1d")
    run_daily(scheduled_buy, time="09:40")

def handle_data(context, data):
    g.bar_calls += 1

def scheduled_buy(context, data):
    g.schedule_calls += 1
    g.observed_close = data.current(g.symbol, "close")
    order_target(g.symbol, 100, client_order_id="schedule-" + context.current_dt.date().isoformat(), reason="scheduled_buy")
'''


def session():
    frame = pd.DataFrame(
        {"open": [10.0], "high": [10.0], "low": [10.0], "close": [10.0], "volume": [1000.0]},
        index=pd.DatetimeIndex([pd.Timestamp("2026-11-13T09:30:00+08:00")]),
    )
    frames = {"CNStock:600519.SH": frame}
    active = StrategyV2LiveSession(code=CODE, frames=frames, initial_capital=10000, schedule_timezone="Asia/Shanghai")
    return active, frames


def test_intraday_schedule_runs_without_advancing_daily_bar_or_repeating_handler():
    active, frames = session()
    active.process(frames, schedule_time="2026-11-16T09:39:59+08:00")
    closed_bar = active.last_processed
    orders, _, timestamp = active.process_schedules(schedule_time="2026-11-16T09:40:01+08:00")
    assert len(orders) == 1
    assert orders[0].client_order_id == "schedule-2026-11-16"
    assert orders[0].signal_time == timestamp == pd.Timestamp("2026-11-16T09:40:01+08:00")
    assert TradingExecutor._intent_signal_timestamp(orders[0], closed_bar) == int(timestamp.timestamp())
    assert active.last_processed == closed_bar
    assert active.program.state.bar_calls == 1
    assert active.program.state.schedule_calls == 1
    assert active.program.state.observed_close == 10
    assert active.process_schedules(schedule_time="2026-11-16T09:41:00+08:00")[0] == []
    assert active.program.state.bar_calls == 1


def test_restart_restores_schedule_checkpoint_and_next_session_callback():
    active, frames = session()
    active.process(frames, schedule_time="2026-11-16T09:39:00+08:00")
    assert len(active.process_schedules(schedule_time="2026-11-16T09:40:01+08:00")[0]) == 1
    snapshot = active.session_snapshot()
    restored, restored_frames = session()
    restored.restore_session_snapshot(snapshot)
    restored.process(restored_frames, schedule_time="2026-11-16T09:41:00+08:00")
    assert restored.program.state.bar_calls == 1
    assert restored.program.state.schedule_calls == 1
    assert restored.process_schedules(schedule_time="2026-11-17T09:39:00+08:00")[0] == []
    orders, _, _ = restored.process_schedules(schedule_time="2026-11-17T09:40:01+08:00")
    assert len(orders) == 1
    assert orders[0].client_order_id == "schedule-2026-11-17"
    assert restored.program.state.bar_calls == 1
    assert restored.program.state.schedule_calls == 2


def test_virtual_position_sync_preserves_purchase_date_and_sellable_quantity():
    active, _ = session()
    executor = SimpleNamespace(_get_current_positions=lambda *_: [{
        "symbol": "600519.SH", "side": "long", "size": 200, "entry_price": 10,
        "current_price": 10.1, "sellable_size": 100, "last_buy_date": "2026-11-16",
    }])
    candidates = [{"key": "CNStock:600519.SH", "symbol": "600519.SH", "market": "CNStock", "market_type": "spot"}]
    positions = positions_by_symbol(executor, 3, candidates, {"execution_mode": "signal"})
    active.synchronize_positions(positions)
    position = active.context.get_position("CNStock:600519.SH")
    assert position.amount == 200
    assert position.sellable_amount == 100
    assert position.last_buy_date == "2026-11-16"
    positions["CNStock:600519.SH"]["sellable_amount"] = 0
    active.synchronize_positions(positions)
    assert active.context.get_position("CNStock:600519.SH").sellable_amount == 0


def test_scheduled_source_stays_owned_by_trading_worker(monkeypatch):
    from app.services.strategy import StrategyService
    from app.services.strategy_event_subscriptions import StrategyEventSubscriptionPlanner
    from app.services.strategy_v2.service import StrategyV2BacktestService

    monkeypatch.setattr(StrategyService, "get_strategy", lambda *_: {"status": "running", "user_id": 7, "execution_mode": "signal"})
    monkeypatch.setattr(TradingExecutor, "_load_source", staticmethod(lambda _: (1, CODE)))
    monkeypatch.setattr(StrategyV2BacktestService, "resolve_candidates", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("Scheduled ownership is known before universe resolution")))
    assert StrategyEventSubscriptionPlanner.plan(3) == set()
