"""Observed exchange listings, original roster bytes and lifecycle evidence."""

from datetime import datetime, timezone
import hashlib
import io
import json
import zipfile

import pandas as pd

from pathlib import Path

_SOURCE_CONFIG = json.loads((Path(__file__).resolve().parents[1] / "data/cn_exchange_sources.json").read_text())
SOURCES = _SOURCE_CONFIG["sources"]
MAX_SOURCE_BYTES = _SOURCE_CONFIG["max_source_bytes"]
_SCHEMA = """
CREATE TABLE IF NOT EXISTS cn_exchange_catalog_payloads (
    response_sha256 TEXT PRIMARY KEY, content BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS cn_exchange_catalog_captures (
    capture_id TEXT PRIMARY KEY, source_kind TEXT NOT NULL, source_url TEXT NOT NULL,
    response_sha256 TEXT NOT NULL REFERENCES cn_exchange_catalog_payloads(response_sha256),
    observed_at TEXT NOT NULL, records_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_exchange_catalog_capture_time
    ON cn_exchange_catalog_captures(source_kind,observed_at);
"""


def _date(value):
    if value is None or pd.isna(value) or str(value).strip() in {"", "-", "nan"}:
        return None
    raw = str(value).strip()
    stamp = datetime.strptime(raw, "%Y%m%d") if len(raw) == 8 and raw.isdigit() else datetime.fromisoformat(raw[:10])
    return stamp.date().isoformat()


def parse_catalog(kind, content):
    from app.services.cn_mainboard import mainboard_symbol

    if kind not in SOURCES or len(content) > MAX_SOURCE_BYTES:
        raise ValueError("Invalid exchange catalog source or size")
    if kind == "sse_mainboard":
        rows = json.loads(content).get("result", [])
        if not isinstance(rows, list):
            raise ValueError("Invalid SSE catalog schema")
    else:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as workbook:
                if sum(item.file_size for item in workbook.infolist()) > 40_000_000:
                    raise ValueError("Exchange workbook exceeds expanded size limit")
            frame = pd.read_excel(io.BytesIO(content), dtype=str)
        except zipfile.BadZipFile as exc:
            raise ValueError("Invalid exchange workbook") from exc
        required = (
            {"板块", "A股代码", "A股简称", "A股上市日期"}
            if kind == "szse_current"
            else {"证券代码", "证券简称", "上市日期", "终止上市日期"}
        )
        if not required.issubset(frame.columns):
            raise ValueError("Invalid SZSE catalog schema")
        rows = frame.to_dict("records")
    selected = {}
    for row in rows:
        if kind == "sse_mainboard":
            if row.get("STOCK_TYPE") != "1" or row.get("LIST_BOARD") != "1":
                continue
            code, name = row.get("A_STOCK_CODE"), row.get("COMPANY_ABBR")
            listed, delisted = _date(row.get("LIST_DATE")), _date(row.get("DELIST_DATE"))
        elif kind == "szse_current":
            if row.get("板块") != "主板":
                continue
            code, name = row.get("A股代码"), row.get("A股简称")
            listed, delisted = _date(row.get("A股上市日期")), None
        else:
            code, name = row.get("证券代码"), row.get("证券简称")
            listed, delisted = _date(row.get("上市日期")), _date(row.get("终止上市日期"))
        symbol = mainboard_symbol(str(code).split(".")[0].zfill(6))
        if not symbol:
            continue
        if (kind == "sse_mainboard") != symbol.endswith(".SH"):
            raise ValueError("Exchange and symbol disagree")
        if not listed or not name or pd.isna(name) or (delisted and delisted < listed):
            raise ValueError("Invalid exchange listing dates or identity")
        if kind == "szse_delisted" and not delisted:
            raise ValueError("Missing exchange delisting date")
        record = {
            "symbol": symbol,
            "name": str(name),
            "list_date": listed,
            "delist_date": delisted,
            "listing_status": "delisted" if delisted else "listed",
            "board": "MAIN",
            "security_type": "A",
            "board_basis": kind + "_official_catalog",
            "source_kind": kind,
        }
        if symbol in selected:
            raise ValueError("Duplicate exchange symbol")
        selected[symbol] = record
    return [selected[symbol] for symbol in sorted(selected)]


def record_capture(store, kind, content):
    records = parse_catalog(kind, content)
    minimum = 50 if kind == "szse_delisted" else 500
    if not minimum <= len(records) <= 5000:
        raise ValueError("Incomplete exchange main-board catalog")
    observed = datetime.now(timezone.utc).isoformat()
    digest = hashlib.sha256(content).hexdigest()
    capture_id = hashlib.sha256((kind + digest + observed).encode()).hexdigest()
    with store._connect() as connection:
        connection.executescript(_SCHEMA)
        connection.execute("INSERT OR IGNORE INTO cn_exchange_catalog_payloads VALUES (?,?)", (digest, content))
        connection.execute(
            "INSERT INTO cn_exchange_catalog_captures VALUES (?,?,?,?,?,?)",
            (capture_id, kind, SOURCES[kind], digest, observed, json.dumps(records, ensure_ascii=False)),
        )
    return {
        "capture_id": capture_id,
        "source_kind": kind,
        "source_url": SOURCES[kind],
        "response_sha256": digest,
        "observed_at": observed,
        "records": records,
        "record_count": len(records),
    }


def latest_captures(store):
    with store._connect() as connection:
        exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='cn_exchange_catalog_captures'").fetchone()
        if not exists:
            return []
        rows = connection.execute("""SELECT * FROM (SELECT *,ROW_NUMBER() OVER(
            PARTITION BY source_kind ORDER BY observed_at DESC,capture_id DESC) AS rank
            FROM cn_exchange_catalog_captures) WHERE rank=1 ORDER BY source_kind""").fetchall()
    return [{**dict(row), "records": json.loads(row["records_json"])} for row in rows]


def refresh_sources(store):
    from curl_cffi import requests

    results = []
    for kind, url in SOURCES.items():
        try:
            referer = (
                "https://www.sse.com.cn/"
                if kind == "sse_mainboard"
                else "https://www.szse.cn/market/product/stock/list/index.html"
            )
            response = requests.get(url, impersonate="chrome", timeout=10, headers={"Referer": referer})
            response.raise_for_status()
            capture = record_capture(store, kind, response.content)
            results.append({key: value for key, value in capture.items() if key != "records"})
        except Exception as exc:
            results.append({"source_kind": kind, "fetch_status": "unavailable", "error_type": type(exc).__name__})
    return results
