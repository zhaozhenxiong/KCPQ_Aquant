"""Original statement facts and conservative handling of ambiguous PDF layouts."""

import hashlib
import json
from pathlib import Path

import pytest

from app.data_sources import cn_filing_facts as filings


FIXTURES = Path(__file__).parent / "fixtures" / "cn_filing_facts"


def _parse(monkeypatch, pages, *, title="2026年第一季度报告", symbol="600519.SH"):
    monkeypatch.setattr(filings, "_extract_pdf_pages", lambda content: pages)
    return filings.parse_original_filing(
        b"%PDF-fixture", title=title, symbol=symbol,
        announcement_id="fixture", source_url="https://static.cninfo.com.cn/fixture.PDF",
    )


def _row(label, current, previous):
    return f"{label:<32}{current:>22}{previous:>22}"


def _balance(*rows, unit="元", currency="人民币"):
    return "\n".join([
        "证券代码：600519 2026年第一季度报告", "合并资产负债表", "2026年3月31日",
        f"单位：{unit} 币种：{currency}", "项目 2026年3月31日 2025年12月31日",
        _row("货币资金", "10,000.00", "9,000.00"),
        _row("应付账款", "3,000.00", "2,000.00"), *rows,
    ])


@pytest.mark.parametrize("key,expected", [
    ("2026q3", {
        "revenue": (133283652508.95, 8), "net_income": (64467425981.95, 9),
        "parent_equity": (271204740541.63, 8), "operating_cash_flow": (84058979832.29, 11),
        "capex_cash_flow": (1449998414.96, 11), "current_debt_due": (65827981.78, 7),
        "lease_liabilities": (196289702.23, 7),
    }),
    ("2025q1", {
        "revenue": (51443450583.77, 8), "net_income": (26847474238.76, 9),
        "parent_equity": (258357842676.41, 7), "operating_cash_flow": (8809195646.38, 10),
        "capex_cash_flow": (901104348.81, 11), "current_debt_due": (43647997.57, 7),
        "lease_liabilities": (241629566.56, 7),
    }),
    ("2025annual", {
        "revenue": (172054171890.91, 61), "net_income": (82320067101.68, 62),
        "parent_equity": (244637811032.18, 58), "operating_cash_flow": (61522204989.35, 65),
        "capex_cash_flow": (3127594916.41, 65), "current_debt_due": (44206237.05, 58),
        "lease_liabilities": (189504942.77, 58), "shares_total": (1252270215, 47),
    }),
])
def test_official_original_statement_text_fixtures(monkeypatch, key, expected):
    fixture = json.loads((FIXTURES / f"{key}.json").read_text())
    pages = [fixture["pages"].get(str(number), "") for number in range(1, fixture["page_count"] + 1)]
    result = _parse(monkeypatch, pages, title=fixture["title"])
    assert not result["issues"]
    for field, (value, page) in expected.items():
        assert result["values"][field] == value
        evidence = result["field_evidence"][field]
        assert evidence["page"] == page
        assert evidence["source_sha256"] == hashlib.sha256(b"%PDF-fixture").hexdigest()
        assert evidence["raw_value"] in evidence["excerpt"]
        assert evidence["unit"] == ("shares" if field == "shares_total" else "CNY")
    assert result["values"]["short_term_borrowings"] is None
    assert result["values"]["long_term_borrowings"] is None
    assert result["values"]["bonds_payable"] is None
    assert result["values"]["total_debt"] is None
    assert "total_debt" in result["missing_fields"]
    assert result["field_evidence"]["net_income"]["period_basis"] == "ytd"
    assert result["field_evidence"]["parent_equity"]["period_basis"] == "instant"
    assert "营业总收入" in result["field_evidence"]["revenue"]["label"]
    if key == "2025annual":
        assert result["share_effective_date"] == "2025-12-31"
        assert result["frequency"] == "annual"
    else:
        assert result["values"]["shares_total"] is None
        assert result["share_effective_date"] is None


def test_prior_only_debt_and_blank_cells_remain_unresolved(monkeypatch):
    page = _balance(
        _row("短期借款", "", "50,000.00"),
        _row("长期借款", "", ""),
        _row("应付债券", "—", "5,000.00"),
        _row("租赁负债", "0.00", "100.00"),
        _row("实收资本（或股本）", "1,000,000.00", "1,000,000.00"),
    )
    result = _parse(monkeypatch, [page])
    for field in ("short_term_borrowings", "long_term_borrowings", "bonds_payable", "total_debt", "shares_total"):
        assert result["values"][field] is None
    assert result["values"]["lease_liabilities"] == 0


