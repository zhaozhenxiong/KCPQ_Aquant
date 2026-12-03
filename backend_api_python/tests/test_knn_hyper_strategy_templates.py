import json
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.services.strategy_v2 import StrategyV2BacktestRunner, compile_strategy_v2


SEED_PATH = Path(__file__).resolve().parents[1] / "migrations" / "knn_hyper_strategy_templates.sql"
UPSTREAM_COMMIT = "52add50a40bab6a70de51884da3f80349bdeedaa"
DEFAULT_KEY = "strategy_v2_kh_knn60_multimodal40"
RULE_NAMES = {
    "ma_cross", "macd", "macd_5_10_6", "rsi_reversal", "boll_reversion",
    "kdj_macd", "macd_kdj_resonance", "arbr_reversal", "cci_reversal",
    "obv_trend", "sar_trend", "expma_cross", "stoch_rsi", "adx_macd",
    "aroon", "volume_breakout",
}
COMBO_NAMES = {"trend_combo", "reversal_combo", "balanced_combo"}
EXPERT_NAMES = {
    "donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend",
    "momentum_rotation", "majority_vote",
}
FIXED_UNIVERSE = {
    "CNStock:600519.SH", "CNStock:601318.SH", "CNStock:600036.SH",
    "CNStock:601899.SH", "CNStock:600900.SH", "CNStock:000001.SZ",
    "CNStock:000858.SZ", "CNStock:002594.SZ", "CNStock:000651.SZ",
    "CNStock:601088.SH",
}
ENTRY_PATTERN = re.compile(
    r"\('(?P<key>strategy_v2_kh_[^']+)', "
    r"'(?P<asset_type>script|portfolio_strategy)', .*?, "
    r"\$kh\$(?P<code>.*?)\$kh\$, "
    r"'(?P<schema>\{.*?\})'::jsonb, .*?, "
    r"(?P<sort_order>\d+), TRUE, '(?P<metadata>\{.*?\})'::jsonb",
    re.DOTALL,
)


def _seed_entries():
    return [match.groupdict() for match in ENTRY_PATTERN.finditer(SEED_PATH.read_text(encoding="utf-8"))]


def _entry(name):
    key = name if name.startswith("strategy_v2_") else f"strategy_v2_kh_{name}"
    return next(item for item in _seed_entries() if item["key"] == key)


def _template_frame(rank: int, periods: int) -> pd.DataFrame:
    index = pd.bdate_range("2025-01-01", periods=periods)
    offset = np.arange(periods, dtype=float)
    close = 80.0 + rank * 3.0 + offset * 0.03 + 2 * np.sin(offset / 4 + rank)
    return pd.DataFrame(
        {
            "open": close * (1 + 0.001 * np.cos(offset + rank)),
            "high": close * 1.02,
            "low": close * 0.98,
            "close": close,
            "volume": 1_000_000 * (1 + 0.2 * np.sin(offset / 5 + rank)),
        },
        index=index,
    )


def test_knn_hyper_seed_has_complete_research_catalog_and_default():
    entries = _seed_entries()
    by_key = {item["key"]: item for item in entries}
    names = {key.removeprefix("strategy_v2_kh_") for key in by_key}

    assert len(entries) == len(by_key) == 25
    assert RULE_NAMES | COMBO_NAMES | EXPERT_NAMES | {"knn60_multimodal40"} == names
    assert sum(item["asset_type"] == "script" for item in entries) == 22
    assert sum(item["asset_type"] == "portfolio_strategy" for item in entries) == 3

    for item in entries:
        metadata = json.loads(item["metadata"])
        assert metadata["source"] == "knn_hyper_quantum"
        assert metadata["upstreamCommit"] == UPSTREAM_COMMIT
        assert metadata["researchOnly"] is True
        assert metadata["apiVersion"] == 2
        assert int(item["sort_order"]) >= 0

    default = by_key[DEFAULT_KEY]
    metadata = json.loads(default["metadata"])
    assert default["asset_type"] == "portfolio_strategy"
    assert int(default["sort_order"]) == 0
    assert metadata["default"] is True
    assert metadata["defaultMode"] == "knn_fallback"
    assert metadata["knnWeight"] == pytest.approx(0.60)
    assert metadata["multimodalWeight"] == pytest.approx(0.40)
    assert metadata["knnFeatures"] == ["adx", "mfi", "volume_change"]
    assert metadata["neighbors"] == 12
    assert metadata["maxAvailableHistory"] == 2000


