"""Deterministic facts from the current-period consolidated statements in a PDF.

The caller owns retrieval, immutable originals and announcement availability.
Comparative columns and narrative financial summaries do not create vintages.
Unrecognised layouts remain unresolved for review instead of supplying estimates.
"""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from statistics import median
from typing import Any


PARSER_VERSION = "cn-original-statements/1.1"
_NUMBER = re.compile(r"(?<![\d.])[-−]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d+)?(?![\d.])")
_HEADINGS = {
    "合并资产负债表": "balance",
    "合并利润表": "income",
    "合并现金流量表": "cashflow",
}
_FIELDS = {
    "revenue": ("income", r"(?:其中[:：])?营业(?:总)?收入"),
    "net_income": ("income", r"归属于(?:母公司(?:股东|所有者)|上市公司股东)的?净利润"),
    "parent_equity": ("balance", r"归属于母公司所有者权益(?:（或股东权益）)?(?:合计)?"),
    "operating_cash_flow": ("cashflow", r"经营活动产生的现金流量净额"),
    "capex_cash_flow": ("cashflow", r"购建固定资产[、,，]无形资产和其他长期资产支付的现金"),
    "short_term_borrowings": ("balance", r"短期借款"),
    "long_term_borrowings": ("balance", r"长期借款"),
    "bonds_payable": ("balance", r"应付债券"),
    "current_debt_due": ("balance", r"一年内到期的非流动负债"),
    "lease_liabilities": ("balance", r"租赁负债"),
    "total_debt": ("balance", r"有息负债(?:合计|总额)?"),
}
_UNIT_SCALE = {"元": 1, "千元": 1000, "万元": 10000, "百万元": 1000000, "亿元": 100000000}


class FilingIdentityError(ValueError):
    """The PDF does not establish the requested security and report period."""


@dataclass(frozen=True)
class _Line:
    page: int
    text: str


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _period_from_title(text: str) -> date | None:
    match = re.search(r"(20\d{2})年(第[一二三四1234]季度|半年度|中期|年度|年报)", _compact(text))
    if match is None:
        return None
    kind = match.group(2)
    month = {"第一季度": 3, "第1季度": 3, "第二季度": 6, "第2季度": 6,
             "第三季度": 9, "第3季度": 9, "第四季度": 12, "第4季度": 12,
             "半年度": 6, "中期": 6, "年度": 12, "年报": 12}[kind]
    return date(int(match.group(1)), month, 31 if month in (3, 12) else 30)


def _extract_pdf_pages(content: bytes) -> list[str]:
    from pypdf import PdfReader

    if not content.startswith(b"%PDF-"):
        raise ValueError("Original filing is not a PDF")
    reader = PdfReader(io.BytesIO(content))
    # A wider character grid preserves gaps between adjacent financial columns.
    return [page.extract_text(extraction_mode="layout", layout_mode_scale_weight=3) or "" for page in reader.pages]


def _sections(pages: list[str]) -> list[tuple[str, list[_Line]]]:
    sections: list[tuple[str, list[_Line]]] = []
    current: list[_Line] | None = None
    for page_number, page in enumerate(pages, 1):
        for line in page.splitlines():
            label = _compact(line)
            heading = _HEADINGS.get(label)
            if heading:
                current = []
                sections.append((heading, current))
            elif re.match(r"(?:母公司(?:资产负债|利润|现金流量)表|合并所有者权益变动表|公司负责人[:：]|法定代表人[:：])", label):
                current = None
            if current is not None and label:
                current.append(_Line(page_number, line))
    return sections


def _statement_unit(lines: list[_Line], period: date, kind: str) -> str | None:
    header = "\n".join(line.text for line in lines[:18])
    compact = _compact(header)
    unit = re.search(r"单位[:：](?:人民币)?(百万元|亿元|万元|千元|元)", compact)
    if unit is None or "人民币" not in compact:
        return None
    # Current-year columns must precede comparative-year columns in the header.
    current_year = str(period.year)
    previous_year = str(period.year - 1)
    current_first = any(
        current_year in line.text and previous_year in line.text
        and line.text.index(current_year) < line.text.index(previous_year)
        for line in lines[:18]
    )
    if not current_first:
        return None
    if kind == "balance" and f"{period.year}年{period.month}月{period.day}日" not in compact:
        return None
    if kind != "balance":
        # A duration heading establishes that the first column is cumulative.
        duration = rf"{period.year}年(?:1[—–－\-~～至]{period.month}月|(?:1[—–－\-~～至]{period.month}|第?[一二三四1234]+)季度|度)"
        quarter_label = {3: "第一季度", 6: "半年度", 9: "前三季度", 12: "年度"}[period.month]
        if re.search(duration, compact) is None and f"{period.year}年{quarter_label}" not in compact:
            return None
    return unit.group(1)


