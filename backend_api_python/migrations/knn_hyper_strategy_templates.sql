-- KNN_Hyper_quantum Strategy API V2 adaptations.
-- Reviewed upstream commit: 52add50a40bab6a70de51884da3f80349bdeedaa
-- Research-only defaults; no external historical result is a KCPQ performance claim.

DELETE FROM qd_script_templates
WHERE metadata->>'source' = 'knn_hyper_quantum'
  AND template_key NOT IN (
    'strategy_v2_kh_ma_cross',
    'strategy_v2_kh_macd',
    'strategy_v2_kh_macd_5_10_6',
    'strategy_v2_kh_rsi_reversal',
    'strategy_v2_kh_boll_reversion',
    'strategy_v2_kh_kdj_macd',
    'strategy_v2_kh_macd_kdj_resonance',
    'strategy_v2_kh_arbr_reversal',
    'strategy_v2_kh_cci_reversal',
    'strategy_v2_kh_obv_trend',
    'strategy_v2_kh_sar_trend',
    'strategy_v2_kh_expma_cross',
    'strategy_v2_kh_stoch_rsi',
    'strategy_v2_kh_adx_macd',
    'strategy_v2_kh_aroon',
    'strategy_v2_kh_volume_breakout',
    'strategy_v2_kh_donchian_breakout',
    'strategy_v2_kh_rsi_bollinger_mean_reversion',
    'strategy_v2_kh_ma_adx_trend',
    'strategy_v2_kh_trend_combo',
    'strategy_v2_kh_reversal_combo',
    'strategy_v2_kh_balanced_combo',
    'strategy_v2_kh_majority_vote',
    'strategy_v2_kh_momentum_rotation',
    'strategy_v2_kh_knn60_multimodal40'
);

INSERT INTO qd_script_templates
(template_key, asset_type, title, description, code, param_schema, tags, icon, accent, sort_order, is_active, metadata, updated_at)
VALUES
('strategy_v2_kh_ma_cross', 'script', 'MA5/MA20 Trend Following', 'Qbot-inspired moving-average trend following.', $kh$RULE_NAME = "ma_cross"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 20, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_macd', 'script', 'MACD Trend Conversion', 'MACD line, signal and histogram trend conversion.', $kh$RULE_NAME = "macd"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 21, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_macd_5_10_6', 'script', 'MACD 5/10/6 Crossover', 'Configurable-source MACD(5,10,6) crossover.', $kh$RULE_NAME = "macd_5_10_6"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 22, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_rsi_reversal', 'script', 'RSI Oversold Reversal', 'RSI oversold entry and overbought exit.', $kh$RULE_NAME = "rsi_reversal"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 23, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_boll_reversion', 'script', 'Bollinger Lower-Band Reversion', 'Lower-band entry and middle-band exit.', $kh$RULE_NAME = "boll_reversion"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 24, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_kdj_macd', 'script', 'MACD Entry and KDJ Exit', 'MACD crossover entry with KDJ weakening exit.', $kh$RULE_NAME = "kdj_macd"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 25, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_macd_kdj_resonance', 'script', 'MACD and KDJ Resonance', 'MACD(5,10,6) crossover with KDJ confirmation.', $kh$RULE_NAME = "macd_kdj_resonance"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 26, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_arbr_reversal', 'script', 'ARBR Oversold Reversal', 'ARBR sentiment oversold reversal.', $kh$RULE_NAME = "arbr_reversal"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 27, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_cci_reversal', 'script', 'CCI Oversold Recovery', 'CCI recovery entry and overbought exit.', $kh$RULE_NAME = "cci_reversal"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 28, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_obv_trend', 'script', 'OBV Trend Confirmation', 'On-balance-volume trend confirmation.', $kh$RULE_NAME = "obv_trend"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 29, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_sar_trend', 'script', 'Parabolic SAR Trend', 'Causal parabolic SAR trend transitions.', $kh$RULE_NAME = "sar_trend"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 30, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_expma_cross', 'script', 'EXPMA 5/10 Crossover', 'Fast and slow exponential-average crossover.', $kh$RULE_NAME = "expma_cross"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 31, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_stoch_rsi', 'script', 'Stochastic RSI Reversion', 'Stochastic RSI oversold and overbought reversion.', $kh$RULE_NAME = "stoch_rsi"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 32, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_adx_macd', 'script', 'EMA ADX MACD Trend', 'EMA stack with ADX and MACD trend confirmation.', $kh$RULE_NAME = "adx_macd"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 33, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_aroon', 'script', 'Aroon Trend Strength', 'Aroon up/down trend-strength strategy.', $kh$RULE_NAME = "aroon"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 34, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_volume_breakout', 'script', 'Volume-Confirmed Breakout', 'Twenty-day price breakout confirmed by volume.', $kh$RULE_NAME = "volume_breakout"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 35, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_donchian_breakout', 'script', 'Donchian Breakout Expert', 'Donchian breakout signal-expert adaptation.', $kh$RULE_NAME = "donchian_breakout"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 36, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_rsi_bollinger_mean_reversion', 'script', 'RSI Bollinger Mean-Reversion Expert', 'RSI and Bollinger mean-reversion signal-expert adaptation.', $kh$RULE_NAME = "rsi_bollinger_mean_reversion"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 37, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_ma_adx_trend', 'script', 'MA ADX Trend Expert', 'Moving-average and ADX trend signal-expert adaptation.', $kh$RULE_NAME = "ma_adx_trend"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_rule_output(bars, RULE_NAME)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 38, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_trend_combo', 'script', 'Trend Combination', 'Weighted combination adapted from KNN_Hyper_quantum rule scores.', $kh$RULE_NAME = "trend_combo"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_combo_output(bars, [('ma_cross', 0.3), ('macd', 0.25), ('aroon', 0.25), ('volume_breakout', 0.2)], 0.3, -0.05)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 50, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_reversal_combo', 'script', 'Reversal Combination', 'Weighted combination adapted from KNN_Hyper_quantum rule scores.', $kh$RULE_NAME = "reversal_combo"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_combo_output(bars, [('rsi_reversal', 0.4), ('boll_reversion', 0.3), ('stoch_rsi', 0.3)], 0.25, -0.15)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 51, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_balanced_combo', 'script', 'Balanced Combination', 'Weighted combination adapted from KNN_Hyper_quantum rule scores.', $kh$RULE_NAME = "balanced_combo"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score


# @param target_pct float 0.3 range=0.05:1:0.05

def initialize(context):
    g.symbol = "CNStock:600519.SH"
    context.set_universe([g.symbol])
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True)
    context.set_warmup(180)


