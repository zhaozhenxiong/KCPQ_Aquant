"""Production routing, board selection and bounded canonical daily imports."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd
import pytest

from app.services.cn_data_profiles import data_profile, current_profile, profile_path
from app.services.cn_mainboard import mainboard_symbol
from app.services.cn_market_import import _normalize, validate_request, TENCENT_SOURCE
from app.services.cn_market_update_schedules import _next_time


@pytest.mark.parametrize("code", ["300750", "301001", "688001", "689009", "830799", "920001", "900001", "200001"])
def test_excluded_boards_and_security_types(code):
    assert mainboard_symbol(code) is None


@pytest.mark.parametrize("code", ["600000", "601001", "603001", "605001", "000001", "001001", "002001", "003001"])
def test_main_board_codes(code):
    assert mainboard_symbol(code).startswith(code)


def test_data_profiles_are_thread_local_and_restore(monkeypatch, tmp_path):
    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(tmp_path / "acceptance.db"))

    def resolve(profile):
        with data_profile(profile):
            return current_profile(), profile_path().name

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(resolve, ["production", "acceptance"])) == [
            ("production", "kcpq_cn_mainboard.db"),
            ("acceptance", "acceptance.db"),
        ]
    assert current_profile() == "legacy"
    with pytest.raises(ValueError):
        profile_path("../private")


def test_whole_scope_has_no_client_symbol_limit():
    result = validate_request(
        {"universe_scope": "cn_mainboard", "start_date": "2015-01-01", "end_date": "2026-11-13", "mode": "backfill"}
    )
    assert result["symbols"] == [] and result["data_profile"] == "production" and not result["incremental"]
    with pytest.raises(ValueError):
        validate_request({**result, "data_profile": "acceptance"})


def test_tencent_warmup_rows_and_volume_units():
    frame = pd.DataFrame(
        [
            {
                "日期": "2014-12-31",
                "开盘": 10,
                "最高": 11,
                "最低": 9,
                "收盘": 10,
                "成交量": 123,
                "成交额": 1230,
                "前收盘": float("nan"),
            },
            {
                "日期": "2015-01-05",
                "开盘": 10,
                "最高": 11,
                "最低": 9,
                "收盘": 10,
                "成交量": 45600,
                "成交额": 456000,
                "前收盘": 9.8,
            },
        ]
    )
    frame.attrs["source"] = TENCENT_SOURCE
    rows, rejected = _normalize(frame, "1d", "2015-01-01", "2015-01-10")
    assert rejected == [] and len(rows) == 1
    assert rows[0]["volume"] == 45600 and rows[0]["previous_close"] == 9.8


def test_update_clock_uses_shanghai_and_rolls_to_next_day():
    instant = datetime.fromisoformat("2026-11-15T10:00:00+00:00")
    assert _next_time("18:30", instant).isoformat() == "2026-11-16T18:30:00+08:00"
    assert _next_time("16:10", instant).isoformat() == "2026-11-16T16:10:00+08:00"


def test_cooperative_runtime_restores_profile_for_every_step(monkeypatch):
    from app.services.cn_data_profiles import _profiled_generator

    monkeypatch.setenv("KCPQ_CN_DATA_PROFILE", "production")
    observations = []

    def runtime():
        try:
            observations.append(current_profile())
            yield 1
            observations.append(current_profile())
            yield 2
        finally:
            observations.append(current_profile())

    iterator = _profiled_generator(runtime(), "acceptance")
    assert next(iterator) == 1 and current_profile() == "production"
    assert next(iterator) == 2 and current_profile() == "production"
    iterator.close()
    assert observations == ["acceptance", "acceptance", "acceptance"]
    assert current_profile() == "production"


def test_profiles_have_distinct_cache_identities(monkeypatch, tmp_path):
    from app.services.cn_data_profiles import warehouse_cache_identity

    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(tmp_path / "samples.db"))
    with data_profile("production"):
        production = warehouse_cache_identity()
    with data_profile("acceptance"):
        acceptance = warehouse_cache_identity()
    assert production != acceptance


def test_incremental_tail_and_explicit_gap_repair_are_distinct(tmp_path):
    from app.data_sources.local_cn_stock import LocalCNStockStore
    from app.services.cn_market_import import _incremental_start

    store = LocalCNStockStore(tmp_path / "test.db")
    store.write_bars(
        [
            {"day": day, "open": 10, "high": 10, "low": 10, "close": 10, "volume": 0, "previous_close": 10}
            for day in ["2026-11-09", "2026-11-13"]
        ],
        symbol="600000.SH",
        source="fixture",
    )
    args = (store, "600000.SH", "1d", "2026-11-09", "2026-11-13", 1)
    assert _incremental_start(*args, repair_gaps=False) == "2026-11-13"
    assert _incremental_start(*args, repair_gaps=True) == "2026-11-10"


def test_weekend_repair_clock_and_invalid_weekdays():
    from app.services.cn_market_update_schedules import save_schedule

    instant = datetime.fromisoformat("2026-11-15T10:00:00+00:00")
    assert _next_time("03:00", instant, [6]).isoformat() == "2026-11-22T03:00:00+08:00"
    for days in ([], [7], [True], "Monday"):
        with pytest.raises(ValueError, match="weekdays"):
            save_schedule(1, {"weekdays": days})


def test_production_scope_applies_to_search_import_read_and_private_pools(monkeypatch, tmp_path):
    from app.data_sources.local_cn_stock import LocalCNStockStore
    from app.services.market.symbol_search import search_market_symbols, find_market_symbol
    from app.services.universe import normalize_member, UniverseError

    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(tmp_path / "production.db"))
    store = LocalCNStockStore(profile_path("production"))
    with store._connect() as connection:
        connection.execute("CREATE TABLE cn_security_registry(symbol TEXT PRIMARY KEY,active INTEGER,metadata_json TEXT NOT NULL DEFAULT '{}')")
        connection.execute("INSERT INTO cn_security_registry(symbol,active) VALUES ('000001.SZ',1)")
        connection.execute(
            "INSERT INTO securities(symbol,name,board,source) VALUES ('000001.SZ','Bank','MAIN','cninfo')"
        )
    with data_profile("production"):
        assert search_market_symbols("CNStock", "000001")[0]["symbol"] == "000001.SZ"
        assert search_market_symbols("CNStock", "300750") == []
        assert find_market_symbol("CNStock", "000001")["symbol"] == "000001.SZ"
        with pytest.raises(ValueError, match="registry"):
            validate_request({"symbols": ["300750.SZ"], "start_date": "2026-11-09", "end_date": "2026-11-13"})
        with pytest.raises(ValueError, match="registry"):
            store.get_kline("688001.SH", timeframe="1m", adjust="")
        with pytest.raises(UniverseError, match="mainboard"):
            normalize_member({"market": "CNStock", "symbol": "830799.BJ"})
    with data_profile("acceptance"):
        assert normalize_member({"market": "CNStock", "symbol": "830799.BJ"})["symbol"] == "830799.BJ"
