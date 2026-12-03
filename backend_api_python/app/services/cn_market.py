"""Shared China A-share instrument and execution rules."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import re
from typing import Optional

CN_STOCK_PREFIX = "CNStock:"
CN_TIMEZONE = "Asia/Shanghai"
CN_CURRENCY = "CNY"
CN_RULESET_VERSION = "cn-a-share-v1"
PRICE_TICK = Decimal("0.01")


def canonical_cn_symbol(value: str) -> str:
    """Return SYMBOL.EXCHANGE without the strategy-market prefix."""
    raw = str(value or "").strip().upper()
    if raw.startswith(CN_STOCK_PREFIX.upper()):
        raw = raw.split(":", 1)[1]
    raw = raw.replace("XSHG", "SH").replace("XSHE", "SZ")
    match = re.fullmatch(r"(SH|SZ|BJ)?(\d{6})(?:\.(SH|SZ|BJ))?", raw)
    if not match:
        raise ValueError(f"Invalid China A-share symbol: {value!r}")
    prefix, code, suffix = match.groups()
    exchange = suffix or prefix
    if exchange is None:
        if code.startswith("6"):
            exchange = "SH"
        elif code.startswith(("0", "3")):
            exchange = "SZ"
        elif code.startswith(("4", "8", "9")):
            exchange = "BJ"
        else:
            raise ValueError(f"Cannot infer exchange for {value!r}")
    expected = "SH" if code.startswith("6") else "SZ" if code.startswith(("0", "3")) else "BJ"
    if exchange != expected:
        raise ValueError(f"Exchange does not match symbol: {value!r}")
    return f"{code}.{exchange}"


def strategy_cn_symbol(value: str) -> str:
    return f"{CN_STOCK_PREFIX}{canonical_cn_symbol(value)}"


def is_cn_stock_symbol(value: str) -> bool:
    try:
        canonical_cn_symbol(value)
        return True
    except ValueError:
        return False


def cn_board(value: str) -> str:
    code, exchange = canonical_cn_symbol(value).split(".")
    if exchange == "BJ":
        return "BSE"
    if exchange == "SH" and code.startswith(("688", "689")):
        return "STAR"
    if exchange == "SZ" and code.startswith(("300", "301", "302")):
        return "ChiNext"
    return "MAIN"


def _as_date(value: str | date) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def daily_limit_rate(
    value: str,
    trade_date: str | date,
    *,
    is_st: bool = False,
    listing_day_index: Optional[int] = None,
) -> Optional[Decimal]:
    """Return the effective daily limit rate, or None during a no-limit window."""
    board = cn_board(value)
    if listing_day_index is not None:
        no_limit_days = 1 if board == "BSE" else 5
        if 0 <= listing_day_index < no_limit_days:
            return None
    day = _as_date(trade_date)
    if board in {"STAR", "ChiNext"}:
        if board == "ChiNext" and day < date(2020, 8, 24):
            return Decimal("0.05" if is_st else "0.10")
        return Decimal("0.20")
    if board == "BSE":
        return Decimal("0.30")
    return Decimal("0.05" if is_st else "0.10")


def price_limit_values(
    value: str,
    trade_date: str | date,
    previous_close: float,
    *,
    is_st: bool = False,
    listing_day_index: Optional[int] = None,
) -> tuple[Optional[float], Optional[float]]:
    rate = daily_limit_rate(
        value,
        trade_date,
        is_st=is_st,
        listing_day_index=listing_day_index,
    )
    if rate is None or previous_close <= 0:
        return None, None
    close = Decimal(str(previous_close))
    upper = (close * (Decimal("1") + rate)).quantize(PRICE_TICK, rounding=ROUND_HALF_UP)
    lower = (close * (Decimal("1") - rate)).quantize(PRICE_TICK, rounding=ROUND_HALF_UP)
    return float(upper), float(lower)


def minimum_buy_quantity(value: str) -> int:
    return 200 if cn_board(value) == "STAR" else 100


def round_cn_buy_quantity(value: str, quantity: float) -> int:
    """Round a buy down to an admissible order quantity."""
    minimum = minimum_buy_quantity(value)
    if quantity < minimum:
        return 0
    if cn_board(value) == "STAR":
        return int(quantity)
    return int(quantity // 100) * 100


@dataclass(frozen=True)
class CNFeeBreakdown:
    commission: float
    stamp_duty: float
    transfer_fee: float

    @property
    def total(self) -> float:
        return self.commission + self.stamp_duty + self.transfer_fee


def calculate_cn_fees(
    value: str,
    side: str,
    notional: float,
    trade_date: str | date,
    *,
    commission_rate: float = 0.00025,
    minimum_commission: float = 5.0,
    stamp_duty_rate: Optional[float] = None,
    transfer_fee_rate: Optional[float] = None,
) -> CNFeeBreakdown:
    """Calculate configurable long-only A-share cash-market fees."""
    canonical_cn_symbol(value)
    amount = max(0.0, float(notional))
    day = _as_date(trade_date)
    normalized_side = str(side).lower()
    if normalized_side not in {"buy", "sell"}:
        raise ValueError("side must be buy or sell")
    if stamp_duty_rate is None:
        stamp_duty_rate = 0.001 if day < date(2023, 8, 28) else 0.0005
    if transfer_fee_rate is None:
        transfer_fee_rate = 0.00002 if day < date(2022, 4, 29) else 0.00001
    commission = max(float(minimum_commission), amount * max(0.0, commission_rate)) if amount else 0.0
    stamp = amount * max(0.0, stamp_duty_rate) if normalized_side == "sell" else 0.0
    transfer = amount * max(0.0, transfer_fee_rate)
    return CNFeeBreakdown(
        commission=round(commission, 6),
        stamp_duty=round(stamp, 6),
        transfer_fee=round(transfer, 6),
    )
