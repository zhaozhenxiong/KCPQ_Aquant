"""Primary public announcement records, original documents, and share events.

CNINFO announcement IDs identify releases independently of provider-restated
financial tables. Issuer mirrors remain explicit and use observation-time
availability until their bytes can be verified against the original release.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import hashlib
import html
import json
import math
import re
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlencode, urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from app.services.cn_market import CN_TIMEZONE, canonical_cn_symbol

CNINFO_QUERY = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
CNINFO_STOCKS = "https://www.cninfo.com.cn/new/data/szse_stock.json"
CNINFO_SHARE_API = "https://webapi.cninfo.com.cn/api/stock/p_stock2215"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.cninfo.com.cn/"}
DOCUMENT_HOSTS = frozenset(
    {
        "static.cninfo.com.cn",
        "www.cninfo.com.cn",
        "www.sse.com.cn",
        "static.sse.com.cn",
        "disc.static.szse.cn",
        "reportdocs.static.szse.cn",
        "www.moutaichina.com",
    }
)
ISSUER_FINANCIAL_INDEX = {
    "600519.SH": "https://www.moutaichina.com/mtgf/tzzgx/cwbg/index.html"
}
REPORT_CATEGORIES = ";".join(
    (
        "category_ndbg_szsh",
        "category_bndbg_szsh",
        "category_yjdbg_szsh",
        "category_sjdbg_szsh",
        "category_bcgz_szsh",
    )
)


def _public_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _public_value(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_public_value(child) for child in value]
    return str(value)


def _date(value: Any) -> str | None:
    if value is None or str(value) in {"", "None", "NaT", "nan"}:
        return None
    return date.fromisoformat(str(value)[:10]).isoformat()


def _range(start_date=None, end_date=None):
    end = (
        date.fromisoformat(str(end_date))
        if end_date
        else datetime.now(ZoneInfo(CN_TIMEZONE)).date()
    )
    start = (
        date.fromisoformat(str(start_date)) if start_date else end - timedelta(days=730)
    )
    if start > end or (end - start).days > 36525:
        raise ValueError("Invalid public archive date interval")
    return start.isoformat(), end.isoformat()


_PUBLIC_CACHE_SECONDS = 300


@lru_cache(maxsize=2)
def _cached_organization_ids(time_bucket: int) -> dict[str, str]:
    response = requests.get(CNINFO_STOCKS, timeout=(5, 15), headers=HEADERS)
    response.raise_for_status()
    if len(response.content) > 5_000_000:
        raise ValueError("CNINFO security catalog exceeds the size limit")
    records = response.json().get("stockList", [])
    return {
        str(row["code"]): str(row["orgId"])
        for row in records
        if row.get("code") and row.get("orgId")
    }


def _organization_ids() -> dict[str, str]:
    return _cached_organization_ids(int(time.monotonic() // _PUBLIC_CACHE_SECONDS))


_organization_ids.cache_clear = _cached_organization_ids.cache_clear


def _report_type(title: str) -> str | None:
    if not any(label in title for label in ("年度报告", "季度报告")):
        return None
    if any(
        label in title for label in ("摘要", "英文", "审计报告", "环境", "社会责任")
    ):
        return None
    if any(label in title for label in ("更正", "修订", "补充", "更新")):
        return "correction"
    if "半年度" in title:
        return "semiannual"
    return "annual" if "年度报告" in title else "quarterly"


def normalize_public_filing(symbol: str, row: dict) -> dict[str, Any] | None:
    canonical = canonical_cn_symbol(symbol)
    code = canonical.split(".")[0]
    if str(row.get("secCode")) != code:
        return None
    title = re.sub(
        r"<[^>]+>", "", html.unescape(str(row.get("announcementTitle") or ""))
    ).strip()
    document_type = _report_type(title)
    if document_type is None:
        return None
    announcement_id = str(row.get("announcementId") or "")
    if not re.fullmatch(r"\d{1,40}", announcement_id):
        raise ValueError("Invalid CNINFO announcement ID")
    adjunct = str(row.get("adjunctUrl") or "")
    if not re.fullmatch(r"finalpage/\d{4}-\d{2}-\d{2}/\d+\.[Pp][Dd][Ff]", adjunct):
        raise ValueError("Announcement has no supported original PDF path")
    stamp = datetime.fromtimestamp(int(row["announcementTime"]) / 1000, timezone.utc)
    local = stamp.astimezone(ZoneInfo("Asia/Shanghai"))
    precise = any((local.hour, local.minute, local.second, local.microsecond))
    announced_date = local.date().isoformat()
    url = "https://www.cninfo.com.cn/new/disclosure/detail?" + urlencode(
        {
            "stockCode": code,
            "announcementId": announcement_id,
            "orgId": str(row.get("orgId") or ""),
            "announcementTime": announced_date,
        }
    )
    issuer = re.match(r"(.+?(?:股份有限公司|有限公司))", title)
    return {
        "announcement_id": announcement_id,
        "issuer_name": issuer.group(1) if issuer else None,
        "symbol": canonical,
        "title": title,
        "announced_at": stamp.isoformat() if precise else None,
        "announced_date": announced_date,
        "announcement_precision": "timestamp" if precise else "date",
        "source": "cninfo_original_filings",
        "url": url,
        "document_url": "https://static.cninfo.com.cn/" + adjunct,
        "document_type": document_type,
        "is_correction": document_type == "correction",
        "raw_metadata": _public_value(row),
    }


def fetch_public_filings(
    symbol: str, start_date=None, end_date=None, limit: int = 20
) -> list[dict[str, Any]]:
    """Read bounded issuer releases, preserving corrections as separate IDs."""
    canonical = canonical_cn_symbol(symbol)
    start, end = _range(start_date, end_date)
    if not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError("Public filing limit must be between 1 and 100")
    code, exchange = canonical.split(".")
    organization = _organization_ids().get(code)
    if not organization:
        raise ValueError("CNINFO organization ID is unavailable")
    records = {}
    for page in range(1, 6):
        payload = {
            "pageNum": page,
            "pageSize": 30,
            "column": "sse" if exchange == "SH" else "szse",
            "tabName": "fulltext",
            "plate": "",
            "stock": f"{code},{organization}",
            "searchkey": "",
            "secid": "",
            "category": REPORT_CATEGORIES,
            "trade": "",
            "seDate": f"{start}~{end}",
            "sortName": "time",
            "sortType": "desc",
            "isHLtitle": "true",
        }
        response = requests.post(
            CNINFO_QUERY, data=payload, timeout=(5, 15), headers=HEADERS
        )
        response.raise_for_status()
        data = response.json()
        for row in data.get("announcements") or []:
            filing = normalize_public_filing(canonical, row)
            if filing and start <= filing["announced_date"] <= end:
                records[filing["announcement_id"]] = filing
        if len(records) >= limit or not data.get("hasMore"):
            break
    else:
        raise ValueError(
            "CNINFO filing pagination limit reached before complete coverage"
        )
    return sorted(
        records.values(),
        key=lambda item: (item["announced_date"], int(item["announcement_id"])),
        reverse=True,
    )[:limit]


def _validate_document_url(url: str) -> str:
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in DOCUMENT_HOSTS
        or parsed.username
        or parsed.password
    ):
        raise ValueError("Unsupported public document URL")
    if parsed.port not in (None, 443):
        raise ValueError("Unsupported public document port")
    return url


def _download_pdf(url: str, timeout: int, max_bytes: int) -> tuple[bytes, str, str]:
    current = _validate_document_url(url)
    deadline = time.monotonic() + timeout
    for _ in range(3):
        if time.monotonic() >= deadline:
            raise requests.Timeout("Public PDF download exceeded the time limit")
        response = requests.get(
            current,
            timeout=(5, timeout),
            headers=HEADERS,
            stream=True,
            allow_redirects=False,
        )
        try:
            if response.status_code in {301, 302, 303, 307, 308}:
                current = _validate_document_url(
                    urljoin(current, response.headers.get("Location", ""))
                )
                continue
            response.raise_for_status()
            declared = int(response.headers.get("Content-Length", 0))
            if declared > max_bytes:
                raise ValueError("Public PDF exceeds the size limit")
            chunks = []
            length = 0
            for chunk in response.iter_content(chunk_size=65536):
                if time.monotonic() >= deadline:
                    raise requests.Timeout(
                        "Public PDF download exceeded the time limit"
                    )
                length += len(chunk)
                if length > max_bytes:
                    raise ValueError("Public PDF exceeds the size limit")
                chunks.append(chunk)
            content = b"".join(chunks)
            if not content.startswith(b"%PDF-"):
                raise ValueError("Public document response is not a PDF")
            return (
                content,
                current,
                response.headers.get("Content-Type", "application/pdf"),
            )
        finally:
            response.close()
    raise ValueError("Public document redirect limit exceeded")


@lru_cache(maxsize=16)
def _cached_issuer_documents(symbol: str, time_bucket: int) -> list[dict[str, str]]:
    index_url = ISSUER_FINANCIAL_INDEX.get(symbol)
    if not index_url:
        return []
    response = requests.get(index_url, timeout=(5, 15), headers=HEADERS)
    response.raise_for_status()
    if len(response.content) > 2_000_000:
        raise ValueError("Issuer financial index exceeds the size limit")
    soup = BeautifulSoup(response.content, "html.parser")
    documents = []
    for link in soup.find_all("a", href=True):
        title = link.get_text(" ", strip=True)
        if not _report_type(title) or not link["href"].lower().endswith(".pdf"):
            continue
        match = re.search(r"\d{4}-\d{2}-\d{2}", link.parent.get_text(" ", strip=True))
        if match:
            documents.append(
                {
                    "title": title,
                    "announced_date": match.group(),
                    "url": _validate_document_url(urljoin(index_url, link["href"])),
                    "index_url": index_url,
                }
            )
    return documents


def _issuer_documents(symbol: str) -> list[dict[str, str]]:
    return _cached_issuer_documents(
        symbol, int(time.monotonic() // _PUBLIC_CACHE_SECONDS)
    )


_issuer_documents.cache_clear = _cached_issuer_documents.cache_clear


def download_public_document(
    filing: dict, timeout: int = 20, max_bytes: int = 15_000_000
) -> dict[str, Any]:
    """Return original bytes and explicit provenance for permitted issuer mirrors."""
    if not 1 <= timeout <= 30 or not 1 <= max_bytes <= 30_000_000:
        raise ValueError("Invalid public document bounds")
    original = _validate_document_url(str(filing["document_url"]))
    try:
        content, actual, content_type = _download_pdf(original, timeout, max_bytes)
        verified = actual == original and urlparse(actual).hostname in {
            "static.cninfo.com.cn",
            "www.sse.com.cn",
            "static.sse.com.cn",
            "disc.static.szse.cn",
            "reportdocs.static.szse.cn",
        }
        mirror_metadata = {}
    except (requests.RequestException, ValueError):
        candidates = [
            item
            for item in _issuer_documents(filing["symbol"])
            if item["title"] == filing["title"]
            and item["announced_date"] == filing["announced_date"]
        ]
        if not candidates:
            raise ValueError(
                "Original filing document is unavailable and no verified issuer mirror is listed"
            ) from None
        content, actual, content_type = _download_pdf(
            candidates[0]["url"], timeout, max_bytes
        )
        verified = False
        upload_match = re.search(r"/articleFileDir/(\d{4})-(\d{2})/(\d{2})/", actual)
        uploaded_date = _date("-".join(upload_match.groups())) if upload_match else None
        mirror_metadata = {
            "issuer_index_url": candidates[0]["index_url"],
            "issuer_announced_date": candidates[0]["announced_date"],
            "issuer_uploaded_date": uploaded_date,
        }
    return {
        "content": content,
        "document_url": actual,
        "original_document_url": original,
        "sha256": hashlib.sha256(content).hexdigest(),
        "content_type": content_type,
        "historical_content_verified": verified,
        "collected_at": datetime.now(timezone.utc).isoformat(),
        **mirror_metadata,
    }


_SHARE_FETCH_SCRIPT = """
import contextlib,io,json,sys
import akshare as ak
try:
    with contextlib.redirect_stdout(io.StringIO()):
        frame=ak.stock_share_change_cninfo(symbol=sys.argv[1],start_date=sys.argv[2],end_date=sys.argv[3])
    print(json.dumps({'records':frame.to_dict('records'),'provider_version':str(ak.__version__)},default=str))
