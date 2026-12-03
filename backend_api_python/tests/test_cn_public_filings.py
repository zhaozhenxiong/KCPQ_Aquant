"""Primary release identities, bounded document transport, and share provenance."""

from datetime import datetime, timezone
import hashlib
import json
from types import SimpleNamespace

import pytest
import requests

from app.data_sources import cn_public_filings as provider


@pytest.fixture(autouse=True)
def clear_provider_caches():
    provider._organization_ids.cache_clear()
    provider._issuer_documents.cache_clear()
    yield
    provider._organization_ids.cache_clear()
    provider._issuer_documents.cache_clear()


class Response:
    def __init__(self, payload=None, content=b"", status=200, headers=None):
        self.payload = payload
        self.content = content
        self.status_code = status
        self.headers = headers or {}
        self.closed = False

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("Public endpoint error")

    def iter_content(self, chunk_size):
        yield self.content

    def close(self):
        self.closed = True


def announcement(**overrides):
    return {
        "secCode": "600519",
        "orgId": "gssh0600519",
        "announcementId": "1225649896",
        "announcementTitle": "贵州茅台2026年第三季度报告",
        "announcementTime": 1793376000000,
        "adjunctUrl": "finalpage/2026-10-31/1225649896.PDF",
        **overrides,
    }


def test_release_id_date_precision_and_correction_are_preserved():
    original = provider.normalize_public_filing("600519.SH", announcement())
    assert original["announced_date"] == "2026-10-31"
    assert original["announced_at"] is None
    assert original["announcement_precision"] == "date"
    assert original["document_type"] == "quarterly"
    assert original["document_url"].endswith("1225649896.PDF")
    assert original["announcement_id"] in original["url"]
    stamp = int(datetime(2026, 10, 31, 10, 30, tzinfo=timezone.utc).timestamp() * 1000)
    correction = provider.normalize_public_filing(
        "600519.SH",
        announcement(
            announcementId="1225649999",
            announcementTime=stamp,
            announcementTitle="贵州茅台2026年第三季度报告<em>更正</em>公告",
        ),
    )
    assert correction["announcement_id"] != original["announcement_id"]
    assert correction["is_correction"] is True
    assert correction["announced_at"] == "2026-10-31T10:30:00+00:00"
    assert "<em>" not in correction["title"]
    assert provider.normalize_public_filing("600000.SH", announcement()) is None
    assert (
        provider.normalize_public_filing(
            "600519.SH", announcement(announcementTitle="贵州茅台2025年年度报告摘要")
        )
        is None
    )


def test_bounded_listing_uses_primary_catalog_and_query(monkeypatch):
    calls = []
    monkeypatch.setattr(
        provider.requests,
        "get",
        lambda url, **kwargs: Response(
            {"stockList": [{"code": "600519", "orgId": "gssh0600519"}]}
        ),
    )

    def query(url, **kwargs):
        calls.append((url, kwargs))
        return Response({"announcements": [announcement()], "hasMore": False})

    monkeypatch.setattr(provider.requests, "post", query)
    result = provider.fetch_public_filings(
        "600519.SH", "2026-01-01", "2026-11-15", limit=2
    )
    assert len(result) == 1
    assert calls[0][0] == provider.CNINFO_QUERY
    assert calls[0][1]["timeout"] == (5, 15)
    assert calls[0][1]["data"]["stock"] == "600519,gssh0600519"
    assert "category_bcgz_szsh" in calls[0][1]["data"]["category"]
    with pytest.raises(ValueError):
        provider.fetch_public_filings("600519.SH", limit=101)


def test_original_pdf_transport_returns_hash_and_closes_response(monkeypatch):
    content = b"%PDF-1.7\noriginal issuer report"
    response = Response(content=content, headers={"Content-Type": "application/pdf"})
    monkeypatch.setattr(provider.requests, "get", lambda *args, **kwargs: response)
    result = provider.download_public_document(
        provider.normalize_public_filing("600519.SH", announcement())
    )
    assert result["content"] == content
    assert result["sha256"] == hashlib.sha256(content).hexdigest()
    assert result["historical_content_verified"] is True
    assert response.closed


def test_issuer_mirror_is_explicit_and_has_observation_time_vintage(monkeypatch):
    filing = provider.normalize_public_filing("600519.SH", announcement())
    mirror = "https://www.moutaichina.com/mtgf/articleFileDir/2026-11/10/report.pdf"
    index = f'<li><a href="{mirror}">{filing["title"]}</a><span>2026-10-31</span></li>'.encode()

    def get(url, **kwargs):
        if url == filing["document_url"]:
            raise requests.exceptions.SSLError("Original endpoint unavailable")
        return Response(
            content=index if url.endswith("index.html") else b"%PDF-1.7\nmirror"
        )

    monkeypatch.setattr(provider.requests, "get", get)
    result = provider.download_public_document(filing)
    assert result["document_url"] == mirror
    assert result["original_document_url"] == filing["document_url"]
    assert result["historical_content_verified"] is False
    assert result["issuer_index_url"] == provider.ISSUER_FINANCIAL_INDEX["600519.SH"]
    assert result["issuer_uploaded_date"] == "2026-11-10"
    assert result["collected_at"]


@pytest.mark.parametrize(
    "response",
    [
        Response(status=302, headers={"Location": "http://127.0.0.1/private"}),
        Response(content=b"not a PDF"),
        Response(content=b"%PDF-1.7", headers={"Content-Length": "1000"}),
    ],
)
def test_document_download_rejects_redirects_invalid_bytes_and_oversize(
    monkeypatch, response
):
    monkeypatch.setattr(provider, "_issuer_documents", lambda symbol: [])
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        return response

    monkeypatch.setattr(provider.requests, "get", get)
    with pytest.raises(ValueError):
        provider.download_public_document(
            provider.normalize_public_filing("600519.SH", announcement()), max_bytes=100
        )
    assert len(calls) == 1
    assert response.closed