def _amount_matches(text: str) -> list[re.Match]:
    return list(_NUMBER.finditer(text))


def _column_centres(lines: list[_Line]) -> dict[int, tuple[float, float]]:
    pairs: dict[int, list[tuple[float, float]]] = {}
    for line in lines:
        # Decimal/comma amounts distinguish statement columns from note numbers.
        amounts = [match for match in _amount_matches(line.text) if "." in match.group() or "," in match.group() or "，" in match.group()]
        if len(amounts) >= 2:
            pair = tuple((match.start() + match.end()) / 2 for match in amounts[-2:])
            pairs.setdefault(line.page, []).append(pair)
    result = {}
    for page, positions in pairs.items():
        left = median(pair[0] for pair in positions)
        right = median(pair[1] for pair in positions)
        if right - left >= 8:
            result[page] = (left, right)
    return result


def _row_label(lines: list[_Line], index: int) -> tuple[str, str]:
    line = lines[index]
    matches = _amount_matches(line.text)
    # Numbering such as "1." is part of the label. Monetary values sit after it.
    monetary = [match for match in matches if "." in match.group() or "," in match.group() or "，" in match.group()]
    prefix = line.text[:monetary[0].start()] if monetary else line.text
    prefix = re.sub(r"\s+\d+\s*$", "", prefix)
    fragments = [prefix.strip()]
    for continuation in lines[index + 1:index + 3]:
        label = re.sub(r"^(?:[一二三四五六七八九十]+[、.]|[（(]?[一二三四五六七八九十\d]+[)）.、])", "", _compact("".join(fragments)))
        if any(re.match(rf"^(?:{pattern})(?:$|[（(])", label) for _, pattern in _FIELDS.values()):
            break
        if continuation.page != line.page or _amount_matches(continuation.text):
            break
        # Wrapped labels occupy the same left-hand column as their first line.
        if len(continuation.text) - len(continuation.text.lstrip()) > 15:
            break
        fragments.append(continuation.text.strip())
    label = _compact("".join(fragments))
    label = re.sub(r"^(?:[一二三四五六七八九十]+[、.]|[（(]?[一二三四五六七八九十\d]+[)）.、])", "", label)
    return label, " ".join(fragments)


def _current_amount(line: _Line, columns: dict[int, tuple[float, float]]) -> str | None:
    edges = columns.get(line.page)
    if edges is None:
        return None
    left, right = edges
    matches = [match for match in _amount_matches(line.text)
               if abs((match.start() + match.end()) / 2 - left) < (right - left) / 3]
    if len(matches) != 1:
        return None
    return matches[0].group()


def _evidence(line: _Line, label: str, raw: str, unit: str, kind: str, digest: str, source_url: str) -> dict[str, Any]:
    return {
        "page": line.page,
        "label": label,
        "raw_value": raw,
        "raw_unit": unit,
        "unit": "CNY",
        "scale": _UNIT_SCALE[unit],
        "scope": "consolidated",
        "statement": kind,
        "period_basis": "instant" if kind == "balance" else "ytd",
        "excerpt": line.text.strip(),
        "source_sha256": digest,
        "source_url": source_url,
    }


def _share_facts(pages: list[str], digest: str, source_url: str) -> list[tuple[int, dict[str, Any]]]:
    facts = []
    for page_number, page in enumerate(pages, 1):
        compact = _compact(page)
        if "股份变动情况表" not in compact or "单位：股" not in compact or "本次变动后" not in compact:
            continue
        lines = page.splitlines()
        headers = [line for line in lines if line.count("数量") >= 2 and "比例" in line]
        if len(headers) != 1:
            continue
        quantity_edge = list(re.finditer("数量", headers[0]))[-1].end()
        percentage_start = headers[0].rfind("比例")
        for line in lines:
            if re.match(r"(?:[一二三四五六七八九十]+[、.])?股份总数", _compact(line)) is None:
                continue
            matches = [match for match in _amount_matches(line)
                       if abs(match.end() - quantity_edge) <= 15 and match.end() < percentage_start]
            if len(matches) != 1 or "." in matches[0].group() or "-" in matches[0].group():
                continue
            raw = matches[0].group()
            value = int(raw.replace(",", "").replace("，", ""))
            facts.append((value, {
                "page": page_number, "label": "股份总数", "raw_value": raw, "raw_unit": "股",
                "unit": "shares", "scale": 1, "scope": "issuer", "statement": "share_change_table",
                "period_basis": "instant", "excerpt": line.strip(),
                "source_sha256": digest, "source_url": source_url,
            }))
    return facts


