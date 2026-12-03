"""Resumable original-disclosure and historical-share archives.

Source documents and extracted revisions are append-only. Mutable announcement
status tracks finite-job progress without changing the captured source record.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import uuid
from typing import Any
from zoneinfo import ZoneInfo

from app.services.cn_market import canonical_cn_symbol
from app.services.fundamental_data import (
    FUNDAMENTAL_FIELDS, FundamentalDataService, _datetime_value, _finite_or_none, _json_safe,
)
from app.services.fundamental_sync import query
from app.utils.db import get_db_connection

SOURCE = "cninfo_original_filings"


def archive_options(raw=None):
    payload = {} if raw is None else raw
    if not isinstance(payload, dict):
        raise ValueError("fundamentalSync.invalidArchiveOptions")
    start = date.fromisoformat(str(payload.get("start_date") or os.getenv("KCPQ_CN_ARCHIVE_START_DATE", "2025-01-01")))
    end = date.fromisoformat(str(payload.get("end_date") or datetime.now(ZoneInfo("Asia/Shanghai")).date()))
    maximum = payload.get("document_limit", 3)
    retry = payload.get("retry_failed", False)
    if start > end or end > datetime.now(ZoneInfo("Asia/Shanghai")).date():
        raise ValueError("fundamentalSync.invalidArchiveOptions")
    if not isinstance(maximum, int) or isinstance(maximum, bool) or not 1 <= maximum <= 3 or not isinstance(retry, bool):
        raise ValueError("fundamentalSync.invalidArchiveOptions")
    return {"start_date": start.isoformat(), "end_date": end.isoformat(), "document_limit": maximum,
            "retry_failed": retry, "listing_limit": 100}


def _digest(value):
    return hashlib.sha256(json.dumps(_json_safe(value), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _publication_time(announced_at, announced_date, collected=None):
    precise = _datetime_value(announced_at)
    if precise is not None:
        return precise, "original_publication_timestamp"
    if announced_date:
        from app.data_sources.cn_fundamental_history import _history_calendar
        day = date.fromisoformat(str(announced_date)[:10])
        calendar = _history_calendar()
        session = calendar.date_to_session(day + timedelta(days=1), direction="next")
        return calendar.session_open(session).to_pydatetime(), "publication_next_session"
    return collected or datetime.now(timezone.utc), "observed_at_sync"


class CNFundamentalArchive:
    def __init__(self, root=None):
        self.root = Path(root or os.getenv("KCPQ_FILING_ARCHIVE_DIR") or Path(__file__).resolve().parents[2] / "data" / "fundamental_filings")

    def record_announcement(self, filing):
        symbol = canonical_cn_symbol(filing["symbol"])
        available, basis = _publication_time(filing.get("announced_at"), filing["announced_date"])
        query("""INSERT INTO qd_cn_filing_announcements
            (source,announcement_id,symbol,title,announced_at,announced_date,available_time,
             original_url,document_url,document_type,metadata_json)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
            ON CONFLICT(source,announcement_id) DO NOTHING""",
            (filing.get("source") or SOURCE, str(filing["announcement_id"]), symbol, filing["title"],
             _datetime_value(filing.get("announced_at")), filing["announced_date"], available,
             filing["url"], filing["document_url"], filing.get("document_type") or "unknown",
             json.dumps(_json_safe({**filing, "availability_basis": basis}), ensure_ascii=False)))
        return query("SELECT * FROM qd_cn_filing_announcements WHERE source=%s AND announcement_id=%s",
                     (filing.get("source") or SOURCE, str(filing["announcement_id"])))

    def _write_object(self, content):
        if not isinstance(content, bytes) or not content.startswith(b"%PDF") or len(content) > 15 * 1024 * 1024:
            raise ValueError("fundamentalSync.invalidOriginalDocument")
        checksum = hashlib.sha256(content).hexdigest()
        key = f"{checksum[:2]}/{checksum}.pdf"
        target = self.root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() == checksum:
                return checksum, key
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return checksum, key

    def record_document(self, announcement, download):
        checksum, key = self._write_object(download["content"])
        if download.get("sha256") and download["sha256"] != checksum:
            raise ValueError("fundamentalSync.archiveHashMismatch")
        collected = _datetime_value(download.get("collected_at")) or datetime.now(timezone.utc)
        verified = download.get("historical_content_verified") is True
        with get_db_connection() as db:
            cur = db.cursor()
            try:
                cur.execute("SELECT id FROM qd_cn_filing_announcements WHERE id=%s FOR UPDATE", (announcement["id"],))
                cur.fetchone()
                cur.execute("SELECT * FROM qd_cn_filing_documents WHERE announcement_id=%s ORDER BY id", (announcement["id"],))
                previous = cur.fetchall()
                replay = next((row for row in previous if row["content_hash"] == checksum), None)
                if replay:
                    db.commit()
                    return replay
                if previous:
                    available, basis = max(collected, announcement["available_time"]), "observed_correction"
                elif verified:
                    available, basis = announcement["available_time"], announcement["metadata_json"]["availability_basis"]
                else:
                    mirror_day = download.get("issuer_uploaded_date")
                    if mirror_day and download.get("issuer_upload_time_verified") is True:
                        mirror_available, _ = _publication_time(None, mirror_day)
                        available = max(mirror_available, announcement["available_time"])
                        basis = "issuer_mirror_next_session"
                    else:
                        available, basis = collected, "observed_original_copy"
                metadata = {key: value for key, value in download.items() if key != "content"}
                cur.execute("""INSERT INTO qd_cn_filing_documents
                    (announcement_id,content_hash,object_key,byte_size,retrieved_url,content_type,
                     available_time,availability_status,collected_at,metadata_json)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) RETURNING *""",
                    (announcement["id"], checksum, key, len(download["content"]), download["document_url"],
                     download.get("content_type") or "application/pdf", available, basis, collected,
                     json.dumps(_json_safe(metadata), ensure_ascii=False)))
                document = cur.fetchone()
                db.commit()
                return document
            finally:
                cur.close()

    def read_document(self, document_id):
        document = query("SELECT * FROM qd_cn_filing_documents WHERE id=%s", (document_id,))
        if not document:
            raise ValueError("fundamentalSync.archiveDocumentMissing")
        path = self.root / document["object_key"]
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != document["content_hash"]:
            raise ValueError("fundamentalSync.archiveHashMismatch")
        return document, path

    def record_shares(self, symbol, row):
        canonical = canonical_cn_symbol(symbol)
        effective = date.fromisoformat(str(row["effective_date"])[:10])
        collected = _datetime_value(row.get("collected_at")) or datetime.now(timezone.utc)
        available, basis = _publication_time(row.get("announced_at"), row.get("announced_date"), collected)
        source = str(row.get("source") or SOURCE)
        if source != SOURCE and row.get("historical_content_verified") is not True:
            available, basis = collected, "observed_at_sync"
        elif row.get("availability_status"):
            basis = row["availability_status"]
        record_id = str(row.get("source_record_id") or _digest(row))
        shares = _finite_or_none(row.get("total_shares"))
        if shares is not None and (shares <= 0 or not shares.is_integer()):
            raise ValueError("fundamentalSync.invalidShareCount")
        identity = {"symbol": canonical, "effective_date": effective.isoformat(), "announced_at": row.get("announced_at"),
                    "announced_date": row.get("announced_date"), "total_shares": shares, "source": source,
                    "source_record_id": record_id, "raw": row.get("raw") or row.get("metadata"),
                    "raw_metadata": row.get("raw_metadata"), "raw_total_shares": row.get("raw_total_shares"),
                    "raw_unit": row.get("raw_unit"), "unit_status": row.get("unit_status")}
        revision = _digest(identity)
        with get_db_connection() as db:
            cur = db.cursor()
            try:
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"{source}:{record_id}",))
                cur.execute("SELECT * FROM qd_cn_share_observations WHERE source=%s AND source_record_id=%s ORDER BY id", (source, record_id))
                previous = cur.fetchall()
                replay = next((item for item in previous if item["revision_id"] == revision), None)
                if replay:
                    db.commit()
                    return replay
                if previous:
                    available, basis = max(available, collected), "observed_correction"
                metadata = {**row, "unit_verified": shares is not None}
                cur.execute("""INSERT INTO qd_cn_share_observations
                    (symbol,effective_date,announced_at,announced_date,available_time,total_shares,source,
                     source_record_id,revision_id,availability_status,metadata_json)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) RETURNING *""",
                    (canonical, effective, _datetime_value(row.get("announced_at")), row.get("announced_date"),
                     available, shares, source, record_id, revision, basis, json.dumps(_json_safe(metadata), ensure_ascii=False)))
                result = cur.fetchone()
                db.commit()
                return result
            finally:
                cur.close()

    @staticmethod
    def shares_as_of(symbol, when, *, recorded_before=None):
        instant = _datetime_value(when)
        return query("""SELECT * FROM qd_cn_share_observations WHERE symbol=%s
            AND effective_date<=%s AND available_time<=%s AND total_shares IS NOT NULL
            AND ingested_at<=%s ORDER BY effective_date DESC,available_time DESC,id DESC LIMIT 1""",
            (canonical_cn_symbol(symbol), instant.astimezone(ZoneInfo("Asia/Shanghai")).date(), instant,
             recorded_before or datetime.now(timezone.utc)))

    def sync_symbol(self, symbol, options=None):
        from app.data_sources.cn_public_filings import fetch_public_filings, download_public_document, fetch_share_history
        from app.data_sources.cn_filing_facts import parse_original_filing, PARSER_VERSION

        request = archive_options(options)
        canonical = canonical_cn_symbol(symbol)
        filings = fetch_public_filings(canonical, start_date=request["start_date"], end_date=request["end_date"], limit=request["listing_limit"])
        for filing in filings:
            announcement = self.record_announcement(filing)
            document = query("""SELECT d.*,x.parser_version FROM qd_cn_filing_documents d
                LEFT JOIN LATERAL (SELECT parser_version FROM qd_cn_filing_extractions WHERE document_id=d.id ORDER BY id DESC LIMIT 1) x ON TRUE
                WHERE d.announcement_id=%s ORDER BY d.id DESC LIMIT 1""", (announcement["id"],))
            if document:
                try:
                    self.read_document(document["id"])
                    needs_parse = document.get("parser_version") != PARSER_VERSION or announcement["status"] == "listed"
                    next_status = "downloaded" if needs_parse else None
                except ValueError:
                    next_status = "listed"
                if next_status:
                    query("UPDATE qd_cn_filing_announcements SET status=%s WHERE id=%s AND (claim_token IS NULL OR lease_until<NOW())", (next_status, announcement["id"]))
        errors = []
        try:
            for row in fetch_share_history(canonical, start_date=request["start_date"], end_date=request["end_date"]):
                self.record_shares(canonical, row)
        except Exception as exc:
            errors.append({"stage": "share_history", "error": f"{type(exc).__name__}: {exc}"[:500]})
        token = uuid.uuid4().hex
        eligible = query("""UPDATE qd_cn_filing_announcements SET claim_token=%s,
            lease_until=NOW()+INTERVAL '4 minutes',attempts=attempts+1,last_attempt_at=NOW()
            WHERE id IN (SELECT id FROM qd_cn_filing_announcements WHERE symbol=%s
                AND announced_date BETWEEN %s AND %s
                AND (claim_token IS NULL OR lease_until<NOW())
                AND (status IN ('listed','downloaded') OR (%s AND status='failed'))
                ORDER BY announced_date,id FOR UPDATE SKIP LOCKED LIMIT %s) RETURNING *""",
            (token, canonical, request["start_date"], request["end_date"], request["retry_failed"], request["document_limit"]), many=True)
        eligible.sort(key=lambda row: (row["announced_date"], row["id"]))
        by_id = {str(item["announcement_id"]): item for item in filings}
        processed = []
        for announcement in eligible:
            try:
                filing = by_id.get(announcement["announcement_id"]) or announcement["metadata_json"]
                document = query("SELECT * FROM qd_cn_filing_documents WHERE announcement_id=%s ORDER BY id DESC LIMIT 1", (announcement["id"],))
                if announcement["status"] == "downloaded" and document:
                    _, original_path = self.read_document(document["id"])
                    download = {"content": original_path.read_bytes(), "document_url": document["retrieved_url"]}
                else:
                    download = download_public_document(filing)
                    document = self.record_document(announcement, download)
                query("UPDATE qd_cn_filing_announcements SET status='downloaded' WHERE id=%s AND claim_token=%s", (announcement["id"], token))
                parsed = parse_original_filing(download["content"], title=announcement["title"], symbol=canonical,
                    announcement_id=announcement["announcement_id"], source_url=download["document_url"])
                self._record_extraction(announcement, document, parsed)
                status = "partial" if parsed.get("missing_fields") else "parsed"
                query("UPDATE qd_cn_filing_announcements SET status=%s,last_error='',claim_token=NULL,lease_until=NULL WHERE id=%s AND claim_token=%s", (status, announcement["id"], token))
                processed.append({"announcement_id": announcement["announcement_id"], "document_id": document["id"], "content_hash": document["content_hash"], "status": status})
            except Exception as exc:
                detail = f"{type(exc).__name__}: {exc}"[:1000]
                query("UPDATE qd_cn_filing_announcements SET status='failed',last_error=%s,claim_token=NULL,lease_until=NULL WHERE id=%s AND claim_token=%s", (detail, announcement["id"], token))
                errors.append({"announcement_id": announcement["announcement_id"], "stage": "document", "error": detail})
        projected = self._project_symbol(canonical)
        coverage = self.coverage(canonical, request)
        archive_status = "partial" if errors or coverage["failed_documents"] else "pending" if coverage["remaining_documents"] else "complete"
        return {"market": "CNStock", "symbol": canonical, "source": SOURCE, "options": request,
                "processed": processed, "projected_observations": projected, "errors": errors, "coverage": coverage,
                "archive_status": archive_status,
                "listing_truncated": len(filings) >= request["listing_limit"]}

    def _record_extraction(self, announcement, document, parsed):
        if parsed.get("source_sha256") != document["content_hash"] or parsed.get("symbol") != announcement["symbol"]:
            raise ValueError("fundamentalSync.invalidOriginalDocument")
        period = date.fromisoformat(parsed["period_end"])
        checksum = _digest(parsed)
        status = "partial" if parsed.get("missing_fields") else "parsed"
        query("""INSERT INTO qd_cn_filing_extractions
            (document_id,parser_version,extraction_hash,status,period_end,facts_json)
            VALUES (%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING""",
            (document["id"], parsed["parser_version"], checksum, status, period, json.dumps(_json_safe(parsed), ensure_ascii=False)))
        total = (parsed.get("values") or {}).get("shares_total")
        if total is not None:
            self.record_shares(announcement["symbol"], {"effective_date": period.isoformat(),
                    "announced_at": document["available_time"].isoformat(), "announced_date": document["available_time"].astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat(),
                "availability_status": document["availability_status"],
                "total_shares": total, "source": SOURCE, "source_record_id": announcement["announcement_id"],
                "metadata": {"content_hash": document["content_hash"], "evidence": (parsed.get("field_evidence") or {}).get("shares_total"), "original_announcement_date": str(announcement["announced_date"])}})

    def _project_symbol(self, symbol):
        with get_db_connection() as db:
            cur = db.cursor()
            try:
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"cn-filing-projection:{symbol}",))
                result = self._project_symbol_locked(symbol)
                db.commit()
                return result
            finally:
                cur.close()

    def _project_symbol_locked(self, symbol):
        events = query("""SELECT DISTINCT ON (d.id) a.announcement_id,a.announced_at,a.announced_date,a.original_url,
            d.id,d.content_hash,d.available_time,d.availability_status,x.period_end,x.facts_json
            FROM qd_cn_filing_documents d JOIN qd_cn_filing_announcements a ON a.id=d.announcement_id
            JOIN qd_cn_filing_extractions x ON x.document_id=d.id
            WHERE a.symbol=%s AND x.status IN ('parsed','partial') ORDER BY d.id,x.recorded_at DESC,x.id DESC""", (symbol,), many=True)
        events.sort(key=lambda row: (row["available_time"], row["period_end"], row["id"]))
        known = {}
        for event in events:
            known[event["period_end"]] = event
            period = max(known)
            current = known[period]
            values = _project_values(period, known)
            components = list(known.values())
            original_basis = {"publication_next_session", "original_publication_timestamp"}
            vintage = "original_public_filing" if all(row["availability_status"] in original_basis for row in components) else "observed_original_copy"
            shares = self.shares_as_of(symbol, event["available_time"])
            if shares:
                values["shares_outstanding"] = shares["total_shares"]
                equity = values.get("shareholder_equity")
                values["book_value"] = equity / shares["total_shares"] if equity is not None else None
            price = _valuation_price(symbol, event["available_time"], shares)
            if price:
                values["market_cap"] = price["close"] * shares["total_shares"]
                values["pe_ratio"] = _ratio(values["market_cap"], values.get("net_income_ttm"))
                values["pb_ratio"] = _ratio(values["market_cap"], values.get("shareholder_equity"))
            FundamentalDataService.upsert({"market": "CNStock", "symbol": symbol, "period_end": period,
                "available_at": event["available_time"].astimezone(ZoneInfo("Asia/Shanghai")).date(),
                "available_time": event["available_time"], "collected_at": datetime.now(timezone.utc),
                "frequency": current["facts_json"].get("frequency") or "quarterly", "currency": "CNY",
                "source": SOURCE, "source_version": current["facts_json"]["parser_version"],
                "availability_status": event["availability_status"],
                "metadata": {"pointInTime": True, "observationType": "historical_report",
                    "ratioUnit": "fraction",
                    "availabilitySource": event["availability_status"], "vintageCoverage": vintage,
                    "announcementId": current["announcement_id"], "sourceUrl": current["original_url"],
                    "contentHash": current["content_hash"], "fieldEvidence": current["facts_json"].get("field_evidence") or {},
                    "componentDocuments": sorted({row["content_hash"] for row in known.values()}),
                    "componentAvailability": [{"content_hash": row["content_hash"], "available_time": row["available_time"].isoformat(),
                        "availability_status": row["availability_status"]} for row in components],
                    "sharesRevision": shares["revision_id"] if shares else None,
                    "valuationPrice": price, "valuationState": "available" if price else "verified_raw_price_unavailable"}, **values})
        return len(events)

    @staticmethod
    def coverage(symbol, options=None):
        request = archive_options(options)
        rows = query("""SELECT a.id,a.announcement_id,a.title,a.announced_date,a.status,a.last_error,a.original_url,
            d.id AS document_id,d.content_hash,d.retrieved_url,d.available_time,d.availability_status,
            x.period_end,x.facts_json FROM qd_cn_filing_announcements a
            LEFT JOIN LATERAL (SELECT * FROM qd_cn_filing_documents WHERE announcement_id=a.id ORDER BY id DESC LIMIT 1) d ON TRUE
            LEFT JOIN LATERAL (SELECT * FROM qd_cn_filing_extractions WHERE document_id=d.id ORDER BY recorded_at DESC,id DESC LIMIT 1) x ON TRUE
            WHERE a.symbol=%s AND a.announced_date BETWEEN %s AND %s ORDER BY a.announced_date,a.id""",
            (canonical_cn_symbol(symbol), request["start_date"], request["end_date"]), many=True)
        shares = query("SELECT COUNT(*) AS records,COUNT(total_shares) AS unit_verified_records,MIN(effective_date) AS first_effective_date,MAX(effective_date) AS last_effective_date FROM qd_cn_share_observations WHERE symbol=%s", (canonical_cn_symbol(symbol),))
        return {"configured_start": request["start_date"], "configured_end": request["end_date"],
                "announcements": len(rows), "cached_documents": sum(row["document_id"] is not None for row in rows),
                "remaining_documents": sum(row["status"] in {"listed","downloaded"} for row in rows),
                "failed_documents": sum(row["status"] == "failed" for row in rows),
                "partial_documents": sum(row["status"] == "partial" for row in rows),
                "first_announcement_date": min((row["announced_date"] for row in rows), default=None),
                "last_announcement_date": max((row["announced_date"] for row in rows), default=None),
                "report_periods": sorted({str(row["period_end"]) for row in rows if row["period_end"]}),
                "shares": shares, "items": rows}


def _ratio(left, right):
    return left / right if left is not None and right not in (None, 0) else None


def _project_values(period, known):
    current = known[period]["facts_json"].get("values") or {}
    prior_date = (date(period.year, period.month - 2, 1) - timedelta(days=1)) if period.month != 3 else None
    prior = (known.get(prior_date, {}).get("facts_json") or {}).get("values") or {}
    year_ago = period.replace(year=period.year - 1)
    previous_year = (known.get(year_ago, {}).get("facts_json") or {}).get("values") or {}
    annual = (known.get(date(period.year - 1, 12, 31), {}).get("facts_json") or {}).get("values") or {}
    values = {field: None for field in FUNDAMENTAL_FIELDS}
    for field in ("revenue", "net_income"):
        raw, before = _finite_or_none(current.get(field)), _finite_or_none(prior.get(field))
        if period.month == 3:
            values[field] = raw
        elif raw is not None and before is not None:
            values[field] = raw - before
    income = _finite_or_none(current.get("net_income"))
    annual_income = _finite_or_none(annual.get("net_income"))
    previous_income = _finite_or_none(previous_year.get("net_income"))
    if period.month == 12:
        values["net_income_ttm"] = income
    elif all(value is not None for value in (income, annual_income, previous_income)):
        values["net_income_ttm"] = income + annual_income - previous_income
    values["shareholder_equity"] = _finite_or_none(current.get("parent_equity"))
    values["total_debt"] = _finite_or_none(current.get("total_debt"))
    cash, capex = _finite_or_none(current.get("operating_cash_flow")), _finite_or_none(current.get("capex_cash_flow"))
    old_cash, old_capex = _finite_or_none(prior.get("operating_cash_flow")), _finite_or_none(prior.get("capex_cash_flow"))
    if cash is not None and capex is not None:
        if period.month == 3:
            values["free_cash_flow"] = cash - capex
        elif old_cash is not None and old_capex is not None:
            values["free_cash_flow"] = cash - capex - old_cash + old_capex
    revenue_growth = _ratio(_finite_or_none(current.get("revenue")), _finite_or_none(previous_year.get("revenue")))
    values["revenue_growth"] = revenue_growth - 1 if revenue_growth is not None else None
    values["return_on_equity"] = _ratio(values["net_income_ttm"], values["shareholder_equity"])
    values["debt_to_equity"] = _ratio(values["total_debt"], values["shareholder_equity"])
    return values


def _valuation_price(symbol, when, shares):
    if not shares:
        return None
    from app.data_sources.local_cn_stock import LocalCNStockStore
    rows = LocalCNStockStore().get_kline(symbol, limit=1, before_time=int(when.timestamp()), adjust="")
    if not rows:
        return None
    price = rows[-1]
    if price.get("source") != "akshare-eastmoney" or price.get("data_kind") != "historical":
        return None
    if shares["effective_date"] > date.fromisoformat(price["date"]):
        return None
    return {key: price.get(key) for key in ("date","close","available_at","source","data_kind","adjust")}