def test_cny_scales_and_negative_cashflow_are_explicit(monkeypatch):
    page = "\n".join([
        "证券代码：600519 2026年第一季度报告", "合并现金流量表", "2026年1—3月",
        "单位：万元 币种：人民币", "项目 2026年第一季度 2025年第一季度",
        _row("经营活动产生的现金流量净额", "-1,000.25", "500.00"),
        _row("购建固定资产、无形资产和其他长期资产支付的现金", "300.50", "200.00"),
    ])
    result = _parse(monkeypatch, [page])
    assert result["values"]["operating_cash_flow"] == -10002500
    assert result["values"]["capex_cash_flow"] == 3005000
    assert result["field_evidence"]["operating_cash_flow"]["raw_unit"] == "万元"


@pytest.mark.parametrize("rows,expected,label", [
    ([('营业总收入', '10,000.00'), ('其中：营业收入', '9,000.00')], 10000, "营业总收入"),
    ([('其中：营业收入', '9,000.00'), ('营业总收入', '10,000.00')], 10000, "营业总收入"),
    ([('营业收入', '9,000.00')], 9000, "营业收入"),
    ([('营业总收入', ''), ('营业收入', '9,000.00')], 9000, "营业收入"),
    ([('营业总收入', '0.00'), ('营业收入', '9,000.00')], 0, "营业总收入"),
    ([('营业收入', '9,000.00'), ('营业收入', '8,000.00'), ('营业总收入', '10,000.00')], 10000, "营业总收入"),
])
def test_revenue_prefers_total_operating_income_with_operating_income_fallback(monkeypatch, rows, expected, label):
    page = "\n".join([
        "证券代码：600519 2026年第一季度报告", "合并利润表", "2026年1—3月",
        "单位：元 币种：人民币", "项目 2026年第一季度 2025年第一季度",
        *[_row(name, value, "7,000.00") for name, value in rows],
    ])
    result = _parse(monkeypatch, [page])
    assert result["values"]["revenue"] == expected
    assert result["field_evidence"]["revenue"]["label"] == label
    assert result["field_evidence"]["revenue"]["page"] == 1
    assert not result["issues"]


def test_conflicting_total_revenue_is_unresolved_despite_operating_income_fallback(monkeypatch):
    page = "\n".join([
        "证券代码：600519 2026年第一季度报告", "合并利润表", "2026年1—3月",
        "单位：元 币种：人民币", "项目 2026年第一季度 2025年第一季度",
        _row("营业总收入", "10,000.00", "7,000.00"),
        _row("营业总收入", "11,000.00", "7,000.00"),
        _row("营业收入", "9,000.00", "7,000.00"),
    ])
    result = _parse(monkeypatch, [page])
    assert result["values"]["revenue"] is None
    assert "revenue" not in result["field_evidence"]
    assert result["issues"][-1]["field"] == "revenue"


@pytest.mark.parametrize("title,symbol", [
    ("2025年第一季度报告", "600519.SH"), ("2026年第三季度报告", "600519.SH"),
    ("2026年第一季度报告", "000001.SZ"),
])
def test_wrong_security_or_period_rejects_document(monkeypatch, title, symbol):
    with pytest.raises(filings.FilingIdentityError):
        _parse(monkeypatch, [_balance()], title=title, symbol=symbol)


@pytest.mark.parametrize("page", [
    _balance(_row("长期借款", "1,000.00", "2,000.00"), currency="美元"),
    _balance(_row("长期借款", "1,000.00", "2,000.00")).replace(
        "项目 2026年3月31日 2025年12月31日", "项目 2025年12月31日 2026年3月31日"),
])
def test_unverified_currency_or_comparative_column_order_is_unresolved(monkeypatch, page):
    result = _parse(monkeypatch, [page])
    assert result["values"]["long_term_borrowings"] is None
    assert result["issues"][0]["reason"] == "unverified_currency_period_or_column_order"


def test_conflicting_consolidated_statements_remain_unresolved(monkeypatch):
    first = _balance(_row("长期借款", "1,000.00", "2,000.00"))
    second = _balance(_row("长期借款", "1,500.00", "2,000.00"))
    result = _parse(monkeypatch, [first, second])
    assert result["values"]["long_term_borrowings"] is None
    assert "long_term_borrowings" not in result["field_evidence"]
    assert result["issues"][-1]["reason"] == "conflicting_current_period_statement_values"


def test_parent_only_statement_does_not_replace_consolidated_fact(monkeypatch):
    page = _balance(_row("长期借款", "1,000.00", "2,000.00"))
    page += "\n母公司资产负债表\n" + _row("长期借款", "9,000.00", "8,000.00")
    result = _parse(monkeypatch, [page])
    assert result["values"]["long_term_borrowings"] == 1000


def test_non_pdf_original_is_rejected():
    with pytest.raises(ValueError, match="not a PDF"):
        filings.parse_original_filing(
            b"<html>blocked download</html>", title="2026年第一季度报告", symbol="600519.SH",
            announcement_id="fixture", source_url="https://static.cninfo.com.cn/fixture.PDF",
        )
