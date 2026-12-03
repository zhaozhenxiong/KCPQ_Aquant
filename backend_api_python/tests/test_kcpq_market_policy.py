"""KCPQ CNStock/USStock market policy tests."""

import pytest

from app.data_sources.errors import UnsupportedMarketError
from app.data_sources.factory import DataSourceFactory
from app.utils.market_visibility import is_market_visible


def test_default_visibility_supports_cn_and_us_equities(monkeypatch):
    monkeypatch.delenv("ENABLED_MARKETS", raising=False)
    assert is_market_visible("CNStock") is True
    assert is_market_visible("USStock") is True
    assert is_market_visible("Crypto") is False


def test_data_factory_supports_us_equities_and_rejects_retired_markets(monkeypatch):
    monkeypatch.setenv("KCPQ_A_SHARE_ONLY", "true")
    source = DataSourceFactory._create_source("USStock")
    assert type(source).__name__ == "USStockDataSource"
    with pytest.raises(UnsupportedMarketError):
        DataSourceFactory._create_source("Crypto")