def handle_data(context, data):
    target_pct = float(context.params.get("target_pct", 0.30))
    bars = get_history(180, "1d", ["open", "high", "low", "close", "volume"], g.symbol)
    if len(bars) < 90:
        return
    score, buy, sell = kh_combo_output(bars, [('ma_cross', 0.18), ('macd', 0.16), ('aroon', 0.14), ('volume_breakout', 0.12), ('rsi_reversal', 0.16), ('stoch_rsi', 0.12), ('boll_reversion', 0.12)], 0.22, -0.08)
    is_long = float(get_position(g.symbol).amount or 0.0) > 0
    if bool(buy.iloc[-1]) and not is_long:
        order_target_percent(g.symbol, target_pct, reason=RULE_NAME + "_entry")
    elif bool(sell.iloc[-1]) and is_long:
        order_target_percent(g.symbol, 0.0, reason=RULE_NAME + "_exit")
$kh$, '{"params":[{"name":"target_pct","type":"percent","default":0.3,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","script"]'::jsonb, 'appstore', 'blue', 52, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_majority_vote', 'portfolio_strategy', 'Majority Vote Expert', 'Four causal signal experts combined by same-date cross-sectional ranks and a majority state vote.', $kh$EXPERT_MODE = "majority_vote"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score




def kh_cross_sectional_snapshot(history, mode, lookback=20):
    current_day = max(pd.Timestamp(bars.index[-1]) for bars in history.values() if len(bars))
    if mode == "momentum_rotation":
        raw = {}
        for symbol, bars in history.items():
            if len(bars) < lookback + 21 or pd.Timestamp(bars.index[-1]) != current_day:
                continue
            close = bars["close"].astype(float)
            momentum = float(close.iloc[-1] / close.iloc[-lookback - 1] - 1)
            volatility = float((close / close.shift() - 1).iloc[-lookback:].std())
            if np.isfinite(momentum) and np.isfinite(volatility) and volatility > 0:
                raw[symbol] = momentum / volatility
        scores = pd.Series(raw, dtype=float)
        ranks = scores.rank(method="average", pct=True)
        votes = pd.Series(np.select([ranks.ge(0.90), ranks.ge(0.75), ranks.le(0.25)], [2.0, 1.0, -1.0], default=0.0), index=scores.index).where(ranks.notna())
        return scores, votes
    names = ["donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend", "momentum_rotation"]
    raw_columns = {}
    vote_columns = {}
    for name in names[:3]:
        raw_values = {}
        votes = {}
        for symbol, bars in history.items():
            if len(bars) < 90 or pd.Timestamp(bars.index[-1]) != current_day:
                continue
            score, buy, sell = kh_rule_output(bars, name)
            value = float(score.iloc[-1])
            raw_values[symbol] = value
            votes[symbol] = float(buy.iloc[-1]) - float(sell.iloc[-1]) if np.isfinite(value) else np.nan
        raw_columns[name] = pd.Series(raw_values, dtype=float)
        vote_columns[name] = pd.Series(votes, dtype=float)
    momentum_scores, momentum_votes = kh_cross_sectional_snapshot(history, "momentum_rotation", lookback)
    raw_columns["momentum_rotation"] = momentum_scores
    vote_columns["momentum_rotation"] = momentum_votes
    raw_frame = pd.DataFrame(raw_columns)
    vote_frame = pd.DataFrame(vote_columns)
    ready = vote_frame.notna().sum(axis=1) >= 2
    score = raw_frame.rank(axis=0, method="average", pct=True).mean(axis=1).where(ready)
    votes = vote_frame.clip(-1, 1).sum(axis=1).clip(-2, 2).where(ready)
    return score, votes


# @param top_n int 3 range=1:10:1
# @param max_exposure float 0.95 range=0.05:1:0.05

def initialize(context):
    g.universe = [
        "CNStock:600519.SH", "CNStock:601318.SH", "CNStock:600036.SH", "CNStock:601899.SH", "CNStock:600900.SH",
        "CNStock:000001.SZ", "CNStock:000858.SZ", "CNStock:002594.SZ", "CNStock:000651.SZ", "CNStock:601088.SH",
    ]
    context.set_universe(g.universe)
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True, selection_mode="cross_sectional_rank")
    context.set_warmup(120)


def handle_data(context, data):
    top_n = int(context.params.get("top_n", 3))
    max_exposure = float(context.params.get("max_exposure", 0.95))
    lookback = int(context.params.get("lookback", 20))
    history = get_history(max(120, lookback + 21), "1d", ["open", "high", "low", "close", "volume"], g.universe)
    if len(history) == 0:
        return
    scores, votes = kh_cross_sectional_snapshot(history, EXPERT_MODE, lookback)
    eligible = scores.where(votes > 0).dropna().sort_values(ascending=False, kind="stable")
    selected = list(eligible.head(top_n).index)
    for symbol in get_positions().keys():
        if symbol not in selected:
            order_target_percent(symbol, 0.0, reason=EXPERT_MODE + "_removed")
    weight = max_exposure / len(selected) if selected else 0.0
    for symbol in selected:
        order_target_percent(symbol, weight, reason=EXPERT_MODE + "_selected")
