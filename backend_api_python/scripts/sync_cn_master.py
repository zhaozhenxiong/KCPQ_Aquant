#!/usr/bin/env python3
"""Collect original exchange rosters on the host and archive through the admin API."""

import argparse
import json
from pathlib import Path

import requests

_SOURCE_CONFIG = json.loads((Path(__file__).resolve().parents[1] / "app/data/cn_exchange_sources.json").read_text())
SOURCES = _SOURCE_CONFIG["sources"]
MAX_SOURCE_BYTES = _SOURCE_CONFIG["max_source_bytes"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:18888")
    parser.add_argument("--source", choices=list(SOURCES), action="append")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    session = requests.Session()

    def login():
        response = session.post(base + "/api/auth/local-auto-login", json={"client_type": "mobile"}, timeout=20)
        response.raise_for_status()
        authenticated = response.json()
        if authenticated.get("code") != 1:
            raise RuntimeError("Local administrator login failed")
        session.headers["Authorization"] = "Bearer " + authenticated["data"]["token"]

    login()
    for kind in args.source or SOURCES:
        referer = (
            "https://www.sse.com.cn/"
            if kind == "sse_mainboard"
            else "https://www.szse.cn/market/product/stock/list/index.html"
        )
        original = requests.get(
            SOURCES[kind], timeout=(5, 30), headers={"Referer": referer, "User-Agent": "Mozilla/5.0"}
        )
        original.raise_for_status()
        if len(original.content) > MAX_SOURCE_BYTES:
            raise ValueError("Exchange catalog exceeds size limit")
        imported = session.post(
            base + "/api/kcpq/data/mainboard-catalog/import",
            data={"source_kind": kind, "data_profile": "production"},
            files={"file": ("exchange-roster", original.content, "application/octet-stream")},
            timeout=45,
        )
        if imported.status_code == 401:
            login()
            imported = session.post(
                base + "/api/kcpq/data/mainboard-catalog/import",
                data={"source_kind": kind, "data_profile": "production"},
                files={"file": ("exchange-roster", original.content, "application/octet-stream")},
                timeout=45,
            )
        imported.raise_for_status()
        receipt = imported.json()
        if receipt.get("code") != 1:
            raise RuntimeError(receipt.get("msg", "Exchange catalog import failed"))
        print(json.dumps(receipt["data"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
