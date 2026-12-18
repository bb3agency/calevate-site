"""Issuing a month's invoice: one consecutive serial series per financial year (D-1131).

**The rule.** Rule 46(b) (tax invoice) and Rule 49(b) (bill of supply) of the CGST Rules
2017 both want "a consecutive serial number not exceeding sixteen characters, in one or
multiple series, containing alphabets or numerals or special characters - hyphen or dash
and slash ... unique for a financial year" (taxinformation.cbic.gov.in, rules/cgst_rules/
active/chapter6/rule46_v1.00.html and rule49_v1.00.html, read 18 Dec 2026). Neither binds
an unregistered supplier, but the same series serves both states, so a registration needs
no renumbering.

**The series.** ONE platform-wide series: WHYB Voice is the one supplier on every invoice,
so the series belongs to it, not to a client. `WHV/26-27/000123` — the prefix, the IST
financial year (1 April to 31 March) of the ISSUE date, and a six-digit serial: exactly
sixteen characters. Every number before the series carries no '/' (`WHV` + digits and
lower-case base-36), so no new number can equal an old one.

**Gap-free under concurrency.** The serial comes from `invoice_serial_counters`, bumped by
one upsert in the SAME transaction that inserts the issued invoice. The upsert holds the
financial year's row lock until that transaction ends, so concurrent issuers queue on it;
a rollback undoes the bump, so a failed issue leaves no gap. A Postgres SEQUENCE is not
used because `nextval` survives rollback (a gap), and `MAX(serial_no) + 1` over
`issued_invoices` is not used because that table is tenant-isolated and MAX would see one
client's rows. A new financial year needs no reset: its first upsert creates its row at 1.

**Cut-over.** Months before `SERIES_START_MONTH` are never issued here: their statements
keep the `WHV{YYMM}{suffix}` number they were shown with (`invoice.legacy_invoice_number`).
From that month on, a month gets its number when it is issued, after it closes.

**What is issued, and when.** A closed month with at least one charge, once
`invoice_issue_delay_days` have passed since it ended (`apps/workers/invoices.py`, daily).
A month with nothing billed gets no document. A registered deployment issues nothing
while a Rule 46 particular is missing (`issue_blockers`), and the worker alarms instead.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7

from .gst import supplier_identity
from .invoice import SERIES_START_MONTH, build_invoice, read_issued
from .plans import IST, ist_month_window

#: The series prefix. `WHV` is also how every pre-series number begins; the slashes are
#: what keep the two sets apart.
SERIES_PREFIX: Final = "WHV"

#: Rule 46(b) / 49(b): at most sixteen characters.
MAX_INVOICE_NUMBER_CHARS: Final = 16
SERIAL_DIGITS: Final = 6
MAX_SERIAL: Final = 10**SERIAL_DIGITS - 1

#: Rule 46(b) / 49(b): letters, digits, '-' and '/', and nothing else.
INVOICE_NUMBER_RE: Final = re.compile(r"^[A-Za-z0-9/-]{1,16}$")

#: Rule 46(e): a tax invoice to an UNREGISTERED recipient must carry their name and address
#: once the taxable value is fifty thousand rupees or more (rule46_v1.00.html, 18 Dec 2026).
#: Statutory, so a constant beside its citation rather than a console setting.
UNREGISTERED_RECIPIENT_ADDRESS_FROM_INR: Final = Decimal("50000")

IssueOutcome = Literal["issued", "already_issued", "before_series", "nothing_billed", "blocked"]

_ALLOCATE = """
INSERT INTO invoice_serial_counters (financial_year, last_serial, updated_at)
VALUES (:fy, 1, now())
ON CONFLICT (financial_year) DO UPDATE
    SET last_serial = invoice_serial_counters.last_serial + 1, updated_at = now()
RETURNING last_serial
"""

_INSERT_ISSUED = """
INSERT INTO issued_invoices (id, tenant_id, month, financial_year, serial_no, invoice_number,
                             document_type, issued_at, document)
VALUES (:id, :tid, :month, :fy, :serial, :number, :doc_type, :issued_at,
        CAST(:document AS jsonb))