def test_knn_hyper_templates_compile_with_parameters_and_cnstock_universe():
    for item in _seed_entries():
        schema = json.loads(item["schema"])
        params = schema.get("params") or []
        assert params, item["key"]
        for param in params:
            assert f'# @param {param["name"]} ' in item["code"]
            assert f'context.params.get("{param["name"]}"' in item["code"]

        manifest = compile_strategy_v2(item["code"]).manifest
        expected_type = "portfolio" if item["asset_type"] == "portfolio_strategy" else "cta"
        assert manifest.strategy_type == expected_type, item["key"]
        assert manifest.direction_mode == "long_only", item["key"]
        assert manifest.metadata_fields["research_only"] is True
        assert manifest.universe.kind == "static"
        instruments = {instrument.key for instrument in manifest.universe.instruments}
        assert instruments == (FIXED_UNIVERSE if expected_type == "portfolio" else {"CNStock:600519.SH"})
        assert manifest.benchmark.key == "CNStock:000300.SH"
        assert not any(market in item["code"] for market in ("Crypto:", "HKStock:", "Forex:", "Futures:", "MOEX:"))


def test_rule_combinations_keep_upstream_members_weights_and_thresholds():
    expected = {
        "trend_combo": ("[('ma_cross', 0.3), ('macd', 0.25), ('aroon', 0.25), ('volume_breakout', 0.2)]", "0.3", "-0.05"),
        "reversal_combo": ("[('rsi_reversal', 0.4), ('boll_reversion', 0.3), ('stoch_rsi', 0.3)]", "0.25", "-0.15"),
        "balanced_combo": ("[('ma_cross', 0.18), ('macd', 0.16), ('aroon', 0.14), ('volume_breakout', 0.12), ('rsi_reversal', 0.16), ('stoch_rsi', 0.12), ('boll_reversion', 0.12)]", "0.22", "-0.08"),
    }
    for name, (members, buy, sell) in expected.items():
        code = _entry(name)["code"]
        assert f"kh_combo_output(bars, {members}, {buy}, {sell})" in code


def test_signal_experts_keep_distinct_upstream_indicator_contracts():
    donchian = _entry("donchian_breakout")["code"]
    mean_reversion = _entry("rsi_bollinger_mean_reversion")["code"]
    trend = _entry("ma_adx_trend")["code"]
    majority = _entry("majority_vote")["code"]

    assert 'rolling(55, min_periods=55).max().shift()' in donchian
    assert 'rolling(20, min_periods=20).min().shift()' in donchian
    assert "price - 2 * volatility" in donchian
    assert "average_loss.gt(0), 100.0" in mean_reversion
    assert "rsi < 35" in mean_reversion and "rsi > 55" in mean_reversion
    assert "span=20" in trend and "span=60" in trend
    assert "adx.ge(20)" in trend
    for name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend", "momentum_rotation"):
        assert f'"{name}"' in majority
    assert 'rank(axis=0, method="average", pct=True)' in majority
    assert "sum(axis=1) >= 2" in majority
    assert "clip(-2, 2)" in majority


def test_knn_nearest_neighbors_use_stable_original_order_and_minimum_group():
    namespace = compile_strategy_v2(_entry(DEFAULT_KEY)["code"]).namespace
    quantiles = namespace["kh_knn_quantiles"]
    samples = np.zeros((20, 1), dtype=np.float64)
    targets = np.arange(20, dtype=np.float64)

    result = quantiles(samples, targets, np.zeros(1), neighbors=12)

    assert np.allclose(result, np.quantile(targets[:12], [0.10, 0.50, 0.90]))
    assert np.isnan(quantiles(samples[:19], targets[:19], np.zeros(1))).all()
    assert np.isnan(quantiles(samples, targets, np.array([np.nan]))).all()


