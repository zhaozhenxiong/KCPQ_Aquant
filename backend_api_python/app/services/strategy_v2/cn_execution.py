"""China A-share execution policy for the Strategy V2 simulation broker."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from app.services.cn_market import (
    CN_TIMEZONE,
    calculate_cn_fees,
    cn_board,
    minimum_buy_quantity,
    round_cn_buy_quantity,
)


class CNExecutionPolicy:
    @staticmethod
    def matches(symbol: str) -> bool:
        return str(symbol or "").strip().lower().startswith("cnstock:")

    @staticmethod
    def session_day(timestamp: Any) -> str:
        value = pd.Timestamp(timestamp)
        if value.tzinfo is None:
            value = value.tz_localize("UTC")
        return value.tz_convert(CN_TIMEZONE).date().isoformat()

    @staticmethod
    def lot_size(symbol: str) -> float:
        return 1.0 if cn_board(symbol) == "STAR" else 100.0

    @classmethod
    def refresh_sellable(cls, position: Any, timestamp: Any) -> float:
        if not cls.matches(position.symbol) or position.amount <= 0:
            return 0.0
        day = cls.session_day(timestamp)
        last_buy_day = str(getattr(position, "last_buy_date", "") or "")
        if not last_buy_day or last_buy_day < day:
            position.sellable_amount = float(position.amount)
        return max(0.0, min(float(position.amount), float(getattr(position, "sellable_amount", 0.0))))

    @classmethod
    def round_delta(cls, symbol: str, delta: float, current_amount: float, sellable_amount: float) -> tuple[float, bool]:
        """Return an admissible delta and whether it is an odd-lot full sale."""
        if delta > 0:
            return float(round_cn_buy_quantity(symbol, delta)), False
        if delta < 0:
            requested = min(-delta, max(0.0, sellable_amount), max(0.0, current_amount))
            if requested <= 0:
                return 0.0, False
            board = cn_board(symbol)
            step = 1 if board == "STAR" else 100
            minimum = 200 if board == "STAR" else 100
            full_position_sale = requested >= current_amount - 1e-9
            settled_odd_lot_sale = requested >= sellable_amount - 1e-9 and sellable_amount < minimum
            if full_position_sale or settled_odd_lot_sale:
                quantity = requested
            elif board == "STAR":
                quantity = float(int(requested)) if requested >= 200 else 0.0
            else:
                quantity = float(int(requested // 100) * 100)
            odd_lot = quantity > 0 and abs(quantity / step - round(quantity / step)) > 1e-9
            return -quantity, odd_lot
        return 0.0, False

    @classmethod
    def cap_buy(
        cls,
        symbol: str,
        delta: float,
        *,
        current_amount: float,
        fill_price: float,
        available_cash: float,
        equity: float,
        other_gross_value: float,
        timestamp: Any,
    ) -> tuple[float, str]:
        quantity = round_cn_buy_quantity(symbol, delta)
        reason = ""
        gross_capacity = max(0.0, equity - other_gross_value)
        target_capacity = gross_capacity / max(fill_price, 1e-12) - current_amount
        if quantity > target_capacity:
            quantity = round_cn_buy_quantity(symbol, max(0.0, target_capacity))
            reason = "position_limit"
        step = 1 if cn_board(symbol) == "STAR" else 100
        while quantity > 0:
            notional = quantity * fill_price
            fee = calculate_cn_fees(symbol, "buy", notional, cls.session_day(timestamp)).total
            if notional + fee <= available_cash + 1e-9:
                break
            quantity = round_cn_buy_quantity(symbol, quantity - step)
            reason = "insufficient_cash"
        if quantity <= 0:
            minimum = minimum_buy_quantity(symbol)
            minimum_notional = minimum * fill_price
            minimum_fee = calculate_cn_fees(
                symbol,
                "buy",
                minimum_notional,
                cls.session_day(timestamp),
            ).total
            if minimum_notional + minimum_fee > available_cash + 1e-9:
                reason = "insufficient_cash"
        return float(quantity), reason

    @classmethod
    def fees(cls, symbol: str, side: str, notional: float, timestamp: Any):
        return calculate_cn_fees(symbol, side, notional, cls.session_day(timestamp))

    @staticmethod
    def mark_fill(position: Any, delta: float, previous_sellable: float, timestamp: Any) -> None:
        if delta > 0:
            position.last_buy_date = CNExecutionPolicy.session_day(timestamp)
            position.sellable_amount = max(0.0, previous_sellable)
        elif delta < 0:
            position.sellable_amount = max(0.0, previous_sellable + delta)
        if math.isclose(position.amount, 0.0, abs_tol=1e-12):
            position.sellable_amount = 0.0
            position.last_buy_date = ""
