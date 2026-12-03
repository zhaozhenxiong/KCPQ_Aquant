"""Snapshot a public issuer catalog into a real main-board warehouse."""

from datetime import datetime, timezone
import hashlib
import json
import re

import requests

from app.data_sources.local_cn_stock import LocalCNStockStore
from app.services.cn_data_profiles import profile_path

CATALOG_URL = "https://www.cninfo.com.cn/new/data/szse_stock.json"


def mainboard_symbol(code):
    code = str(code)
    if re.fullmatch(r"(600|601|603|605)\d{3}", code):
        return code + ".SH"
    if re.fullmatch(r"(000|001|002|003)\d{3}", code):
        return code + ".SZ"
    return None


def refresh_catalog():
    response = requests.get(CATALOG_URL, timeout=(5, 20))
    response.raise_for_status()
    payload = response.json()
    records = payload.get("stockList", [])
    if not 1000 <= len(records) <= 20000:
        raise ValueError("Unexpected issuer catalog size")
    selected = {}
    for row in records:
        symbol = mainboard_symbol(row.get("code"))
        if symbol and row.get("category") == "A股" and row.get("zwjc"):
            selected[symbol] = {
                "symbol": symbol,
                "name": row["zwjc"],
                "org_id": row.get("orgId"),
                "board": "MAIN",
                "security_type": "A",
                "source": "cninfo",
                "board_basis": "cninfo_category_and_mainboard_code_rule_v1",
            }
    if len(selected) < 1000:
        raise ValueError("Incomplete main-board catalog")
    store = LocalCNStockStore(profile_path("production"))
    from app.services.cn_exchange_catalog import refresh_sources

    source_states = refresh_sources(store)
    return {**_publish(store, selected), "source_states": source_states}


def _overlay_exchange_captures(selected, captures):
    for capture in captures:
        for row in capture["records"]:
            previous = selected.get(row["symbol"], {})
            selected[row["symbol"]] = {
                **previous,
                **row,
                "source": previous.get("source", "sse" if row["symbol"].endswith(".SH") else "szse"),
                "listing_status_source": capture["source_url"],
                "listing_status_observed_at": capture["observed_at"],
                "listing_capture_id": capture["capture_id"],
                "listing_payload_sha256": capture["response_sha256"],
                "historical_membership_vintage": "latest_provider_revision_only",
            }
            if row["symbol"].startswith("002") and row.get("list_date") and row["list_date"] < "2021-04-06":
                end = min(row.get("delist_date") or "2021-04-05", "2021-04-05")
                history = [{"board": "SME", "valid_from": row["list_date"], "valid_to": end}]
                if not row.get("delist_date") or row["delist_date"] >= "2021-04-06":
                    history.append({"board": "MAIN", "valid_from": "2021-04-06", "valid_to": row.get("delist_date")})
                selected[row["symbol"]].update(board_history=history,
                    board_history_basis="szse_20210406_merger_and_archived_listing_dates_v1",
                    board_history_source="https://www.szse.cn/disclosure/notice/general/t20210331_585343.html")
    return selected


def apply_exchange_captures(store):
    return _publish(store, {}, merge_existing=True)


def _publish(store, selected, *, merge_existing=False):
    from app.services.cn_exchange_catalog import latest_captures

    with store._connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("""CREATE TABLE IF NOT EXISTS cn_security_registry (
            symbol TEXT PRIMARY KEY, metadata_json TEXT NOT NULL, snapshot_id TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1, observed_at TEXT NOT NULL)""")
        connection.execute("""CREATE TABLE IF NOT EXISTS cn_universe_snapshots (
            snapshot_id TEXT PRIMARY KEY, source TEXT NOT NULL, observed_at TEXT NOT NULL, records_json TEXT NOT NULL)""")
        if merge_existing:
            existing = connection.execute("SELECT metadata_json FROM cn_security_registry WHERE active=1").fetchall()
            selected = {row["symbol"]: row for row in (json.loads(item["metadata_json"]) for item in existing)}
        selected = _overlay_exchange_captures(selected, latest_captures(store))
        raw = json.dumps([selected[symbol] for symbol in sorted(selected)], sort_keys=True, ensure_ascii=False)
        snapshot = hashlib.sha256(raw.encode()).hexdigest()
        observed = datetime.now(timezone.utc).isoformat()
        connection.execute(
            "INSERT OR IGNORE INTO cn_universe_snapshots VALUES (?,?,?,?)", (snapshot, CATALOG_URL, observed, raw)
        )
        connection.execute("UPDATE cn_security_registry SET active=0")
        for symbol, row in selected.items():
            connection.execute(
                """INSERT INTO cn_security_registry VALUES (?,?,?,1,?)
                ON CONFLICT(symbol) DO UPDATE SET metadata_json=excluded.metadata_json,
                snapshot_id=excluded.snapshot_id,active=1,observed_at=excluded.observed_at""",
                (symbol, json.dumps(row, ensure_ascii=False), snapshot, observed),
            )
            connection.execute(
                """INSERT INTO securities(symbol,name,board,source,list_date,delist_date) VALUES (?,?,'MAIN',?,?,?)
                ON CONFLICT(symbol) DO UPDATE SET name=excluded.name,board=excluded.board,
                list_date=COALESCE(excluded.list_date,securities.list_date),delist_date=excluded.delist_date""",
                (symbol, row["name"], row["source"], row.get("list_date"), row.get("delist_date")),
            )
    return {
        "snapshot_id": snapshot,
        "symbols": sorted(selected),
        "symbol_count": len(selected),
        "observed_at": observed,
        "source": CATALOG_URL,
        "listed_symbol_count": sum(row.get("listing_status") == "listed" for row in selected.values()),
        "delisted_symbol_count": sum(row.get("listing_status") == "delisted" for row in selected.values()),
        "unverified_symbol_count": sum(
            row.get("listing_status") not in {"listed", "delisted"} for row in selected.values()
        ),
        "update_symbols": sorted(symbol for symbol, row in selected.items() if row.get("listing_status") != "delisted"),
        "historical_membership_coverage": "latest_exchange_revision_only",
    }


