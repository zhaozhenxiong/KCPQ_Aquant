"""Canonical registry for the supported China and US equity markets."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional

from dotenv import dotenv_values

from app.markets.models import DataRequirement, MarketModule
from app.services.broker_market_policy import list_supported_brokers_for_market

MARKET_ORDER = ["CNStock", "USStock"]
MARKET_MODULES: Dict[str, MarketModule] = {
    "CNStock": MarketModule(
        key="CNStock",
        label="China A-Shares",
        description="Mainland China A-share equities.",
        asset_class="equity",
        symbol_hint="600519",
        base_currency="CNY",
        features=["research", "backtest", "paper"],
        data_requirements=[
            DataRequirement(key="akshare", label="AkShare fallback", built_in=True, purpose="quotes and OHLCV"),
            DataRequirement(
                key="twelve_data", label="Twelve Data", setting_keys=["TWELVE_DATA_API_KEY"],
                purpose="optional K-line enrichment",
            ),
        ],
        supports={"spot": True, "swap": False, "short": False, "session": "exchange-hours"},
    ),
    "USStock": MarketModule(
        key="USStock",
        label="US Stocks",
        description="US equities, ETFs, and major indices.",
        asset_class="equity",
        symbol_hint="AAPL",
        base_currency="USD",
        features=["research", "backtest", "paper", "live"],
        data_requirements=[
            DataRequirement(key="yfinance", label="Yahoo Finance fallback", built_in=True, purpose="basic quotes and OHLCV"),
            DataRequirement(
                key="finnhub", label="Finnhub", setting_keys=["FINNHUB_API_KEY"], recommended=True,
                purpose="quotes, profiles, and news",
            ),
            DataRequirement(
                key="trading_economics", label="Trading Economics",
                setting_keys=["TRADING_ECONOMICS_CLIENT", "TRADING_ECONOMICS_KEY"], purpose="economic calendar",
            ),
        ],
        supports={"spot": True, "swap": False, "short": False, "session": "exchange-hours"},
    ),
}

_RUNTIME_ENV_CACHE: Dict[str, str] = {}
_RUNTIME_ENV_CACHE_UNTIL = 0.0
_RUNTIME_ENV_CACHE_TTL = 5.0


def _backend_env_path() -> Path:
    configured = os.environ.get("QUANTDINGER_ENV_FILE")
    if configured:
        return Path(configured)
    backend_dir = Path(__file__).resolve().parents[2]
    return backend_dir.parent / ".env" if backend_dir.name == "backend_api_python" else backend_dir / ".env"


def load_runtime_env() -> Dict[str, str]:
    """Return .env values overlaid with process env values."""
    global _RUNTIME_ENV_CACHE, _RUNTIME_ENV_CACHE_UNTIL
    now = time.monotonic()
    if _RUNTIME_ENV_CACHE and now < _RUNTIME_ENV_CACHE_UNTIL:
        return dict(_RUNTIME_ENV_CACHE)
    values: Dict[str, str] = {}
    path = _backend_env_path()
    if path.exists():
        values.update({k: str(v or "") for k, v in dotenv_values(path).items()})
    values.update({k: str(v) for k, v in os.environ.items()})
    _RUNTIME_ENV_CACHE = dict(values)
    _RUNTIME_ENV_CACHE_UNTIL = now + _RUNTIME_ENV_CACHE_TTL
    return values


def clear_runtime_env_cache() -> None:
    global _RUNTIME_ENV_CACHE, _RUNTIME_ENV_CACHE_UNTIL
    _RUNTIME_ENV_CACHE = {}
    _RUNTIME_ENV_CACHE_UNTIL = 0.0


def list_market_keys() -> List[str]:
    return list(MARKET_ORDER)


def market_options() -> List[Dict[str, str]]:
    return [{"value": key, "label": MARKET_MODULES[key].label} for key in MARKET_ORDER]


def _setting_configured(env: Mapping[str, str], key: str) -> bool:
    value = env.get(key) if env.get(key) is not None else os.getenv(key, "")
    return str(value or "").strip() != ""


def _enabled_from_env(env: Mapping[str, str], market: str) -> bool:
    raw = str(env.get("ENABLED_MARKETS", "") or "").strip()
    if not raw:
        return market in MARKET_MODULES
    return market in {part.strip() for part in raw.split(",") if part.strip()}


def _requirement_status(req: DataRequirement, env: Mapping[str, str]) -> Dict[str, object]:
    configured = bool(req.built_in) or any(_setting_configured(env, key) for key in req.setting_keys)
    return {
        "key": req.key, "label": req.label, "setting_keys": list(req.setting_keys),
        "required": req.required, "recommended": req.recommended, "purpose": req.purpose,
        "built_in": req.built_in, "configured": configured,
    }


def _status_for(enabled: bool, requirements: Iterable[Dict[str, object]], live_brokers: List[str]) -> str:
    if not enabled:
        return "disabled"
    reqs = list(requirements)
    if any(r.get("required") and not r.get("configured") for r in reqs):
        return "blocked"
    if any(r.get("recommended") and not r.get("configured") for r in reqs):
        return "partial"
    return "ready" if live_brokers or reqs else "partial"


def serialize_market_module(module: MarketModule, env: Optional[Mapping[str, str]] = None) -> Dict[str, object]:
    env_map = env or load_runtime_env()
    enabled = _enabled_from_env(env_map, module.key)
    data_sources = [_requirement_status(req, env_map) for req in module.data_requirements]
    live_brokers = sorted(list_supported_brokers_for_market(module.key))
    return {
        "key": module.key, "label": module.label, "description": module.description,
        "asset_class": module.asset_class, "symbol_hint": module.symbol_hint,
        "base_currency": module.base_currency, "enabled": enabled, "features": list(module.features),
        "data_sources": data_sources, "live_brokers": live_brokers, "supports": dict(module.supports),
        "status": _status_for(enabled, data_sources, live_brokers),
    }


def list_market_modules(env: Optional[Mapping[str, str]] = None) -> List[Dict[str, object]]:
    env_map = env or load_runtime_env()
    return [serialize_market_module(MARKET_MODULES[key], env_map) for key in MARKET_ORDER]