$kh$, '{"params":[{"name":"top_n","type":"integer","default":3,"min":1,"max":10,"step":1,"labelKey":"strategyV2.params.topN"},{"name":"max_exposure","type":"percent","default":0.95,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","portfolio_strategy"]'::jsonb, 'appstore', 'blue', 60, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_momentum_rotation', 'portfolio_strategy', 'Momentum Rotation Expert', 'Same-date volatility-adjusted momentum ranks over a fixed A-share research universe.', $kh$EXPERT_MODE = "momentum_rotation"

import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_ema(values, span):
    return values.ewm(span=span, adjust=False).mean()


def kh_rsi(close, window=14):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def kh_macd(close, fast=12, slow=26, signal=9):
    line = kh_ema(close, fast) - kh_ema(close, slow)
    signal_line = kh_ema(line, signal)
    return line, signal_line, line - signal_line


def kh_kdj(bars, window=9):
    low_n = bars["low"].rolling(window).min()
    high_n = bars["high"].rolling(window).max()
    rsv = 100 * (bars["close"] - low_n) / (high_n - low_n).replace(0, np.nan)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    return k.fillna(50), d.fillna(50), (3 * k - 2 * d).fillna(50)


def kh_adx(bars, window=14):
    high, low, close = bars["high"], bars["low"], bars["close"]
    plus_dm = high.diff().where((high.diff() > -low.diff()) & (high.diff() > 0), 0)
    minus_dm = (-low.diff()).where((-low.diff() > high.diff()) & (-low.diff() > 0), 0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(window).mean()
    plus_di = 100 * plus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.rolling(window).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(window).mean().fillna(0)


def kh_aroon(bars, window=25):
    def since_high(values):
        return window - 1 - int(np.argmax(values))
    def since_low(values):
        return window - 1 - int(np.argmin(values))
    high_since = bars["high"].rolling(window).apply(since_high, raw=True)
    low_since = bars["low"].rolling(window).apply(since_low, raw=True)
    up = (100 * (window - high_since) / window).fillna(0)
    down = (100 * (window - low_since) / window).fillna(0)
    return up, down


def kh_sar(bars, step=0.02, max_step=0.20):
    high = bars["high"].to_numpy(dtype=float)
    low = bars["low"].to_numpy(dtype=float)
    values = np.full(len(bars), np.nan, dtype=float)
    if not len(bars):
        return pd.Series(values, index=bars.index, dtype=float)
    values[0] = low[0]
    uptrend = True
    extreme = high[0]
    acceleration = step
    for index in range(1, len(bars)):
        candidate = values[index - 1] + acceleration * (extreme - values[index - 1])
        if uptrend:
            candidate = min(candidate, low[index - 1])
            if index > 1:
                candidate = min(candidate, low[index - 2])
            if low[index] < candidate:
                uptrend = False
                values[index] = extreme
                extreme = low[index]
                acceleration = step
            else:
                values[index] = candidate
                if high[index] > extreme:
                    extreme = high[index]
                    acceleration = min(acceleration + step, max_step)
        else:
            candidate = max(candidate, high[index - 1])
            if index > 1:
                candidate = max(candidate, high[index - 2])
            if high[index] > candidate:
                uptrend = True
                values[index] = extreme
                extreme = high[index]
                acceleration = step
            else:
                values[index] = candidate
                if low[index] < extreme:
                    extreme = low[index]
                    acceleration = min(acceleration + step, max_step)
    return pd.Series(values, index=bars.index, dtype=float)


def kh_wilder(values, window=14):
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def kh_expert_output(bars, name):
    close, high, low = bars["close"].astype(float), bars["high"].astype(float), bars["low"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = kh_wilder(true_range)
    if name == "ma_adx_trend":
        ema_fast = close.ewm(span=20, adjust=False, min_periods=20).mean()
        ema_slow = close.ewm(span=60, adjust=False, min_periods=60).mean()
        up, down = high.diff(), -low.diff()
        plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
        minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
        plus_di = 100 * kh_wilder(plus_dm) / atr
        minus_di = 100 * kh_wilder(minus_dm) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = kh_wilder(dx)
        ready = ema_slow.notna() & adx.notna() & atr.gt(0)
        state = (np.sign(ema_fast - ema_slow) * (1 + adx.ge(20).astype(int))).where(ready)
        score = ((ema_fast / ema_slow - 1) * (1 + adx.fillna(0) / 100)).where(ready)
        return score, state.gt(0), state.lt(0)
    if name == "donchian_breakout":
        upper = high.rolling(55, min_periods=55).max().shift()
        lower = low.rolling(20, min_periods=20).min().shift()
        kind = "breakout"
        basis = close.rolling(20, min_periods=20).mean()
        oscillator = pd.Series(np.nan, index=bars.index)
    elif name == "rsi_bollinger_mean_reversion":
        returns = close / previous_close - 1
        average_gain = kh_wilder(returns.clip(lower=0))
        average_loss = kh_wilder(-returns.clip(upper=0))
        rs = average_gain / average_loss.replace(0, np.nan)
        oscillator = (100 - 100 / (1 + rs)).where(average_loss.gt(0), 100.0).where(average_gain.notna())
        basis = close.rolling(20, min_periods=20).mean()
        deviation = close.rolling(20, min_periods=20).std()
        upper = basis
        lower = basis - 2 * deviation
        kind = "mean_reversion"
    else:
        empty = pd.Series(False, index=bars.index)
        return pd.Series(np.nan, index=bars.index), empty, empty
    prices = close.to_numpy(dtype=float)
    upper_values = upper.to_numpy(dtype=float)
    lower_values = lower.to_numpy(dtype=float)
    basis_values = basis.to_numpy(dtype=float)
    oscillator_values = oscillator.to_numpy(dtype=float)
    atr_values = atr.to_numpy(dtype=float)
    states = np.full(len(bars), np.nan, dtype=float)
    state = 0
    trailing = np.nan
    for index in range(len(bars)):
        price = prices[index]
        if kind == "breakout":
            channel_high, channel_low, volatility = upper_values[index], lower_values[index], atr_values[index]
            if not kh_all_finite([price, channel_high, channel_low, volatility]):
                state, trailing = 0, np.nan
                states[index] = state
                continue
            if state == 1:
                trailing = max(trailing, price - 2 * volatility)
                if price < channel_low or price < trailing:
                    state, trailing = -1, np.nan
            elif state == -1:
                state = 0
            if state == 0 and price > channel_high:
                state, trailing = 1, price - 2 * volatility
        else:
            middle, rsi = basis_values[index], oscillator_values[index]
            if not kh_all_finite([price, lower_values[index], middle, rsi]):
                state = 0
                states[index] = state
                continue
            if state == 1 and (rsi > 55 or price > middle):
                state = -1
            elif state == -1:
                state = 0
            if state == 0 and rsi < 35 and price < lower_values[index]:
                state = 1
        states[index] = state
    state_series = pd.Series(states, index=bars.index)
    if kind == "breakout":
        score = close / upper - 1 + state_series.fillna(0) * 0.001
    else:
        score = (basis - close) / close.rolling(20, min_periods=20).std().replace(0, np.nan) - oscillator / 100
    return score, state_series.gt(0), state_series.lt(0)


def kh_rule_output(bars, name):
    close, high, low, volume = bars["close"], bars["high"], bars["low"], bars["volume"]
    empty = pd.Series(False, index=bars.index)
    if name == "ma_cross":
        short, long = close.rolling(5).mean(), close.rolling(20).mean()
        score = pd.Series(np.where(short > long, 0.65, -0.35), index=bars.index)
        return score, short > long, short <= long
    if name in ("macd", "macd_5_10_6"):
        fast, slow, signal = (5, 10, 6) if name == "macd_5_10_6" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        score = (hist / close.rolling(20).std().replace(0, np.nan)).clip(-1, 1).fillna(0)
        if name == "macd":
            return score, (line > sig) & (hist > 0), (line <= sig) | (hist <= 0)
        return score, (line > sig) & (line.shift(1) <= sig.shift(1)), (line < sig) & (line.shift(1) >= sig.shift(1))
    if name == "rsi_reversal":
        value = kh_rsi(close)
        return ((50 - value) / 50).clip(-1, 1), value < 35, value > 75
    if name == "boll_reversion":
        middle = close.rolling(20).mean()
        deviation = close.rolling(20).std()
        upper, lower = middle + 2 * deviation, middle - 2 * deviation
        score = ((middle - close) / (upper - lower).replace(0, np.nan) * 2).clip(-1, 1).fillna(0)
        return score, close < lower, close > middle
    if name in ("kdj_macd", "macd_kdj_resonance"):
        fast, slow, signal = (5, 10, 6) if name == "macd_kdj_resonance" else (12, 26, 9)
        line, sig, hist = kh_macd(close, fast, slow, signal)
        k, d, j = kh_kdj(bars)
        macd_up = (line > sig) & (line.shift(1) <= sig.shift(1))
        if name == "kdj_macd":
            score = (0.6 * np.sign(hist.fillna(0)) + 0.4 * ((j - d) / 100).clip(-1, 1)).clip(-1, 1)
            return score, macd_up, (j < d) & (j.shift(1) >= d.shift(1))
        score = (0.55 * np.sign(hist.fillna(0)) + 0.45 * ((k - d) / 100).clip(-1, 1)).clip(-1, 1)
        return score, macd_up & (k > d) & (j < 90), (line < sig) | ((k < d) & (j > 70))
    if name == "arbr_reversal":
        ar = 100 * (high - bars["open"]).rolling(26).sum() / (bars["open"] - low).rolling(26).sum().replace(0, np.nan)
        previous = close.shift(1)
        br = 100 * (high - previous).clip(lower=0).rolling(26).sum() / (previous - low).clip(lower=0).rolling(26).sum().replace(0, np.nan)
        ar, br = ar.replace([np.inf, -np.inf], np.nan).fillna(100), br.replace([np.inf, -np.inf], np.nan).fillna(100)
        score = ((100 - ar) / 100 * 0.4 + (100 - br) / 100 * 0.6).clip(-1, 1)
        return score, (ar < 70) & (br < 70), (ar > 150) | (br > 300)
    if name == "cci_reversal":
        typical = (high + low + close) / 3
        mean = typical.rolling(14).mean()
        deviation = typical.rolling(14).apply(lambda values: sum(abs(value - sum(values) / len(values)) for value in values) / len(values), raw=True)
        value = ((typical - mean) / (0.015 * deviation.replace(0, np.nan))).replace([np.inf, -np.inf], np.nan).fillna(0)
        return (value / 200).clip(-1, 1), (value > -100) & (value.shift(1) <= -100), value > 100
    if name == "obv_trend":
        value = (np.sign(close.diff()).fillna(0) * volume.fillna(0)).cumsum()
        mean = value.rolling(20).mean()
        score = ((value - mean) / volume.rolling(20).sum().replace(0, np.nan)).clip(-1, 1).fillna(0)
        return score, (value > mean) & (value.diff() > 0), (value < mean) & (value.diff() < 0)
    if name == "sar_trend":
        value = kh_sar(bars)
        score = (close / value.replace(0, np.nan) - 1).mul(10).clip(-1, 1).fillna(0)
        return score, (close > value) & (close.shift(1) <= value.shift(1)), (close < value) & (close.shift(1) >= value.shift(1))
    if name == "expma_cross":
        fast, slow = kh_ema(close, 5), kh_ema(close, 10)
        score = (fast / slow.replace(0, np.nan) - 1).mul(20).clip(-1, 1).fillna(0)
        return score, (fast > slow) & (fast.shift(1) <= slow.shift(1)), (fast < slow) & (fast.shift(1) >= slow.shift(1))
    if name == "stoch_rsi":
        rsi = kh_rsi(close)
        low_rsi, high_rsi = rsi.rolling(14).min(), rsi.rolling(14).max()
        value = (100 * (rsi - low_rsi) / (high_rsi - low_rsi).replace(0, np.nan)).fillna(50)
        return ((50 - value) / 50).clip(-1, 1), value < 20, value > 80
    if name == "adx_macd":
        ema13, ema55, ema89 = kh_ema(close, 13), kh_ema(close, 55), kh_ema(close, 89)
        _, _, hist = kh_macd(close)
        adx = kh_adx(bars)
        trend = (ema13 > ema55) & (ema55 > ema89)
        score = (0.5 * np.where(trend, 1, -1) + 0.3 * np.sign(hist.fillna(0)) + 0.2 * (adx / 50)).clip(-1, 1)
        buy = trend & (adx <= 35) & (adx > adx.shift(1)) & (hist > hist.shift(1))
        return score, buy, (~trend) | (hist < hist.shift(1))
    if name == "aroon":
        up, down = kh_aroon(bars)
        difference = up - down
        return (difference / 100).clip(-1, 1), ((up + down) > 50) & (difference > 0), difference < 0
    if name == "volume_breakout":
        high20, low10 = high.rolling(20).max().shift(1), low.rolling(10).min().shift(1)
        ratio = volume / volume.rolling(20).mean()
        score = (0.7 * (close / high20 - 1) * 10 + 0.3 * (ratio - 1)).clip(-1, 1).fillna(0)
        return score, (close > high20) & ((ratio > 1.3) if name == "volume_breakout" else True), close < low10
    if name in ("donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend"):
        return kh_expert_output(bars, name)
    return pd.Series(0.0, index=bars.index), empty, empty


def kh_combo_output(bars, members, buy_score, sell_score):
    total = sum(weight for _, weight in members)
    score = pd.Series(0.0, index=bars.index)
    for name, weight in members:
        member_score, _, _ = kh_rule_output(bars, name)
        score = score + member_score * weight / total
    return score, score >= buy_score, score <= sell_score




def kh_cross_sectional_snapshot(history, mode, lookback=20):
    current_day = max(pd.Timestamp(bars.index[-1]) for bars in history.values() if len(bars))
    if mode == "momentum_rotation":
        raw = {}
        for symbol, bars in history.items():
            if len(bars) < lookback + 21 or pd.Timestamp(bars.index[-1]) != current_day:
                continue
            close = bars["close"].astype(float)
            momentum = float(close.iloc[-1] / close.iloc[-lookback - 1] - 1)
            volatility = float((close / close.shift() - 1).iloc[-lookback:].std())
            if np.isfinite(momentum) and np.isfinite(volatility) and volatility > 0:
                raw[symbol] = momentum / volatility
        scores = pd.Series(raw, dtype=float)
        ranks = scores.rank(method="average", pct=True)
        votes = pd.Series(np.select([ranks.ge(0.90), ranks.ge(0.75), ranks.le(0.25)], [2.0, 1.0, -1.0], default=0.0), index=scores.index).where(ranks.notna())
        return scores, votes
    names = ["donchian_breakout", "rsi_bollinger_mean_reversion", "ma_adx_trend", "momentum_rotation"]
    raw_columns = {}
    vote_columns = {}
    for name in names[:3]:
        raw_values = {}
        votes = {}
        for symbol, bars in history.items():
            if len(bars) < 90 or pd.Timestamp(bars.index[-1]) != current_day:
                continue
            score, buy, sell = kh_rule_output(bars, name)
            value = float(score.iloc[-1])
            raw_values[symbol] = value
            votes[symbol] = float(buy.iloc[-1]) - float(sell.iloc[-1]) if np.isfinite(value) else np.nan
        raw_columns[name] = pd.Series(raw_values, dtype=float)
        vote_columns[name] = pd.Series(votes, dtype=float)
    momentum_scores, momentum_votes = kh_cross_sectional_snapshot(history, "momentum_rotation", lookback)
    raw_columns["momentum_rotation"] = momentum_scores
    vote_columns["momentum_rotation"] = momentum_votes
    raw_frame = pd.DataFrame(raw_columns)
    vote_frame = pd.DataFrame(vote_columns)
    ready = vote_frame.notna().sum(axis=1) >= 2
    score = raw_frame.rank(axis=0, method="average", pct=True).mean(axis=1).where(ready)
    votes = vote_frame.clip(-1, 1).sum(axis=1).clip(-2, 2).where(ready)
    return score, votes


# @param lookback int 20 range=10:120:5
# @param top_n int 3 range=1:10:1
# @param max_exposure float 0.95 range=0.05:1:0.05

def initialize(context):
    g.universe = [
        "CNStock:600519.SH", "CNStock:601318.SH", "CNStock:600036.SH", "CNStock:601899.SH", "CNStock:600900.SH",
        "CNStock:000001.SZ", "CNStock:000858.SZ", "CNStock:002594.SZ", "CNStock:000651.SZ", "CNStock:601088.SH",
    ]
    context.set_universe(g.universe)
    context.set_benchmark("CNStock:000300.SH")
    context.subscribe(frequency="1d")
    context.set_metadata(direction_mode="long_only", research_only=True, selection_mode="cross_sectional_rank")
    context.set_warmup(120)


def handle_data(context, data):
    top_n = int(context.params.get("top_n", 3))
    max_exposure = float(context.params.get("max_exposure", 0.95))
    lookback = int(context.params.get("lookback", 20))
    history = get_history(max(120, lookback + 21), "1d", ["open", "high", "low", "close", "volume"], g.universe)
    if len(history) == 0:
        return
    scores, votes = kh_cross_sectional_snapshot(history, EXPERT_MODE, lookback)
    eligible = scores.where(votes > 0).dropna().sort_values(ascending=False, kind="stable")
    selected = list(eligible.head(top_n).index)
    for symbol in get_positions().keys():
        if symbol not in selected:
            order_target_percent(symbol, 0.0, reason=EXPERT_MODE + "_removed")
    weight = max_exposure / len(selected) if selected else 0.0
    for symbol in selected:
        order_target_percent(symbol, weight, reason=EXPERT_MODE + "_selected")
$kh$, '{"params":[{"name":"lookback","type":"integer","default":20,"min":10,"max":120,"step":5,"labelKey":"strategyV2.params.lookback"},{"name":"top_n","type":"integer","default":3,"min":1,"max":10,"step":1,"labelKey":"strategyV2.params.topN"},{"name":"max_exposure","type":"percent","default":0.95,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","portfolio_strategy"]'::jsonb, 'appstore', 'blue', 70, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true}'::jsonb, NOW()),
('strategy_v2_kh_knn60_multimodal40', 'portfolio_strategy', 'KNN60 + Multimodal40 (KNN Fallback)', 'Default causal A-share cross-sectional KNN; explicit 100% KNN fallback until trained multimodal predictions are supplied.', $kh$import numpy as np
import pandas as pd


def kh_all_finite(values):
    return all(bool(value) for value in np.isfinite(np.asarray(values, dtype=np.float64)).reshape(-1))


def kh_knn_features(bars):
    close, high, low, volume = (bars[column].astype(float) for column in ("close", "high", "low", "volume"))
    previous_close = close.shift()
    returns = close / previous_close - 1
    true_range = pd.concat([high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1).max(axis=1)
    atr = true_range.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    up, down = high.diff(), -low.diff()
    plus_dm = up.where(up.gt(down) & up.gt(0), 0.0)
    minus_dm = down.where(down.gt(up) & down.gt(0), 0.0)
    plus_di = 100 * plus_dm.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / atr
    minus_di = 100 * minus_dm.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / atr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    typical = (high + low + close) / 3
    money = typical * volume
    direction = typical.diff()
    positive = money.where(direction.gt(0), 0.0).where(direction.notna()).rolling(14, min_periods=14).sum()
    negative = money.where(direction.lt(0), 0.0).where(direction.notna()).rolling(14, min_periods=14).sum()
    mfi = 100 - 100 / (1 + positive / negative.replace(0, np.nan))
    price_volume = close * volume
    vwma = price_volume.rolling(20, min_periods=20).sum() / volume.rolling(20, min_periods=20).sum().replace(0, np.nan)
    sma = close.rolling(20, min_periods=20).mean()
    difference = vwma - sma
    prior = difference.shift()
    state = pd.Series(0.0, index=bars.index).where(vwma.notna())
    state = state.mask(prior.le(0) & difference.gt(0), 1.0)
    state = state.mask(prior.ge(0) & difference.lt(0), -1.0)
    volume_change = volume / volume.rolling(5, min_periods=5).mean().replace(0, np.nan) - 1
    return pd.DataFrame({"state": state, "adx": adx, "mfi": mfi, "volume_change": volume_change}, index=bars.index)


def kh_linear_quantile(values, levels):
    ordered = sorted(float(value) for value in np.asarray(values, dtype=np.float64).reshape(-1))
    if not ordered:
        return np.full(len(levels), np.nan, dtype=np.float64)
    quantiles = []
    for level in levels:
        position = (len(ordered) - 1) * float(level)
        lower = int(position)
        upper = min(lower + 1, len(ordered) - 1)
        fraction = position - lower
        quantiles.append(ordered[lower] + fraction * (ordered[upper] - ordered[lower]))
    return np.asarray(quantiles, dtype=np.float64)


def kh_knn_quantiles(sample_features, sample_targets, query, neighbors=12):
    samples = np.asarray(sample_features, dtype=np.float64)
    targets = np.asarray(sample_targets, dtype=np.float64)
    requested = np.asarray(query, dtype=np.float64).reshape(1, -1)
    if len(samples) < max(20, neighbors) or not kh_all_finite(samples) or not kh_all_finite(targets) or not kh_all_finite(requested):
        return np.array([np.nan, np.nan, np.nan], dtype=np.float64)
    distances = [float(sum((samples[index] - requested[0]) ** 2)) for index in range(len(samples))]
    nearest = sorted(range(len(samples)), key=lambda index: (distances[index], index))[:neighbors]
    return kh_linear_quantile(targets[nearest], [0.10, 0.50, 0.90])


def kh_same_day_average_pct_rank(values, valid, dates, index):
    ranked = np.full(len(values), np.nan, dtype=np.float64)
    groups = {}
    for position, date in enumerate(dates):
        if valid[position] and np.isfinite(values[position]):
            groups.setdefault(date, []).append(position)
    for positions in groups.values():
        ordered = sorted(positions, key=lambda position: (float(values[position]), position))
        start = 0
        while start < len(ordered):
            end = start + 1
            while end < len(ordered) and values[ordered[end]] == values[ordered[start]]:
                end = end + 1
            average_rank = (start + 1 + end) / 2
            for position in ordered[start:end]:
                ranked[position] = average_rank / len(ordered)
            start = end
    return pd.Series(ranked, index=index)


def kh_blend_predictions(knn, multimodal):
    """Blend decision ranks; never present the result as a return quantile."""
    result = pd.DataFrame(index=knn.index)
    columns = ["q10", "q50", "q90"]
    knn_values = knn[columns].to_numpy(dtype=float)
    knn_valid = np.asarray([
        kh_all_finite(row) and row[0] <= row[1] <= row[2]
        for row in knn_values
    ], dtype=bool)
    dates = list(knn["date"])
    knn_rank = kh_same_day_average_pct_rank(knn_values[:, 1], knn_valid, dates, knn.index)
    multi_values = multimodal.reindex(knn.index)[columns].to_numpy(dtype=float) if len(multimodal) else np.full(knn_values.shape, np.nan)
    multi_valid = np.asarray([
        kh_all_finite(row) and row[0] <= row[1] <= row[2]
        for row in multi_values
    ], dtype=bool)
    multi_rank = kh_same_day_average_pct_rank(multi_values[:, 1], multi_valid, dates, knn.index)
    both = knn_valid & multi_valid
    result["knn_rank"] = knn_rank
    result["multimodal_rank"] = multi_rank
    result["hybrid_score"] = knn_rank.where(knn_valid)
    result.loc[both, "hybrid_score"] = 0.60 * knn_rank.loc[both] + 0.40 * multi_rank.loc[both]
    result["effective_knn_weight"] = np.where(knn_valid, np.where(both, 0.60, 1.0), 0.0)
    result["effective_multimodal_weight"] = np.where(both, 0.40, 0.0)
    result["fallback_reason"] = np.select([~knn_valid, both], ["knn_missing_or_invalid", ""], default="multimodal_missing_or_invalid")
    result["score"] = result["hybrid_score"]
    return result


def kh_knn_predictions(history, benchmark, state, initial_sessions=60, calibration_sessions=60):
    samples = []
    queries = []
    for symbol, bars in history.items():
        if bars.empty:
            continue
        features = kh_knn_features(bars)
        for position in range(len(bars)):
            day = pd.Timestamp(bars.index[position])
            row = features.iloc[position]
            if row["state"] in (-1.0, 1.0) and kh_all_finite(row[["adx", "mfi", "volume_change"]].to_numpy(dtype=float)):
                item = {"key": symbol + "|" + str(day), "symbol": symbol, "date": day, "state": float(row["state"]), "features": row[["adx", "mfi", "volume_change"]].to_numpy(dtype=float)}
                queries.append(item)
                if position + 6 < len(bars):
                    entry_day = bars.index[position + 1]
                    exit_day = bars.index[position + 6]
                    entry = float(bars["open"].iloc[position + 1])
                    exit_price = float(bars["open"].iloc[position + 6])
                    benchmark_prices = benchmark["open"].reindex([entry_day, exit_day]).to_numpy(dtype=float)
                    prices = np.asarray([entry, exit_price, benchmark_prices[0], benchmark_prices[1]], dtype=np.float64)
                    if kh_all_finite(prices) and all(price > 0 for price in prices):
                        matured = dict(item)
                        matured["target"] = exit_price / entry - 1 - (benchmark_prices[1] / benchmark_prices[0] - 1)
                        matured["label_end"] = pd.Timestamp(exit_day)
                        samples.append(matured)
    current_day = max(pd.Timestamp(bars.index[-1]) for bars in history.values() if len(bars))
    queries = [row for row in queries if row["date"] == current_day]
    samples = sorted(
        [row for row in samples if np.isfinite(row["target"]) and row["label_end"] < current_day and row["date"] < current_day],
        key=lambda row: (row["date"], row["symbol"], row["label_end"], row["key"]),
    )
    query_index = pd.Index([row["key"] for row in queries])
    raw = pd.DataFrame(np.full((len(queries), 3), np.nan), index=query_index, columns=["q10", "q50", "q90"])
    raw["date"] = [row["date"] for row in queries]
    if not queries or not samples:
        return raw
    if not hasattr(state, "knn_scaler"):
        dates = sorted(set(row["date"] for row in samples))
        if len(dates) < initial_sessions:
            return raw
        initial_keys = set(row["key"] for row in samples if row["date"] <= dates[initial_sessions - 1])
        initial_features = np.asarray([row["features"] for row in samples if row["key"] in initial_keys], dtype=np.float64)
        if len(initial_features) < 20:
            return raw
        center = np.sum(initial_features, axis=0) / len(initial_features)
        scale = np.sqrt(np.sum((initial_features - center) ** 2, axis=0) / len(initial_features))
        state.knn_scaler = (center.tolist(), np.where(scale > 1e-12, scale, 1.0).tolist())
        state.knn_initial_keys = initial_keys
    center, scale = (np.asarray(value, dtype=np.float64) for value in state.knn_scaler)

    def predict(row, available):
        available = available[-2000:]
        same = [sample for sample in available if sample["state"] == row["state"]]
        features = np.asarray([sample["features"] for sample in same], dtype=np.float64)
        targets = np.asarray([sample["target"] for sample in same], dtype=np.float64)
        return kh_knn_quantiles((features - center) / scale, targets, (row["features"] - center) / scale)

    calibration_dates = sorted(set(row["date"] for row in samples if row["key"] not in state.knn_initial_keys))[-calibration_sessions:]
    residuals = []
    for row in samples:
        if row["key"] in state.knn_initial_keys or row["date"] not in calibration_dates:
            continue
        available = [sample for sample in samples if sample["label_end"] < row["date"] and sample["date"] < row["date"]]
        values = predict(row, available)
        if kh_all_finite(values):
            residuals.append(row["target"] - values)
    if len(residuals) < 20:
        return raw
    residual_values = np.asarray(residuals, dtype=np.float64)
    offsets = np.asarray([
        kh_linear_quantile(residual_values[:, index], [level])[0]
        for index, level in enumerate([0.10, 0.50, 0.90])
    ], dtype=np.float64)
    for position, row in enumerate(queries):
        values = predict(row, samples)
        if kh_all_finite(values):
            raw.iloc[position, :3] = np.sort(values + offsets)
    return raw


# @param top_n int 3 range=1:5:1
# @param max_exposure float 0.95 range=0.05:1:0.05
# @param history_bars int 400 range=180:1200:20
# @param initial_sessions int 60 range=20:250:5
# @param calibration_sessions int 60 range=20:250:5

def initialize(context):
    g.universe = [
        "CNStock:600519.SH", "CNStock:601318.SH", "CNStock:600036.SH", "CNStock:601899.SH", "CNStock:600900.SH",
        "CNStock:000001.SZ", "CNStock:000858.SZ", "CNStock:002594.SZ", "CNStock:000651.SZ", "CNStock:601088.SH",
    ]
    g.benchmark = "CNStock:000300.SH"
    g.clock = 0
    g.entry_clock = {}
    g.exiting = {}
    context.set_universe(g.universe)
    context.set_benchmark(g.benchmark)
    context.subscribe(frequency="1d")
    context.set_metadata(
        direction_mode="long_only",
        research_only=True,
        selection_mode="cross_sectional_rank",
        label_rule="label_end_strictly_before_signal_date",
        execution_rule="signal_close_to_t_plus_1_open_exit_t_plus_6_open",
        multimodal_status="not_configured_knn_weight_1_fallback",
    )
    context.set_warmup(520)


def handle_data(context, data):
    top_n = int(context.params.get("top_n", 3))
    max_exposure = float(context.params.get("max_exposure", 0.95))
    history_bars = int(context.params.get("history_bars", 400))
    initial_sessions = int(context.params.get("initial_sessions", 60))
    calibration_sessions = int(context.params.get("calibration_sessions", 60))
    g.clock = g.clock + 1
    for symbol in list(g.entry_clock.keys()):
        if float(get_position(symbol).amount or 0.0) <= 0:
            g.entry_clock.pop(symbol, None)
            g.exiting.pop(symbol, None)
    for symbol in get_positions().keys():
        if float(get_position(symbol).amount or 0.0) <= 0:
            continue
        if symbol not in g.entry_clock:
            g.entry_clock[symbol] = g.clock
        if symbol in g.exiting or g.clock - int(g.entry_clock[symbol]) >= 5:
            g.exiting[symbol] = True
            order_target_percent(symbol, 0.0, reason="knn_t_plus_6_open_exit")
    history = get_history(history_bars, "1d", ["open", "high", "low", "close", "volume"], g.universe)
    benchmark = get_history(history_bars, "1d", ["open"], g.benchmark)
    knn = kh_knn_predictions(history, benchmark, g, initial_sessions, calibration_sessions)
    blended = kh_blend_predictions(knn, pd.DataFrame(columns=["q10", "q50", "q90"]))
    candidates = blended[blended["score"].notna()].sort_values(["score"], ascending=False, kind="stable")
    selected = list(candidates.head(top_n).index)
    weight = max_exposure / max(1, top_n)
    for key in selected:
        symbol = key.split("|", 1)[0]
        if float(get_position(symbol).amount or 0.0) <= 0:
            g.entry_clock[symbol] = g.clock
            g.exiting.pop(symbol, None)
            order_target_percent(symbol, weight, reason="knn60_multimodal40_knn_fallback_entry")
$kh$, '{"params":[{"name":"top_n","type":"integer","default":3,"min":1,"max":5,"step":1,"labelKey":"strategyV2.params.topN"},{"name":"max_exposure","type":"percent","default":0.95,"min":0.05,"max":1,"step":0.05,"labelKey":"strategyV2.params.targetPosition"},{"name":"history_bars","type":"integer","default":400,"min":180,"max":1200,"step":20,"labelKey":"strategyV2.params.lookback"},{"name":"initial_sessions","type":"integer","default":60,"min":20,"max":250,"step":5,"labelKey":"strategyV2.params.lookback"},{"name":"calibration_sessions","type":"integer","default":60,"min":20,"max":250,"step":5,"labelKey":"strategyV2.params.lookback"}]}'::jsonb, '["strategy-v2","knn-hyper-quantum","a-share","research-only","portfolio_strategy"]'::jsonb, 'appstore', 'blue', 0, TRUE, '{"source":"knn_hyper_quantum","version":1,"apiVersion":2,"upstreamRepository":"https://github.com/zhaozhenxiong/KNN_Hyper_quantum","upstreamCommit":"52add50a40bab6a70de51884da3f80349bdeedaa","researchOnly":true,"default":true,"knnWeight":0.6,"multimodalWeight":0.4,"defaultMode":"knn_fallback","knnFeatures":["adx","mfi","volume_change"],"neighbors":12,"maxAvailableHistory":2000}'::jsonb, NOW())
ON CONFLICT (template_key) DO UPDATE SET
    asset_type = EXCLUDED.asset_type,
    title = EXCLUDED.title,
    description = EXCLUDED.description,
    code = EXCLUDED.code,
    param_schema = EXCLUDED.param_schema,
    tags = EXCLUDED.tags,
    icon = EXCLUDED.icon,
    accent = EXCLUDED.accent,
    sort_order = EXCLUDED.sort_order,
    is_active = TRUE,
    metadata = EXCLUDED.metadata,
    updated_at = NOW();
