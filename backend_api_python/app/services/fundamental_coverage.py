"""Field-level coverage at a user-selected observation date."""
import json
import math
from datetime import date, datetime, timezone

from app.services.fundamental_data import FUNDAMENTAL_FIELDS, get_fundamental_data_service, _as_of_time
from app.services.fundamental_sync import fields_for, members_for, query

STALE_REPORT_AGE_DAYS = 200


def member_coverage(members, fields, as_of, source=None):
    get_fundamental_data_service().ensure_schema()
    fields = fields_for(fields)
    as_of = date.fromisoformat(str(as_of)[:10])
    cutoff = min(datetime.combine(as_of, datetime.max.time(), timezone.utc), datetime.now(timezone.utc))
    asia_cutoff = min(_as_of_time(as_of, market='CNStock'), datetime.now(timezone.utc))
    rows = query('''SELECT DISTINCT ON (market,symbol) * FROM qd_fundamental_snapshots
        WHERE symbol=ANY(%s) AND available_at<=%s
          AND COALESCE(available_time, available_at::timestamp AT TIME ZONE 'UTC')<=
              CASE WHEN market IN ('CNStock','HKStock') THEN %s ELSE %s END
          AND availability_status<>'unknown'
          AND (CAST(%s AS text) IS NULL OR source=%s OR (%s='archive' AND source='cninfo_original_filings') OR (%s='history' AND
              ((market='CNStock' AND source='akshare_cn_statements') OR
               (market IN ('USStock','HKStock') AND source='yfinance_quarterly') OR
               metadata_json->>'observationType'='historical_report')))
        ORDER BY market,symbol,period_end DESC,
                 COALESCE(available_time, available_at::timestamp AT TIME ZONE 'UTC') DESC,ingested_at DESC,id DESC''',
        ([item['symbol'] for item in members], as_of, asia_cutoff, cutoff, source, source, source, source), True)
    found = {(r['market'], r['symbol']): r for r in rows}
    result = []
    for member in members:
        row = found.get((member['market'], member['symbol'])) or {}
        missing = []
        for field in fields:
            value = row.get(field)
            valid = isinstance(value, (float, int)) and math.isfinite(value)
            if field in {'market_cap', 'shares_outstanding'}:
                valid = valid and value > 0
            if not valid:
                missing.append(field)
        period_end = row.get('period_end')
        age_days = (as_of - period_end).days if period_end else None
        stale = age_days is not None and age_days > STALE_REPORT_AGE_DAYS
        state = 'no_data' if not row else 'stale' if stale else 'partial' if missing else 'ready'
        metadata = row.get('metadata_json') or {}
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
            except (TypeError, ValueError):
                metadata = {}
        result.append(dict(market=member['market'], symbol=member['symbol'], missing=missing, stale=stale,
            age_days=age_days, stale_after_days=STALE_REPORT_AGE_DAYS, state=state,
            available_at=row.get('available_at'), period_end=period_end, source=row.get('source'),
            available_time=row.get('available_time'), announced_at=row.get('announced_at'),
            availability_status=row.get('availability_status'), revision_id=row.get('revision_id'),
            vintage_coverage=metadata.get('vintageCoverage'),
            availability_basis=metadata.get('availabilitySource') or 'provider_snapshot' if row else None,
            ingested_at=row.get('ingested_at'), ready=state == 'ready'))
    return result


def coverage_for(user_id, universe_id, fields=None, as_of=None, mode=None, archive_options=None):
    fields = fields_for(fields)
    members = members_for(user_id, universe_id)
    source = 'archive' if mode == 'archive' else 'history' if mode == 'history' else None
    rows = member_coverage(members, fields, as_of or date.today(), source=source)
    result = dict(as_of=str(as_of or date.today()), fields=fields, acceptance_fields=fields,
        collected_fields=list(FUNDAMENTAL_FIELDS), available_fields=list(FUNDAMENTAL_FIELDS),
        stale_after_days=STALE_REPORT_AGE_DAYS, total=len(rows),
        ready=sum(item['ready'] for item in rows), items=rows)
    if mode == 'archive':
        from app.services.cn_fundamental_archive import CNFundamentalArchive
        for row in rows:
            row['archive'] = CNFundamentalArchive.coverage(row['symbol'], archive_options)
        result['archive_summary'] = {
            field: sum(row['archive'][field] for row in rows)
            for field in ('announcements', 'cached_documents', 'remaining_documents', 'failed_documents', 'partial_documents')
        }
    return result