def test_share_event_dates_units_and_identity_are_explicit():
    raw = {"DECLAREDATE": "2025-06-01", "VARYDATE": "2025-05-30", "F003N": "125619.78"}
    unknown = provider.normalize_share_history("600519.SH", [raw])[0]
    assert unknown["total_shares"] is None
    assert unknown["raw_total_shares"] == "125619.78"
    assert unknown["unit_status"] == "unknown"
    known = provider.normalize_share_history(
        "600519.SH", [raw], share_unit="ten_thousand_shares"
    )[0]
    assert known["total_shares"] == 1256197800
    assert known["announced_date"] == "2025-06-01"
    assert known["effective_date"] == "2025-05-30"
    assert known["announced_at"] is None
    assert known["availability_status"] == "date"
    assert known["source_record_id"] == unknown["source_record_id"]
    unavailable = provider.normalize_share_history(
        "600519.SH", [{"VARYDATE": "2025-05-30", "F003N": 10}], share_unit="share"
    )[0]
    assert unavailable["availability_status"] == "unknown"


def test_share_sdk_is_bounded_and_provider_failure_remains_explicit(monkeypatch):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "records": [
                        {
                            "公告日期": "2025-06-01",
                            "变动日期": "2025-05-30",
                            "总股本": 100,
                        }
                    ]
                }
            ),
        )

    monkeypatch.setattr(provider.subprocess, "run", run)
    assert (
        provider.fetch_share_history("600519.SH", "2025-01-01", "2026-11-15")[0][
            "raw_total_shares"
        ]
        == 100
    )
    assert calls[0][0][-3:] == ["600519", "20250101", "20261115"]
    assert calls[0][1]["timeout"] == 30
    monkeypatch.setattr(
        provider.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=2, stdout='{"error_type":"SSLError"}'
        ),
    )
    with pytest.raises(ValueError, match="SSLError"):
        provider.fetch_share_history("600519.SH")


def test_corrected_share_content_keeps_event_identity_and_sanitizes_json():
    raw = {
        "DECLAREDATE": "2025-06-01",
        "VARYDATE": "2025-05-30",
        "F003N": "125619.78",
        "other": float("nan"),
    }
    first = provider.normalize_share_history("600519.SH", [raw])[0]
    revised = provider.normalize_share_history(
        "600519.SH", [{**raw, "F003N": "125008.16"}]
    )[0]
    assert first["source_record_id"] == revised["source_record_id"]
    assert first["raw_total_shares"] != revised["raw_total_shares"]
    assert first["raw_metadata"]["other"] is None
    json.dumps(first, allow_nan=False)
    new_event = provider.normalize_share_history(
        "600519.SH", [{**raw, "DECLAREDATE": "2025-06-02"}]
    )[0]
    assert first["source_record_id"] != new_event["source_record_id"]


def test_full_issuer_name_is_bound_to_primary_announcement_title():
    result = provider.normalize_public_filing(
        "600000.SH",
        announcement(
            secCode="600000",
            announcementTitle="上海浦东发展银行股份有限公司2026年第三季度报告",
        ),
    )
    assert result["issuer_name"] == "上海浦东发展银行股份有限公司"


def test_listing_page_limit_cannot_silently_claim_complete_coverage(monkeypatch):
    calls = []
    monkeypatch.setattr(
        provider.requests,
        "get",
        lambda url, **kwargs: Response(
            {"stockList": [{"code": "600519", "orgId": "gssh0600519"}]}
        ),
    )

    def query(url, **kwargs):
        calls.append(kwargs["data"]["pageNum"])
        return Response({"announcements": [announcement()], "hasMore": True})

    monkeypatch.setattr(provider.requests, "post", query)
    with pytest.raises(ValueError, match="pagination limit"):
        provider.fetch_public_filings(
            "600519.SH", "2025-01-01", "2026-11-15", limit=100
        )
    assert calls == [1, 2, 3, 4, 5]


def test_public_catalog_and_issuer_index_refresh_after_finite_cache_ttl(monkeypatch):
    clock = {"seconds": 299}
    calls = {"catalog": 0, "issuer": 0}
    monkeypatch.setattr(provider.time, "monotonic", lambda: clock["seconds"])

    def get(url, **kwargs):
        if url == provider.CNINFO_STOCKS:
            calls["catalog"] += 1
            rows = [{"code": "600519", "orgId": "gssh0600519"}]
            if clock["seconds"] >= 300:
                rows.append({"code": "600001", "orgId": "new-issuer"})
            return Response({"stockList": rows})
        calls["issuer"] += 1
        year = "2025" if clock["seconds"] < 300 else "2026"
        content = f'<li><a href="/mtgf/articleFileDir/{year}-11/10/report.pdf">贵州茅台{year}年第三季度报告</a><span>{year}-10-31</span></li>'
        return Response(content=content.encode())

    monkeypatch.setattr(provider.requests, "get", get)
    assert "600001" not in provider._organization_ids()
    assert "2025" in provider._issuer_documents("600519.SH")[0]["title"]
    provider._organization_ids()
    provider._issuer_documents("600519.SH")
    assert calls == {"catalog": 1, "issuer": 1}
    clock["seconds"] = 300
    assert provider._organization_ids()["600001"] == "new-issuer"
    assert "2026" in provider._issuer_documents("600519.SH")[0]["title"]
    assert calls == {"catalog": 2, "issuer": 2}
