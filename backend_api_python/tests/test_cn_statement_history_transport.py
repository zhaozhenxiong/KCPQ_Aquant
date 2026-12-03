"""Bounded financial-provider transport and lossless normalizer inputs."""

from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from app.data_sources import cn_fundamental_history as provider


def test_statement_timeout_is_bounded_and_sanitized(monkeypatch):
    calls = []

    def timed_out(args, **kwargs):
        calls.append((args, kwargs))
        raise provider.subprocess.TimeoutExpired(
            cmd="private provider request details", timeout=90
        )

    monkeypatch.setattr(provider.subprocess, "run", timed_out)
    with pytest.raises(TimeoutError, match="exceeded 90 seconds") as failure:
        provider.fetch_cn_statement_history("600519.SH")
    assert calls[0][1]["timeout"] == 90
    assert "private" not in str(failure.value)


def test_statement_child_errors_exclude_stderr_and_raw_provider_messages(monkeypatch):
    monkeypatch.setattr(
        provider.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=2,
            stdout=json.dumps({"error_type": "ConnectionError"}),
            stderr="private credentials",
        ),
    )
    with pytest.raises(RuntimeError, match="ConnectionError") as failure:
        provider.fetch_cn_statement_history("600519.SH")
    assert "credentials" not in str(failure.value)
    monkeypatch.setattr(
        provider.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout="private malformed provider response"
        ),
    )
    with pytest.raises(RuntimeError, match="Invalid AKShare") as failure:
        provider.fetch_cn_statement_history("600519.SH")
    assert "private" not in str(failure.value)


def test_delisted_statement_method_suffix_and_empty_column_schema(monkeypatch):
    calls = []

    def response(args, **kwargs):
        calls.append(args)
        frame = {"columns": ["REPORT_DATE", "NETCASH_OPERATE"], "records": []}
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "frames": {
                        kind: frame for kind in ("income", "balance", "cashflow")
                    },
                    "provider_version": "test-sdk",
                }
            ),
        )

    monkeypatch.setattr(provider.subprocess, "run", response)
    frames, version = provider.fetch_cn_statement_history("000001.SZ", delisted=True)
    assert calls[0][-2:] == ["SZ000001", "_delisted_em"]
    assert version == "test-sdk"
    assert list(frames) == ["income", "balance", "cashflow"]
    assert list(frames["cashflow"].columns) == ["REPORT_DATE", "NETCASH_OPERATE"]
    assert frames["cashflow"].empty


def test_real_child_json_roundtrip_preserves_dates_numbers_and_nulls(
    tmp_path, monkeypatch
):
    stub = tmp_path / "akshare.py"
    stub.write_text("""
import pandas as pd
__version__ = 'test-sdk'
def stock_profit_sheet_by_report_em(symbol):
    assert symbol == 'SH600519'
    return pd.DataFrame([{'REPORT_DATE': pd.Timestamp('2025-03-31'),
        'NOTICE_DATE': pd.Timestamp('2025-04-29T10:00:00+08:00'),
        'UPDATE_DATE': pd.Timestamp('2025-04-29T10:00:00+08:00'),
        'PARENT_NETPROFIT': 1234567890.1234567, 'TOTAL_OPERATE_INCOME': 9007199254740991,
        'MISSING': float('nan'), 'INFINITE': float('inf')}])
def stock_balance_sheet_by_report_em(symbol):
    return pd.DataFrame([{'REPORT_DATE': pd.Timestamp('2025-03-31'),
        'UPDATE_DATE': pd.Timestamp('2025-04-29T10:00:00+08:00'),
        'TOTAL_PARENT_EQUITY': 4000000000.25, 'TOTAL_SHARES': 100000000}])
def stock_cash_flow_sheet_by_report_em(symbol):
    return pd.DataFrame(columns=['REPORT_DATE', 'NETCASH_OPERATE'])
""")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    frames, version = provider.fetch_cn_statement_history("600519.SH")
    assert version == "test-sdk"
    income = frames["income"].iloc[0]
    assert income["REPORT_DATE"] == "2025-03-31T00:00:00"
    assert income["PARENT_NETPROFIT"] == 1234567890.1234567
    assert income["TOTAL_OPERATE_INCOME"] == 9007199254740991
    assert income["MISSING"] is None
    assert income["INFINITE"] is None
    assert frames["cashflow"].empty
    rows = provider.normalize_cn_statement_history(
        "600519.SH",
        frames,
        provider_version=version,
        collected_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    assert rows[-1]["net_income"] == 1234567890.1234567
    assert pd.Timestamp(rows[-1]["available_time"]) == pd.Timestamp(
        "2025-04-29T02:00:00Z"
    )
    assert rows[-1]["source_version"] == "test-sdk"