except Exception as exc:
    print(json.dumps({'error_type':type(exc).__name__[:80]}))
    raise SystemExit(2)
"""


def normalize_share_history(
    symbol: str, records: list[dict], *, share_unit: str | None = None
) -> list[dict[str, Any]]:
    """Preserve announcement/effective dates and require an explicit share unit."""
    canonical = canonical_cn_symbol(symbol)
    multipliers = {"share": Decimal(1), "ten_thousand_shares": Decimal(10000)}
    output = []
    for original in records:
        row = _public_value(original)
        announced = _date(row.get("公告日期", row.get("DECLAREDATE")))
        effective = _date(row.get("变动日期", row.get("VARYDATE")))
        raw = row.get("总股本", row.get("F003N"))
        unit = share_unit or row.get("share_unit")
        total_shares = None
        if unit in multipliers:
            try:
                value = Decimal(str(raw)) * multipliers[unit]
                if (
                    value.is_finite()
                    and value > 0
                    and value == value.to_integral_value()
                ):
                    total_shares = int(value)
            except (InvalidOperation, TypeError, ValueError):
                pass
        identity = json.dumps(
            {
                "symbol": canonical,
                "announced_date": announced,
                "effective_date": effective,
                "provider_record_id": row.get("ID", row.get("RECORDID")),
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        output.append(
            {
                "symbol": canonical,
                "announced_date": announced,
                "announced_at": None,
                "effective_date": effective,
                "total_shares": total_shares,
                "raw_total_shares": raw,
                "raw_unit": unit or "provider_unspecified",
                "unit_status": "verified" if total_shares is not None else "unknown",
                "source": "cninfo_share_change",
                "source_url": CNINFO_SHARE_API,
                "source_record_id": hashlib.sha256(identity.encode()).hexdigest(),
                "availability_status": "date" if announced else "unknown",
                "raw_metadata": row,
            }
        )
    return output


def fetch_share_history(
    symbol: str, start_date=None, end_date=None
) -> list[dict[str, Any]]:
    canonical = canonical_cn_symbol(symbol)
    start, end = _range(start_date, end_date)
    process = subprocess.run(
        [
            sys.executable,
            "-c",
            _SHARE_FETCH_SCRIPT,
            canonical[:6],
            start.replace("-", ""),
            end.replace("-", ""),
        ],
        timeout=30,
        capture_output=True,
        text=True,
        check=False,
    )
    payload = json.loads(process.stdout)
    if process.returncode:
        raise ValueError(
            f"CNINFO share history fetch failed ({str(payload.get('error_type', 'ProviderError'))[:80]})"
        )
    records = normalize_share_history(canonical, payload["records"])
    for record in records:
        record["provider_version"] = str(payload.get("provider_version", "unknown"))
    return records
