"""Official board/type filters, lifecycle dates and immutable roster evidence."""

import io
import json

import pandas as pd
import pytest

from app.data_sources.local_cn_stock import LocalCNStockStore
from app.services import cn_exchange_catalog as exchange
from app.services.cn_mainboard import apply_exchange_captures, catalog
from app.services.cn_market_import import import_symbol


def sse_row(code, **overrides):
    return {
        "A_STOCK_CODE": code,
        "COMPANY_ABBR": "Example",
        "STOCK_TYPE": "1",
        "LIST_BOARD": "1",
        "LIST_DATE": "19980122",
        "DELIST_DATE": "20091229",
        **overrides,
    }


def test_exchange_filters_and_dates():
    content = json.dumps(
        {"result": [sse_row("600001"), sse_row("688001", LIST_BOARD="8"), sse_row("900001", STOCK_TYPE="2")]}
    ).encode()
    assert exchange.parse_catalog("sse_mainboard", content) == [
        {
            "symbol": "600001.SH",
            "name": "Example",
            "list_date": "1998-01-22",
            "delist_date": "2009-12-29",
            "listing_status": "delisted",
            "board": "MAIN",
            "security_type": "A",
            "board_basis": "sse_mainboard_official_catalog",
            "source_kind": "sse_mainboard",
        }
    ]
    buffer = io.BytesIO()
    pd.DataFrame(
        [
            {"板块": "主板", "A股代码": "002001", "A股简称": "Example", "A股上市日期": "2004-06-25"},
            {"板块": "创业板", "A股代码": "300001", "A股简称": "Excluded", "A股上市日期": "2009-10-30"},
        ]
    ).to_excel(buffer, index=False)
    records = exchange.parse_catalog("szse_current", buffer.getvalue())
    assert len(records) == 1 and records[0]["symbol"] == "002001.SZ" and records[0]["listing_status"] == "listed"
    with pytest.raises(ValueError, match="workbook"):
        exchange.parse_catalog("szse_current", b"invalid")


def test_capture_publish_outside_interval_and_preserved_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setenv("KCPQ_CN_PRODUCTION_DB", str(tmp_path / "production.db"))
    store = LocalCNStockStore(tmp_path / "production.db")
    content = json.dumps({"result": [sse_row(f"{600000 + i:06d}") for i in range(500)]}).encode()
    capture = exchange.record_capture(store, "sse_mainboard", content)
    first = apply_exchange_captures(store)
    assert first["delisted_symbol_count"] == 500 and first["listed_symbol_count"] == 0
    assert first["update_symbols"] == []
    assert catalog()["snapshot_id"] == first["snapshot_id"]
    assert apply_exchange_captures(store)["snapshot_id"] == first["snapshot_id"]
    with store._connect() as connection:
        row = connection.execute(
            "SELECT content FROM cn_exchange_catalog_payloads WHERE response_sha256=?", (capture["response_sha256"],)
        ).fetchone()
    assert bytes(row["content"]) == content
    result = import_symbol(
        store,
        symbol="600001.SH",
        timeframe="1d",
        start_date="2015-01-01",
        end_date="2026-11-13",
        batch_key="outside",
        fetcher=lambda *args: pytest.fail("Outside listing interval fetched"),
    )
    assert result["status"] == "complete" and result["availability_state"] == "outside_exchange_listing_interval"
    assert result["listing_capture_id"] == capture["capture_id"]
    store.write_bars(
        [{"day": "2008-11-03", "open": 10, "high": 10, "low": 10, "close": 10, "volume": 0, "previous_close": 10}],
        symbol="600001.SH",
        source="akshare-tencent",
    )
    with store._connect() as connection:
        row = connection.execute("SELECT delist_date FROM securities WHERE symbol='600001.SH'").fetchone()
    assert row["delist_date"] == "2009-12-29"


def test_former_sme_board_history_respects_listing_lifecycle():
    from app.services.cn_mainboard import _overlay_exchange_captures
    capture={'source_url':'https://www.szse.cn','observed_at':'2026-11-15T07:05:00+00:00','capture_id':'capture','response_sha256':'hash',
             'records':[{'symbol':'002001.SZ','name':'Example','list_date':'2004-06-25','delist_date':None}]}
    row=_overlay_exchange_captures({},[capture])['002001.SZ']
    assert row['board_history']==[
        {'board':'SME','valid_from':'2004-06-25','valid_to':'2021-04-05'},
        {'board':'MAIN','valid_from':'2021-04-06','valid_to':None}]
    capture['records'][0]['delist_date']='2019-01-01'
    assert len(_overlay_exchange_captures({},[capture])['002001.SZ']['board_history'])==1
