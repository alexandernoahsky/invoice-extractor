"""Offline, rule-based extractor.

Used when no AI provider is configured, so the service runs for free.
It handles common, cleanly formatted invoices; the AI engine handles the rest.

Design notes:
- Text is processed one line at a time and very long lines are skipped, so
  every pattern runs on short, bounded input (no catastrophic backtracking).
- Patterns only match spaces and tabs ([ \\t]), never newlines.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Iterator, Optional

from .models import Invoice, LineItem

MAX_LINE_LENGTH = 500

_I = re.IGNORECASE

# Amount: optional sign, optional currency prefix, thousands separators, optional cents.
_MONEY = r"[-+]?(?:[A-Z]{1,3}\$|\$)?[ \t]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?"
_AMOUNT_AT_END = re.compile(rf"(\(?{_MONEY}\)?)[ \t]*(?:[A-Z]{{3}})?[ \t]*$")

_VENDOR = re.compile(r"^[ \t]*(?:from|vendor|seller|bill(?:ed)?[ \t]+from)[ \t]*:[ \t]*(\S.*)$", _I)
_NUMBER = re.compile(
    r"^[ \t]*(?:invoice|inv\.?|receipt)[ \t]*(?:number|no\.|no\b|#)[ \t]*[:#]?[ \t]*([A-Z0-9][A-Z0-9\-_/]*)", _I
)

_DATE_VALUE = (
    r"(\d{4}-\d{2}-\d{2}"
    r"|\d{4}/\d{1,2}/\d{1,2}"
    r"|\d{1,2}/\d{1,2}/\d{4}"
    r"|[A-Z][a-z]{2,8}\.?[ \t]+\d{1,2},?[ \t]+\d{4}"
    r"|\d{1,2}[ \t]+[A-Z][a-z]{2,8}\.?,?[ \t]+\d{4})"
)
_ISSUE_DATE = re.compile(
    rf"(?<!due[ \t])\b(?:invoice[ \t]+date|date[ \t]+issued|issue[ \t]+date|date)\b[ \t]*:?[ \t]*{_DATE_VALUE}", _I
)
_DUE_DATE = re.compile(rf"\b(?:due[ \t]+date|payment[ \t]+due|due)\b[ \t]*:?[ \t]*{_DATE_VALUE}", _I)

_SUBTOTAL = re.compile(r"^[ \t]*sub[ \t-]?total\b", _I)
_TAX_TOTAL = re.compile(r"^[ \t]*(?:total[ \t]+tax(?:es)?|tax(?:es)?[ \t]+total)\b", _I)
_TAX = re.compile(r"^[ \t]*(?:gst|pst|hst|qst|vat|sales[ \t]+tax|tax(?!able))\b", _I)
_TAX_REGISTRATION = re.compile(r"\b(?:reg(?:istration)?|number|no\.|#|bn|id)\b|#", _I)
_TOTAL_LABELS = ("balance due", "amount due", "total due", "grand total", "total")
_TOTAL = re.compile(r"^[ \t]*(balance[ \t]+due|amount[ \t]+due|total[ \t]+due|grand[ \t]+total|total)\b", _I)
_ADJUSTMENT = re.compile(r"\b(?:discount|shipping|freight|delivery|deposit|credit|fee|tip|rounding)\b", _I)

_CURRENCY_CODES = re.compile(r"\b(CAD|USD|EUR|GBP|AUD|NZD|MXN|JPY|CHF)\b")
_CURRENCY_PREFIXES = {"C$": "CAD", "CA$": "CAD", "US$": "USD", "A$": "AUD", "NZ$": "NZD", "€": "EUR", "£": "GBP"}

_COLUMNS = re.compile(r"[ \t]{2,}")
_NUMBER_ONLY = re.compile(r"^\d+(?:\.\d+)?$")
_NON_NUMERIC = re.compile(r"[^\d.]")

_TITLE_LINES = {"invoice", "receipt", "tax invoice", "bill", "statement", "quote", "estimate"}

_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}


def _lines(text: str) -> Iterator[str]:
    """Yield usable lines without copying the whole document."""
    for match in re.finditer(r"[^\r\n]+", text):
        line = match.group()
        if len(line) <= MAX_LINE_LENGTH and line.strip():
            yield line


def _money(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    negative = value.strip().startswith(("-", "(")) or value.strip().endswith(")")
    try:
        amount = round(float(_NON_NUMERIC.sub("", value)), 2)
    except ValueError:
        return None
    return -amount if negative else amount


def _amount_at_end(line: str) -> Optional[float]:
    m = _AMOUNT_AT_END.search(line)
    return _money(m.group(1)) if m else None


def _parse_date(value: str, warnings: list[str]) -> Optional[str]:
    value = value.strip()
    try:
        if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", value):
            y, m, d = map(int, re.split(r"[-/]", value))
            return date(y, m, d).isoformat()
        if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", value):
            a, b, y = map(int, value.split("/"))
            if a > 12:
                return date(y, b, a).isoformat()
            if b > 12:
                return date(y, a, b).isoformat()
            if a == b:
                return date(y, a, b).isoformat()
            warnings.append(f"Date '{value}' could be day/month or month/day; left blank.")
            return None
        parts = re.findall(r"[A-Za-z]+|\d+", value)
        month_word = next(p for p in parts if p.isalpha())
        day, year = (int(p) for p in parts if p.isdigit())
        month = _MONTHS.get(month_word[:3].lower())
        return date(year, month, day).isoformat() if month else None
    except (ValueError, StopIteration):
        return None


def _currency(text_line: str) -> Optional[str]:
    m = _CURRENCY_CODES.search(text_line)
    if m:
        return m.group(1)
    for prefix, code in _CURRENCY_PREFIXES.items():
        if prefix in text_line:
            return code
    return None


def _line_item(line: str) -> Optional[LineItem]:
    cols = _COLUMNS.split(line.strip())
    if len(cols) < 4:
        return None
    desc, qty, unit, amount = " ".join(cols[:-3]), cols[-3], cols[-2], cols[-1]
    qty = qty.rstrip("xX ").strip()
    if not _NUMBER_ONLY.match(qty):
        return None
    unit_value, amount_value = _money(unit), _money(amount)
    if unit_value is None or amount_value is None or not re.search(r"[A-Za-z]", desc):
        return None
    return LineItem(description=desc, quantity=float(qty), unit_price=unit_value, amount=amount_value)


def extract(text: str) -> tuple[Invoice, list[str]]:
    text = text.lstrip("﻿")
    warnings: list[str] = []

    vendor = number = issue = due = currency = None
    fallback_vendor: Optional[str] = None
    subtotal = tax_total = None
    taxes: list[float] = []
    totals: dict[str, float] = {}
    items: list[LineItem] = []
    has_adjustment = False

    for line in _lines(text):
        stripped = line.strip()

        if fallback_vendor is None and stripped.lower().rstrip(":") not in _TITLE_LINES \
                and ":" not in stripped and "#" not in stripped:
            fallback_vendor = stripped
        if vendor is None and (m := _VENDOR.match(line)):
            vendor = m.group(1).strip()
        if number is None and (m := _NUMBER.match(line)):
            number = m.group(1)
        if issue is None and (m := _ISSUE_DATE.search(line)):
            issue = _parse_date(m.group(1), warnings)
        if due is None and (m := _DUE_DATE.search(line)):
            due = _parse_date(m.group(1), warnings)
        if currency is None:
            currency = _currency(line)
        if _ADJUSTMENT.search(line):
            has_adjustment = True

        if _SUBTOTAL.match(line):
            subtotal = subtotal if subtotal is not None else _amount_at_end(line)
        elif _TAX_TOTAL.match(line):
            tax_total = tax_total if tax_total is not None else _amount_at_end(line)
        elif _TAX.match(line):
            if not _TAX_REGISTRATION.search(line):
                amount = _amount_at_end(line)
                if amount is not None:
                    taxes.append(amount)
        elif m := _TOTAL.match(line):
            label = re.sub(r"[ \t]+", " ", m.group(1).lower())
            amount = _amount_at_end(line)
            if amount is not None:
                totals.setdefault(label, amount)
        elif item := _line_item(line):
            items.append(item)

    tax = tax_total if tax_total is not None else (round(sum(taxes), 2) if taxes else None)
    total = next((totals[label] for label in _TOTAL_LABELS if label in totals), None)

    if currency is None and "$" in text:
        warnings.append("Currency symbol '$' found but no currency code; left blank.")

    invoice = Invoice(
        vendor_name=vendor or fallback_vendor,
        invoice_number=number,
        invoice_date=issue,
        due_date=due,
        currency=currency,
        subtotal=subtotal,
        tax=tax,
        total=total,
        line_items=items,
    )

    if total is None:
        warnings.append("No total found.")
    elif subtotal is not None and tax is not None and not has_adjustment:
        if abs(subtotal + tax - total) > 0.01:
            warnings.append("Subtotal + tax does not equal total; check the figures.")
    return invoice, warnings
