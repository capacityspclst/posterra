"""Card statements and expense exports (CSV with a header row) to AI charges.

This covers every system Posterra doesn't read directly: Expensify, Navan,
Emburse, Amex and bank card statements, or Concur, Ramp and Brex reports
exported by hand. Columns are matched loosely, by the names those exports use:
date, merchant (or description, vendor, payee), amount, currency, and who paid
(email, employee, cardholder, card member). Only the AI vendors' lines are kept.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter
from datetime import datetime
from typing import Any

from .pull import charge

DATE = (
    "date",
    "transaction date",
    "trans date",
    "purchase date",
    "posted date",
    "post date",
    "timestamp",
    "expense date",
)
MERCHANT = ("merchant", "merchant name", "merchant descriptor", "vendor", "vendor name", "payee", "description")
DETAIL = ("description", "memo", "comment", "business purpose", "purpose", "category", "expense type", "details")
AMOUNT = ("amount", "transaction amount", "amount (usd)", "amount usd", "total", "debit", "posted amount")
CURRENCY = ("currency", "currency code", "original currency", "transaction currency")
EMAIL = ("email", "employee email", "user email", "cardholder email", "card holder email", "submitter email")
NAME = ("employee", "employee name", "cardholder", "card holder", "cardholder name", "card member", "user", "name")
REPORT = ("report", "report name", "report id", "report title")
ID = ("id", "transaction id", "reference", "reference number", "entry id", "expense id")
REIMBURSABLE = ("reimbursable", "reimbursed", "personal card")
MAX_BYTES = 20 * 1024 * 1024
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ImportError_(ValueError):
    """An expense file Posterra can't read, with a message saying why."""


def _key(name: str) -> str:
    """A column name made comparable: lower case, with spaces and underscores alike."""
    return re.sub(r"[\s_]+", " ", (name or "").strip().lower())


def _pick(row: dict[str, str], keys: tuple[str, ...]) -> str:
    """The first non-empty value among these columns."""
    for k in keys:
        v = row.get(k)
        if v not in (None, ""):
            return str(v).strip()
    return ""


def _day(value: str) -> str:
    """YYYY-MM-DD from an ISO date, a numeric date (month first unless that can't be),
    or a date with the month's name.
    """
    v = value.strip()
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).strftime("%Y-%m-%d")
    except ValueError:
        pass
    m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", v)
    if m:
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        y += 2000 if y < 100 else 0
        month, day = (b, a) if a > 12 else (a, b)  # US month first, unless it can't be
        try:
            return datetime(y, month, day).strftime("%Y-%m-%d")
        except ValueError:
            pass
    for fmt in ("%d %b %Y", "%b %d %Y", "%b %d, %Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(v, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ImportError_(f"Couldn't read the date {value!r}. Use YYYY-MM-DD or MM/DD/YYYY.")


def _num(value: str) -> float:
    """An amount from text with commas or a currency sign; brackets make it negative,
    and unreadable text is 0.
    """
    v = (value or "").strip().replace(",", "").replace("$", "").replace("£", "").replace("€", "")
    neg = v.startswith("(") and v.endswith(")")
    try:
        n = float(v.strip("()")) if v else 0.0
    except ValueError:
        return 0.0
    return -n if neg else n


def parse(text: str) -> tuple[list[dict[str, Any]], int]:
    """(AI charges, lines read)."""
    if len(text.encode()) > MAX_BYTES:
        raise ImportError_("The file is over 20 MB. Export a shorter period, or split it.")
    body = text.lstrip("﻿").lstrip()
    first = body.split("\n", 1)[0]
    try:
        dialect = csv.Sniffer().sniff(first, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(body), dialect=dialect)
    fields = {_key(f) for f in reader.fieldnames or []}
    if not fields & set(DATE):
        raise ImportError_("Couldn't find a date column. Name it date or transaction date.")
    if not fields & set(MERCHANT):
        raise ImportError_("Couldn't find a merchant column. Name it merchant or description.")
    if not fields & set(AMOUNT):
        raise ImportError_("Couldn't find an amount column. Name it amount.")
    out: list[dict[str, Any]] = []
    seen: Counter[str] = Counter()
    n = 0
    for raw in reader:
        row = {_key(k): (v or "") for k, v in raw.items() if k is not None}
        when = _pick(row, DATE)
        if not when:
            continue
        n += 1
        merchant = _pick(row, MERCHANT)
        detail = " ".join(row.get(k, "") for k in DETAIL if row.get(k) and row.get(k) != merchant)
        who = _pick(row, EMAIL)
        name = _pick(row, NAME)
        if not who and _EMAIL.match(name):
            who, name = name, ""
        day = _day(when)
        amount = _num(_pick(row, AMOUNT))
        ref = _pick(row, ID)
        if not ref:
            # The same file imported again gives the same ids; identical lines stay apart.
            basis = "|".join((day, merchant, f"{amount:.2f}", who or name))
            seen[basis] += 1
            ref = "csv-" + hashlib.sha1(f"{basis}|{seen[basis]}".encode()).hexdigest()[:20]
        paid = _pick(row, REIMBURSABLE).lower()
        c = charge(
            external_id=ref,
            day=day,
            merchant=merchant,
            description=detail,
            amount=amount,
            currency=_pick(row, CURRENCY) or "USD",
            employee=who or name,
            employee_name=name,
            paid_with="expense"
            if paid in ("yes", "true", "y", "1")
            else "card"
            if paid in ("no", "false", "n", "0")
            else "",
            report=_pick(row, REPORT),
        )
        if c:
            out.append(c)
    # Statements that show purchases as negative numbers
    if out and sum(1 for c in out if c["amount"] < 0) > len(out) / 2:
        for c in out:
            c["amount"] = -c["amount"]
    return out, n