def test_hybrid_blends_same_day_ranks_and_falls_back_per_row():
    namespace = compile_strategy_v2(_entry(DEFAULT_KEY)["code"]).namespace
    blend = namespace["kh_blend_predictions"]
    index = pd.Index(["A", "B", "C", "D"])
    day = pd.Timestamp("2026-01-05")
    knn = pd.DataFrame(
        {
            "q10": [0.0, 0.1, 0.2, np.nan],
            "q50": [0.1, 0.2, 0.3, np.nan],
            "q90": [0.2, 0.3, 0.4, np.nan],
            "date": [day] * 4,
        },
        index=index,
    )
    multimodal = pd.DataFrame(
        {
            "q10": [0.8, 0.0, 0.5, 0.3],
            "q50": [0.9, 0.1, 0.2, 0.4],
            "q90": [1.0, 0.2, 0.1, 0.5],
        },
        index=index,
    )

    result = blend(knn, multimodal)

    assert result.loc["A", "hybrid_score"] == pytest.approx(0.60)
    assert result.loc["B", "hybrid_score"] == pytest.approx(0.60 * (2 / 3) + 0.40 * (1 / 3))
    assert result.loc["C", "hybrid_score"] == pytest.approx(1.0)
    assert result.loc["C", "effective_knn_weight"] == 1.0
    assert result.loc["C", "effective_multimodal_weight"] == 0.0
    assert result.loc["C", "fallback_reason"] == "multimodal_missing_or_invalid"
    assert np.isnan(result.loc["D", "hybrid_score"])
    assert result.loc["D", "fallback_reason"] == "knn_missing_or_invalid"


def test_hybrid_rank_uses_average_pct_for_ties_and_empty_multimodal_fallback():
    namespace = compile_strategy_v2(_entry(DEFAULT_KEY)["code"]).namespace
    day = pd.Timestamp("2026-01-05")
    knn = pd.DataFrame(
        {"q10": [0.0, 0.0], "q50": [0.1, 0.1], "q90": [0.2, 0.2], "date": [day, day]},
        index=["A", "B"],
    )

    result = namespace["kh_blend_predictions"](knn, pd.DataFrame(columns=["q10", "q50", "q90"]))

    assert result["knn_rank"].tolist() == [0.75, 0.75]
    assert result["hybrid_score"].tolist() == [0.75, 0.75]
    assert result["effective_knn_weight"].tolist() == [1.0, 1.0]


def test_knn_prediction_source_enforces_label_timing_scaler_and_history_cap():
    code = _entry(DEFAULT_KEY)["code"]

    assert 'row["label_end"] < current_day and row["date"] < current_day' in code
    assert 'sample["label_end"] < row["date"] and sample["date"] < row["date"]' in code
    assert "entry_day = bars.index[position + 1]" in code
    assert "exit_day = bars.index[position + 6]" in code
    assert 'benchmark["open"].reindex([entry_day, exit_day])' in code
    assert "center = np.sum(initial_features, axis=0) / len(initial_features)" in code
    assert "scale = np.sqrt(np.sum((initial_features - center) ** 2, axis=0) / len(initial_features))" in code
    assert "available = available[-2000:]" in code
    assert 'sample["state"] == row["state"]' in code
    assert "key=lambda index: (distances[index], index)" in code
    assert "np.sort(values + offsets)" in code


def _fake_default_execution():
    program = compile_strategy_v2(_entry(DEFAULT_KEY)["code"])
    symbol = "CNStock:600519.SH"
    positions = {}
    orders = []
    context = SimpleNamespace(params={})
    program.namespace["get_position"] = lambda key: SimpleNamespace(amount=positions.get(key, 0.0))
    program.namespace["get_positions"] = lambda: {
        key: SimpleNamespace(amount=amount) for key, amount in positions.items() if amount > 0
    }
    program.namespace["get_history"] = lambda *args, **kwargs: {}
    program.namespace["kh_knn_predictions"] = lambda *args, **kwargs: pd.DataFrame()
    program.namespace["kh_blend_predictions"] = lambda *args, **kwargs: pd.DataFrame(
        {"score": [1.0]}, index=[f"{symbol}|2026-01-05"]
    )

    def order_target_percent(key, target, reason=""):
        orders.append((key, float(target), reason))

    program.namespace["order_target_percent"] = order_target_percent
    return program, symbol, positions, orders, context


def test_default_knn_clock_exits_at_t_plus_6_signal_and_allows_reentry():
    program, symbol, positions, orders, context = _fake_default_execution()
    handle = program.namespace["handle_data"]

    handle(context, {})
    assert orders[-1][2] == "knn60_multimodal40_knn_fallback_entry"
    assert orders[-1][1] == pytest.approx(0.95 / 3)
    positions[symbol] = 100.0
    for _ in range(4):
        handle(context, {})
    assert len(orders) == 1

    handle(context, {})
    assert orders[-1][1:] == (0.0, "knn_t_plus_6_open_exit")
    positions[symbol] = 0.0
    handle(context, {})

    assert [order[2] for order in orders] == [
        "knn60_multimodal40_knn_fallback_entry",
        "knn_t_plus_6_open_exit",
        "knn60_multimodal40_knn_fallback_entry",
    ]