def parse_original_filing(
    content: bytes,
    *,
    title: str,
    symbol: str,
    announcement_id: str,
    source_url: str,
) -> dict[str, Any]:
    """Return explicit current-period CNY facts with one-based PDF evidence.

    Share capital measured in yuan never establishes shares outstanding. Empty
    debt cells, dashes and omitted rows stay missing. Debt components remain
    separate because the document may omit other interest-bearing liabilities.
    """
    pages = _extract_pdf_pages(content)
    identity_text = _compact("\n".join(pages[:4]))
    code_match = re.search(r"(?<!\d)(\d{6})(?!\d)", symbol)
    if code_match is None:
        raise FilingIdentityError("A six-digit A-share security code is required")
    code = code_match.group(1)
    declared_codes = re.findall(r"(?:证券代码|股票代码|公司代码)[:：]?(\d{6})", identity_text)
    if code not in declared_codes:
        raise FilingIdentityError("Original PDF does not identify the requested security")
    period = _period_from_title(title)
    if period is None or _period_from_title(identity_text) != period:
        raise FilingIdentityError("Original PDF and announcement report periods do not match")
    digest = hashlib.sha256(content).hexdigest()
    values = {field: None for field in (*_FIELDS, "shares_total")}
    evidence: dict[str, dict[str, Any]] = {}
    selected_priorities: dict[str, int] = {}
    issues = []
    ambiguous = set()
    for kind, lines in _sections(pages):
        unit = _statement_unit(lines, period, kind)
        if unit is None:
            issues.append({"statement": kind, "page": lines[0].page, "reason": "unverified_currency_period_or_column_order"})
            continue
        columns = _column_centres(lines)
        for index, line in enumerate(lines):
            label, displayed_label = _row_label(lines, index)
            for field, (statement, pattern) in _FIELDS.items():
                if statement != kind or re.match(rf"^(?:{pattern})(?:$|[（(])", label) is None:
                    continue
                raw = _current_amount(line, columns)
                if raw is None:
                    continue
                value = float(Decimal(raw.replace(",", "").replace("，", "").replace("−", "-")) * _UNIT_SCALE[unit])
                # Match the existing provider's TOTAL_OPERATE_INCOME priority.
                priority = int(field == "revenue" and "营业总收入" in label)
                existing_priority = selected_priorities.get(field, -1)
                if priority < existing_priority:
                    continue
                if priority > existing_priority:
                    ambiguous.discard(field)
                elif values[field] is not None and values[field] != value:
                    ambiguous.add(field)
                    continue
                values[field] = value
                evidence[field] = _evidence(line, displayed_label, raw, unit, kind, digest, source_url)
                selected_priorities[field] = priority
    for value, field_evidence in _share_facts(pages, digest, source_url):
        if values["shares_total"] is not None and values["shares_total"] != value:
            ambiguous.add("shares_total")
        values["shares_total"] = value
        evidence["shares_total"] = field_evidence
    for field in ambiguous:
        values[field] = None
        evidence.pop(field, None)
        issues.append({"field": field, "reason": "conflicting_current_period_statement_values"})
    return {
        "symbol": symbol,
        "announcement_id": str(announcement_id),
        "period_end": period.isoformat(),
        "frequency": "annual" if period.month == 12 else "quarterly",
        "currency": "CNY",
        "values": values,
        "field_evidence": evidence,
        "missing_fields": [field for field, value in values.items() if value is None],
        "issues": issues,
        "parser_version": PARSER_VERSION,
        "source_sha256": digest,
        "source_url": source_url,
        "page_count": len(pages),
        "share_effective_date": period.isoformat() if values["shares_total"] is not None else None,
    }