"""


def financial_year(at: datetime) -> str:
    """The Indian financial year an instant falls in, on the IST calendar: `"26-27"` for
    1 April 2026 00:00 IST to 31 March 2027 23:59:59 IST. A UTC boundary would file the
    first five and a half hours of 1 April under the year that closed."""
    local = at.astimezone(IST)
    start = local.year if local.month >= 4 else local.year - 1
    return f"{start % 100:02d}-{(start + 1) % 100:02d}"


def format_invoice_number(fy: str, serial: int) -> str:
    """`WHV/26-27/000123`. Refuses anything the rule would not accept."""
    if not 1 <= serial <= MAX_SERIAL:
        raise ValueError(f"serial {serial} is outside 1..{MAX_SERIAL}")
    number = f"{SERIES_PREFIX}/{fy}/{serial:0{SERIAL_DIGITS}d}"
    if len(number) > MAX_INVOICE_NUMBER_CHARS or not INVOICE_NUMBER_RE.match(number):
        raise ValueError("an invoice number must be at most 16 letters, digits, '-' or '/'")
    return number


def issue_due_at(month: str, *, delay_days: int) -> datetime:
    """When a month's invoice may be issued: `delay_days` after the month's IST end."""
    return ist_month_window(month)[1] + timedelta(days=delay_days)


def issue_blockers(invoice: dict[str, Any]) -> tuple[str, ...]:
    """Why this document may not be issued as it stands. Empty when it may.

    Only a TAX invoice has prescribed particulars. A registered deployment missing any
    of its own (Rule 46(a), (g)) is refused rather than printed without them; so is one
    whose recipient's address Rule 46(d)-(e) requires, because no address is held for a
    client. The words are operator-facing (alarm detail), never shown to a client.
    """
    if invoice["document_type"] != "tax_invoice":
        return ()
    blockers = list(supplier_identity(get_settings()).tax_invoice_blockers)
    recipient_registered = invoice["organization"]["gstin"] is not None
    if recipient_registered:
        blockers.append("recipient address (Rule 46(d)): no address is held for the client")
    elif Decimal(str(invoice["subtotal_inr"])) >= UNREGISTERED_RECIPIENT_ADDRESS_FROM_INR:
        blockers.append("recipient address (Rule 46(e)): taxable value is ₹50,000 or more")
    return tuple(blockers)


def _jsonable(value: Any) -> Any:
    """Decimals as exact strings (hard rule 7) — never a JSON float."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    return value


async def issue_invoice(
    session: AsyncSession, *, tenant_id: UUID, month: str, now: datetime
) -> tuple[IssueOutcome, tuple[str, ...]]:
    """Issue one client's invoice for one closed IST month, at most once.

    Runs inside the caller's tenant-scoped transaction and does not commit: the serial and
    the document land together or not at all. Returns the outcome and, when `blocked`,
    the reasons.
    """
    if month < SERIES_START_MONTH:
        return "before_series", ()
    # Serialise issuers of THIS client-month first, then (inside `_ALLOCATE`) of the
    # financial year — always in that order, so two issuers cannot deadlock.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"issued_invoice:{tenant_id}:{month}"},
    )
    if await read_issued(session, tenant_id=tenant_id, month=month) is not None:
        return "already_issued", ()

    invoice = await build_invoice(session, tenant_id=tenant_id, month=month)
    if not invoice["line_items"]:
        return "nothing_billed", ()
    blockers = issue_blockers(invoice)
    if blockers:
        return "blocked", blockers

    fy = financial_year(now)
    serial = int((await session.execute(text(_ALLOCATE), {"fy": fy})).scalar_one())
    number = format_invoice_number(fy, serial)
    issued_at = now.isoformat()
    document = _jsonable(
        {**invoice, "invoice_number": number, "issued_at": issued_at, "generated_at": issued_at}
    )
    await session.execute(
        text(_INSERT_ISSUED),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "month": month,
            "fy": fy,
            "serial": serial,
            "number": number,
            "doc_type": invoice["document_type"],
            "issued_at": now,
            "document": json.dumps(document),
        },
    )
    return "issued", ()


__all__ = [
    "INVOICE_NUMBER_RE",
    "MAX_INVOICE_NUMBER_CHARS",
    "SERIES_PREFIX",
    "SERIES_START_MONTH",
    "IssueOutcome",
    "financial_year",
    "format_invoice_number",
    "issue_blockers",
    "issue_due_at",
    "issue_invoice",
    "read_issued",
]