def catalog():
    store = LocalCNStockStore(profile_path("production"))
    with store._connect() as connection:
        exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='cn_security_registry'").fetchone()
        if not exists:
            return {"symbols": [], "symbol_count": 0, "snapshot_id": None}
        rows = connection.execute(
            "SELECT symbol,snapshot_id,metadata_json FROM cn_security_registry WHERE active=1 ORDER BY symbol"
        ).fetchall()
    return {
        "symbols": [row["symbol"] for row in rows],
        "symbol_count": len(rows),
        "snapshot_id": rows[0]["snapshot_id"] if rows else None,
        "listed_symbol_count": sum(json.loads(row["metadata_json"]).get("listing_status") == "listed" for row in rows),
        "delisted_symbol_count": sum(
            json.loads(row["metadata_json"]).get("listing_status") == "delisted" for row in rows
        ),
        "unverified_symbol_count": sum(
            json.loads(row["metadata_json"]).get("listing_status") not in {"listed", "delisted"} for row in rows
        ),
    }


def search_catalog(keyword, limit=20):
    store = LocalCNStockStore(profile_path("production"))
    with store._connect() as connection:
        exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='cn_security_registry'").fetchone()
        if not exists:
            return []
        rows = connection.execute(
            """SELECT r.symbol,s.name,r.metadata_json FROM cn_security_registry r JOIN securities s ON s.symbol=r.symbol
            WHERE r.active=1 AND COALESCE(json_extract(r.metadata_json,'$.listing_status'),'unverified')<>'delisted' AND (INSTR(UPPER(r.symbol),?)>0 OR INSTR(UPPER(s.name),?)>0)
            ORDER BY CASE WHEN r.symbol=? THEN 0 ELSE 1 END,r.symbol LIMIT ?""",
            (keyword.upper(), keyword.upper(), keyword.upper(), min(100, max(1, int(limit)))),
        ).fetchall()
    return [
        {
            "market": "CNStock",
            "symbol": row["symbol"],
            "name": row["name"],
            "asset_class": "equity",
            "product_type": "stock",
            "market_type": "spot",
            "listing_status_coverage": json.loads(row["metadata_json"]).get("listing_status", "unverified"),
        }
        for row in rows
    ]


def current_members():
    store = LocalCNStockStore(profile_path("production"))
    with store._connect() as connection:
        exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='cn_security_registry'").fetchone()
        if not exists:
            return []
        rows = connection.execute("""SELECT symbol,metadata_json,snapshot_id,observed_at FROM cn_security_registry
            WHERE active=1 AND json_extract(metadata_json,'$.listing_status')='listed' ORDER BY symbol""").fetchall()
    return [
        {
            "market": "CNStock",
            "symbol": row["symbol"],
            "name": json.loads(row["metadata_json"])["name"],
            "exchange_id": "",
            "market_type": "spot",
            "instrument_id": "",
            "settle_currency": "CNY",
            "weight": None,
            "rank": None,
            "source_version": row["snapshot_id"],
            "metadata": {
                "scope": "cn_mainboard",
                "observed_at": row["observed_at"],
                "historical_membership_vintage": "latest_exchange_revision_only",
            },
        }
        for row in rows
    ]


def filter_members(members):
    from app.services.cn_data_profiles import current_profile
    from app.services.cn_market import canonical_cn_symbol

    if current_profile() != "production":
        return members
    registered = set(catalog()["symbols"])
    output = []
    for member in members:
        if member.get("market") != "CNStock":
            output.append(member)
            continue
        try:
            canonical = canonical_cn_symbol(member.get("symbol"))
        except ValueError:
            continue
        if canonical in registered:
            output.append(member)
    return output