def test_default_knn_clock_retries_unfilled_exit_and_failed_entry():
    program, symbol, positions, orders, context = _fake_default_execution()
    handle = program.namespace["handle_data"]

    handle(context, {})
    handle(context, {})
    assert len(orders) == 2, "an entry that did not produce a position must be retryable"

    positions[symbol] = 100.0
    for _ in range(5):
        handle(context, {})
    assert orders[-1][2] == "knn_t_plus_6_open_exit"
    handle(context, {})
    assert orders[-1][2] == "knn_t_plus_6_open_exit", "an unfilled exit must remain active"
    positions[symbol] = 0.0
    handle(context, {})
    assert orders[-1][2] == "knn60_multimodal40_knn_fallback_entry"


def test_default_knn_executes_next_open_and_exits_at_t_plus_6_open():
    code = _entry(DEFAULT_KEY)["code"]
    program = compile_strategy_v2(code)
    periods = 220
    index = pd.bdate_range("2025-01-01", periods=periods)
    frames = {}
    for rank, instrument in enumerate(program.manifest.universe.instruments):
        offset = np.arange(periods, dtype=float)
        close = 100 + rank * 3 + offset * 0.02 + 2 * np.sin(offset * 1.5 + rank)
        frames[instrument.key] = pd.DataFrame(
            {
                "open": close * (1 + 0.001 * np.cos(offset + rank)),
                "high": close * 1.02,
                "low": close * 0.98,
                "close": close,
                "volume": 1_000_000 * (1 + 0.2 * np.sin(offset / 5 + rank)),
            },
            index=index,
        )
    benchmark_open = 100 + np.arange(periods) * 0.01
    frames["CNStock:000300.SH"] = pd.DataFrame(
        {
            "open": benchmark_open,
            "high": benchmark_open * 1.01,
            "low": benchmark_open * 0.99,
            "close": benchmark_open,
            "volume": np.full(periods, 1_000_000),
        },
        index=index,
    )

    result = StrategyV2BacktestRunner(
        code=code,
        frames=frames,
        initial_capital=100_000,
        params={},
        commission=0,
        slippage=0,
    ).run()

    assert len(result["closedTrades"]) >= 4
    assert all(trade["type"] != "open_short" for trade in result["rawTrades"])
    for closed in result["closedTrades"]:
        symbol = closed["symbol"]
        entry = next(
            trade for trade in result["rawTrades"]
            if trade["symbol"] == symbol and trade["time"] == closed["entry_time"] and trade["type"] == "open_long"
        )
        exit_execution = next(
            trade for trade in result["rawTrades"]
            if trade["symbol"] == symbol and trade["time"] == closed["exit_time"] and trade["type"] == "close_long"
        )
        entry_position = index.get_loc(pd.Timestamp(entry["time"]).tz_localize(None))
        exit_position = index.get_loc(pd.Timestamp(exit_execution["time"]).tz_localize(None))
        assert pd.Timestamp(entry["signal_time"]).tz_localize(None) == index[entry_position - 1]
        assert pd.Timestamp(exit_execution["signal_time"]).tz_localize(None) == index[exit_position - 1]
        assert exit_position - entry_position == 5
        assert entry["reason"] == "knn60_multimodal40_knn_fallback_entry"
        assert exit_execution["reason"] == "knn_t_plus_6_open_exit"


def test_non_knn_templates_complete_synthetic_long_only_cnstock_backtests():
    for item in _seed_entries():
        if item["key"] == DEFAULT_KEY:
            continue
        program = compile_strategy_v2(item["code"])
        frames = {
            instrument.key: _template_frame(index, 150)
            for index, instrument in enumerate(program.manifest.universe.instruments)
        }
        frames["CNStock:000300.SH"] = _template_frame(11, 150)
        result = StrategyV2BacktestRunner(
            code=item["code"], frames=frames, initial_capital=100_000, commission=0, slippage=0,
        ).run()

        assert result["engine"]["version"] == "quantdinger-strategy-api-v2", item["key"]
        assert result["equityCurve"], item["key"]
        assert all(trade["type"] != "open_short" for trade in result["rawTrades"]), item["key"]
