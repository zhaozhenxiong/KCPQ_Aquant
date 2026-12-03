"""CNStock offline data-source integration tests."""

from app.data_sources.cn_stock import CNStockDataSource
from app.data_sources.local_cn_stock import LocalCNStockStore


def test_cn_stock_source_never_calls_online_provider_in_local_mode(tmp_path, monkeypatch):
    db_path = tmp_path / "cn.db"
    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(db_path))
    monkeypatch.setenv("KCPQ_CN_DATA_MODE", "local")
    store = LocalCNStockStore(db_path)
    store.write_bars([{
        "day": "2026-01-05",
        "open": 10,
        "high": 11,
        "low": 9.9,
        "close": 10.5,
        "previous_close": 10,
        "volume": 1000,
        "amount": 10500,
    }], symbol="000001.SZ", source="test")
    monkeypatch.setattr(
        "app.data_sources.cn_stock.fetch_kline",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("online provider called")),
    )
    source = CNStockDataSource()
    rows = source.get_kline("000001.SZ", "1d", 10)
    assert rows[0]["close"] == 10.5
    assert rows[0]["adjust"] == ""
    assert source.get_ticker("000001.SZ")["last"] == 10.5


def test_local_mode_returns_empty_when_symbol_is_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(tmp_path / "empty.db"))
    monkeypatch.setenv("KCPQ_CN_DATA_MODE", "local")
    assert CNStockDataSource().get_kline("600519.SH", "1d", 10) == []
