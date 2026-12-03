"""CNStock/USStock visibility shared by watchlists, agents and market views."""

from __future__ import annotations

import os
from typing import Any, Iterable, List, Set

SUPPORTED_MARKETS = frozenset({"CNStock", "USStock"})
_RETIRED_MARKETS = frozenset({"Crypto", "HKStock", "Forex", "Futures", "MOEX"})


def _parse_csv(name: str) -> Set[str]:
    raw = (os.getenv(name) or "").strip()
    return {part.strip() for part in raw.split(",") if part.strip()} if raw else set()


def enabled_markets_whitelist() -> Set[str]:
    """Allow operators to narrow, but never expand beyond, supported equities."""
    configured = _parse_csv("ENABLED_MARKETS")
    return (configured or SUPPORTED_MARKETS) & SUPPORTED_MARKETS


def is_market_visible(market: str) -> bool:
    return str(market or "").strip() in enabled_markets_whitelist()


def filter_market_items(items: Iterable[Any], key: str = "value") -> List[Any]:
    out: List[Any] = []
    for item in items or []:
        if isinstance(item, dict):
            market = str(item.get(key) or "").strip()
        elif isinstance(item, str):
            market = item.strip()
        else:
            continue
        if is_market_visible(market):
            out.append(item)
    return out


def hidden_markets() -> Set[str]:
    return {market for market in SUPPORTED_MARKETS | _RETIRED_MARKETS if not is_market_visible(market)}
