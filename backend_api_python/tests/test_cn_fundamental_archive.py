"""Original-report projection, stable provenance and raw-price restrictions."""

from datetime import date, datetime, timezone

import pytest

from app.services.cn_fundamental_archive import CNFundamentalArchive, _project_values, _valuation_price, archive_options
from app.services.fundamental_data import _prepare_observation


def report(revenue, income, cash, capex):
    return {"facts_json": {"values": {"revenue": revenue, "net_income": income,
                                      "operating_cash_flow": cash, "capex_cash_flow": capex}}}


def test_original_ytd_reports_convert_fiscal_quarters_ttm_and_cash_flow():
    known = {
        date(2024, 9, 30): report(300, 30, 90, 10),
        date(2024, 12, 31): report(400, 40, 100, 15),
        date(2025, 3, 31): report(100, 10, 20, 5),
        date(2025, 6, 30): report(250, 25, 55, 8),
        date(2025, 9, 30): report(400, 40, 80, 12),
        date(2025, 12, 31): report(650, 65, 125, 20),
    }
    june = _project_values(date(2025, 6, 30), known)
    assert june['revenue'] == 150
    assert june['net_income'] == 15
    assert june['free_cash_flow'] == 32
    september = _project_values(date(2025, 9, 30), known)
    assert september['net_income'] == 15
    assert september['net_income_ttm'] == 50
    assert september['free_cash_flow'] == 21
    december = _project_values(date(2025, 12, 31), known)
    assert december['net_income'] == 25
    assert december['net_income_ttm'] == 65
    assert december['free_cash_flow'] == 37


def test_archive_identity_retains_parser_and_document_evidence_revisions():
    original = {'market': 'CNStock', 'symbol': '600519.SH', 'period_end': '2025-03-31',
                'available_at': '2025-04-30', 'source': 'cninfo_original_filings', 'source_version': 'parser1',
                'net_income': 10, 'metadata': {'contentHash': 'first', 'componentDocuments': ['first']}}
    first = _prepare_observation(original)['revision_id']
    assert _prepare_observation(dict(original, collected_at='2026-11-15'))['revision_id'] == first
    assert _prepare_observation(dict(original, source_version='parser2'))['revision_id'] != first
    changed = dict(original, metadata={'contentHash': 'second', 'componentDocuments': ['second']})
    assert _prepare_observation(changed)['revision_id'] != first


def test_archive_object_storage_is_content_addressed_and_repairs_corrupt_copy(tmp_path):
    archive = CNFundamentalArchive(tmp_path)
    content = b'%PDF-1.7\nsynthetic archive fixture\n'
    digest, key = archive._write_object(content)
    assert archive._write_object(content) == (digest, key)
    (tmp_path / key).write_bytes(b'corrupted')
    assert archive._write_object(content) == (digest, key)
    assert (tmp_path / key).read_bytes() == content
    with pytest.raises(ValueError, match='invalidOriginalDocument'):
        archive._write_object(b'not a document')


def test_archive_options_match_provider_bounds_and_require_bounded_batch():
    options = archive_options({'start_date': '2025-01-01', 'end_date': '2025-12-31'})
    assert options['document_limit'] == 3
    assert options['listing_limit'] == 100
    for payload in ({'document_limit': 4}, {'document_limit': True}, {'start_date': '2025-12-31', 'end_date': '2025-01-01'}):
        with pytest.raises(ValueError):
            archive_options(payload)


def test_synthetic_prices_cannot_create_persisted_archive_valuations(monkeypatch):
    from app.data_sources.local_cn_stock import LocalCNStockStore
    monkeypatch.setattr(LocalCNStockStore, 'get_kline', lambda *args, **kwargs: [{
        'source': 'synthetic-demo', 'data_kind': 'synthetic', 'date': '2025-04-30', 'close': 20,
    }])
    shares = {'effective_date': date(2025, 3, 31), 'total_shares': 100}
    assert _valuation_price('600519.SH', datetime(2025, 5, 1, tzinfo=timezone.utc), shares) is None


def test_archive_http_contract_retains_authentication_and_typed_options(app, client):
    from app.openapi import get_openapi_api
    from app.openapi.register import enrich_spec

    with app.app_context():
        paths = enrich_spec(get_openapi_api(app).spec.to_dict())['paths']
    schema = paths['/api/factors/fundamentals/universe/{universe_id}/sync']['post']['requestBody']['content']['application/json']['schema']
    assert 'archive' in schema['properties']['mode']['enum']
    assert schema['properties']['archive_options']['properties']['document_limit']['maximum'] == 3
    content = paths['/api/factors/fundamentals/archive/documents/{document_id}/content']['get']['responses']['200']['content']
    assert content['application/pdf']['schema']['format'] == 'binary'
    assert client.get('/api/factors/fundamentals/archive/documents/1/content').status_code == 401
