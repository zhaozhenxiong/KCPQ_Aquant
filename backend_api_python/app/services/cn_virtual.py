"""Deterministic long-only A-share transitions for signal virtual accounts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.services.cn_market import (
    calculate_cn_fees,
    canonical_cn_symbol,
    minimum_buy_quantity,
    round_cn_buy_quantity,
)


@dataclass(frozen=True)
class CNVirtualFill:
    status: str
    reason: str
    fill_quantity: float
    next_size: float
    next_entry_price: float
    next_sellable_size: float
    next_cash_balance: float
    gross_realized_pnl: float
    commission: float
    stamp_duty: float
    transfer_fee: float

    @property
    def total_fees(self) -> float:
        return self.commission + self.stamp_duty + self.transfer_fee


def calculate_cn_virtual_fill(
    *,
    action: str,
    symbol: str,
    requested_quantity: float,
    fill_price: float,
    trade_date: str | date,
    available_cash: float,
    current_size: float = 0.0,
    current_entry_price: float = 0.0,
    sellable_size: float = 0.0,
    commission_rate: float = 0.00025,
    minimum_commission: float = 5.0,
    block_reason: str = "",
) -> CNVirtualFill:
    """Apply A-share order, T+1 and cash accounting without external state."""
    canonical_cn_symbol(symbol)
    normalized = str(action or "").strip().lower()
    price = max(0.0, float(fill_price or 0.0))
    requested = max(0.0, float(requested_quantity or 0.0))
    size = max(0.0, float(current_size or 0.0))
    entry = max(0.0, float(current_entry_price or 0.0))
    cash = max(0.0, float(available_cash or 0.0))
    sellable = min(size, max(0.0, float(sellable_size or 0.0)))
    is_buy = normalized in {"open_long", "add_long"}
    is_sell = normalized in {"reduce_long", "close_long"}

    def rejected(reason: str) -> CNVirtualFill:
        return CNVirtualFill(
            "rejected", reason, 0.0, size, entry, sellable, cash,
            0.0, 0.0, 0.0, 0.0,
        )

    if block_reason:
        return rejected(block_reason)
    if normalized.endswith("_short"):
        return rejected("short_selling_forbidden")
    if not is_buy and not is_sell:
        return rejected("unsupported_action")
    if price <= 0:
        return rejected("invalid_price")

    if is_buy:
        quantity = round_cn_buy_quantity(symbol, requested)
        if quantity <= 0:
            return rejected("below_minimum_buy_quantity")
        while quantity > 0:
            notional = quantity * price
            fees = calculate_cn_fees(
                symbol, "buy", notional, trade_date,
                commission_rate=commission_rate,
                minimum_commission=minimum_commission,
            )
            if notional + fees.total <= cash + 1e-9:
                next_size = size + quantity
                next_entry = (size * entry + notional) / next_size
                return CNVirtualFill(
                    "filled", "", float(quantity), next_size, next_entry,
                    sellable, cash - notional - fees.total, 0.0,
                    fees.commission, fees.stamp_duty, fees.transfer_fee,
                )
            quantity = round_cn_buy_quantity(symbol, quantity - (1 if minimum_buy_quantity(symbol) == 200 else 100))
        return rejected("insufficient_cash")

    if size <= 0:
        return rejected("no_position")
    quantity = sellable if requested <= 0 else min(requested, sellable)
    if quantity <= 0:
        return rejected("t_plus_one_sellable_unavailable")
    minimum = minimum_buy_quantity(symbol)
    if quantity < size - 1e-9 and quantity < minimum:
        return rejected("below_minimum_sell_quantity")
    if quantity < size - 1e-9 and minimum == 100:
        quantity = float(int(quantity // 100) * 100)
    elif quantity < size - 1e-9:
        quantity = float(int(quantity))
    if quantity <= 0:
        return rejected("below_minimum_sell_quantity")
    notional = quantity * price
    fees = calculate_cn_fees(
        symbol, "sell", notional, trade_date,
        commission_rate=commission_rate,
        minimum_commission=minimum_commission,
    )
    return CNVirtualFill(
        "filled", "", float(quantity), max(0.0, size - quantity), entry,
        max(0.0, sellable - quantity), cash + notional - fees.total,
        (price - entry) * quantity,
        fees.commission, fees.stamp_duty, fees.transfer_fee,
    )


__all__ = ["CNVirtualFill", "calculate_cn_virtual_fill"]
