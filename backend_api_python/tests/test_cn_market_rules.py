"""Tests for shared China A-share market rules."""

from decimal import Decimal

import pytest

from app.services.cn_market import (
    calculate_cn_fees,
    canonical_cn_symbol,
    cn_board,
    daily_limit_rate,
    price_limit_values,
    round_cn_buy_quantity,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("CNStock:600519.SH", "600519.SH"),
        ("600519.XSHG", "600519.SH"),
        ("sh600519", "600519.SH"),
        ("000001", "000001.SZ"),
        ("830799.BJ", "830799.BJ"),
    ],
)
def test_canonical_cn_symbol(raw, expected):
    assert canonical_cn_symbol(raw) == expected


def test_invalid_exchange_is_rejected():
    with pytest.raises(ValueError):
        canonical_cn_symbol("600519.SZ")


def test_boards_and_price_limits():
    assert cn_board("688981.SH") == "STAR"
    assert cn_board("300750.SZ") == "ChiNext"
    assert cn_board("830799.BJ") == "BSE"
    assert daily_limit_rate("600519.SH", "2026-01-05") == Decimal("0.10")
    assert daily_limit_rate("600519.SH", "2026-01-05", is_st=True) == Decimal("0.05")
    assert daily_limit_rate("300750.SZ", "2026-01-05", is_st=True) == Decimal("0.20")
    assert daily_limit_rate("300750.SZ", "2020-08-21") == Decimal("0.10")
    assert daily_limit_rate("830799.BJ", "2026-01-05") == Decimal("0.30")


def test_no_limit_windows_and_price_rounding():
    assert daily_limit_rate("600519.SH", "2026-01-05", listing_day_index=4) is None
    assert daily_limit_rate("600519.SH", "2026-01-05", listing_day_index=5) == Decimal("0.10")
    assert daily_limit_rate("830799.BJ", "2026-01-05", listing_day_index=0) is None
    assert daily_limit_rate("830799.BJ", "2026-01-05", listing_day_index=1) == Decimal("0.30")
    assert price_limit_values("600519.SH", "2026-01-05", 10.05) == (11.06, 9.05)


def test_buy_lots_cover_star_and_main_boards():
    assert round_cn_buy_quantity("600519.SH", 299) == 200
    assert round_cn_buy_quantity("600519.SH", 99) == 0
    assert round_cn_buy_quantity("688981.SH", 199) == 0
    assert round_cn_buy_quantity("688981.SH", 201) == 201


def test_a_share_fee_breakdown_and_effective_dates():
    buy = calculate_cn_fees("600519.SH", "buy", 10_000, "2026-01-05")
    sell = calculate_cn_fees("600519.SH", "sell", 10_000, "2026-01-05")
    old_sell = calculate_cn_fees("600519.SH", "sell", 10_000, "2023-08-25")
    assert buy.commission == 5
    assert buy.stamp_duty == 0
    assert buy.transfer_fee == 0.1
    assert sell.stamp_duty == 5
    assert old_sell.stamp_duty == 10
    assert sell.total == 10.1
