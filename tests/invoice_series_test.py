"""Issued invoices: one consecutive serial series per financial year (D-1131).

Rule 46(b) and Rule 49(b) of the CGST Rules 2017: "a consecutive serial number not
exceeding sixteen characters ... unique for a financial year" (taxinformation.cbic.gov.in,
read 18 Dec 2026). What these tests hold:

1. concurrent issues get consecutive serials, no gap and no duplicate;
2. a rolled-back issue gives its number back;
3. the financial year turns over on 1 April IST and restarts its own count;
4. every number is at most sixteen letters, digits, '-' or '/', and cannot equal an old one;
5. a month before the series keeps its old number and is never issued;
6. an issued document never changes afterwards, and the table refuses edits;
7. unregistered issues an "invoice" with no GST; registered issues a "tax invoice" with the
   Rule 46 particulars, and refuses (with an alarm) when the supplier address is missing.

Run: uv run pytest -q tests/invoice_series_test.py
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from apps.api.billing import invoice as invoice_module
from apps.api.billing import invoice_series
from apps.api.billing.invoice import build_invoice, legacy_invoice_number
from apps.api.billing.invoice_series import (
    INVOICE_NUMBER_RE,
    financial_year,
    format_invoice_number,
    issue_invoice,
)
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.workers import invoices as invoices_worker
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tests.conftest import create_org_with_receptionist

pytestmark = [pytest.mark.rls]

#: A closed month every test issues. The series is opened from 2000 for these tests, so a
#: real closed month can be issued without waiting for the production start month.
MONTH = "2026-11"
#: Inside FY 26-27 (IST), after MONTH has closed.
NOW = datetime(2026, 12, 5, 6, 0, tzinfo=UTC)

SUPPLIER_GSTIN = "36AABCC1234D1Z5"


@pytest.fixture(autouse=True)
def _series_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(invoice_module, "SERIES_START_MONTH", "2000-01")
    monkeypatch.setattr(invoice_series, "SERIES_START_MONTH", "2000-01")
    monkeypatch.setattr(invoices_worker, "SERIES_START_MONTH", "2000-01")


@pytest.fixture
def registered(monkeypatch: pytest.MonkeyPatch) -> Any:
    def _configure(*, address: str | None = "Plot 42, Madhapur, Hyderabad 500081") -> None:
        monkeypatch.setenv("GST_SUPPLIER_LEGAL_NAME", "WHYB Voice")
        if address is None:
            monkeypatch.delenv("GST_SUPPLIER_ADDRESS", raising=False)
        else:
            monkeypatch.setenv("GST_SUPPLIER_ADDRESS", address)
        monkeypatch.setenv("GST_SUPPLIER_GSTIN", SUPPLIER_GSTIN)
        monkeypatch.setenv("GST_SUPPLY_SAC", "998315")
        get_settings.cache_clear()

    yield _configure
    get_settings.cache_clear()


async def _billed_tenant(fee: str = "999.00") -> uuid.UUID:
    """A client whose plan bills a fee in every month, so MONTH has a line to issue."""
    created = await create_org_with_receptionist(
        name="Sri Traders",
        slug=f"ser-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email="accounts@sritraders.example",
        language="te-IN",
        created_by=None,
    )
    tenant_id = uuid.UUID(str(created["id"]))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO plans (id, tenant_id, monthly_fee, concurrency_ceiling, "
                "created_at, updated_at) VALUES (:i, :t, :fee, 10, now(), now())"
            ),
            {"i": uuid7(), "t": tenant_id, "fee": Decimal(fee)},
        )
    return tenant_id


async def _issue(tenant_id: uuid.UUID, *, month: str = MONTH, now: datetime = NOW) -> Any:
    async with tenant_session(tenant_id) as session:
        return await issue_invoice(session, tenant_id=tenant_id, month=month, now=now)


async def _issued_row(tenant_id: uuid.UUID, month: str = MONTH) -> Any:
    async with tenant_session(tenant_id) as session:
        return (
            await session.execute(
                text(
                    "SELECT financial_year, serial_no, invoice_number, document_type, document "
                    "FROM issued_invoices WHERE tenant_id = :t AND month = :m"
                ),
                {"t": tenant_id, "m": month},
            )
        ).one()


async def _last_serial(fy: str) -> int:
    async with untenanted_session() as session:
        value = (
            await session.execute(
                text("SELECT last_serial FROM invoice_serial_counters WHERE financial_year = :f"),
                {"f": fy},
            )
        ).scalar()
    return int(value or 0)


# ----------------------------------------------------------- 1-2: consecutive, gap-free


async def test_concurrent_issues_get_consecutive_serials_with_no_gap_or_duplicate() -> None:
    tenants = [await _billed_tenant() for _ in range(6)]
    before = await _last_serial("26-27")

    outcomes = await asyncio.gather(*(_issue(t) for t in tenants))

    assert [outcome for outcome, _ in outcomes] == ["issued"] * len(tenants)
    serials = sorted([(await _issued_row(t)).serial_no for t in tenants])
    assert serials == list(range(before + 1, before + 1 + len(tenants)))
    assert await _last_serial("26-27") == before + len(tenants)


async def test_issuing_the_same_month_twice_issues_once() -> None:
    tenant = await _billed_tenant()
    results = await asyncio.gather(_issue(tenant), _issue(tenant))
    assert sorted(outcome for outcome, _ in results) == ["already_issued", "issued"]


async def test_a_rolled_back_issue_gives_its_serial_back() -> None:
    first, second = await _billed_tenant(), await _billed_tenant()
    before = await _last_serial("26-27")

    class AbortError(Exception):
        pass

    with pytest.raises(AbortError):
        async with tenant_session(first) as session:
            outcome, _ = await issue_invoice(session, tenant_id=first, month=MONTH, now=NOW)
            assert outcome == "issued"
            raise AbortError

    assert await _last_serial("26-27") == before
    await _issue(second)
    assert (await _issued_row(second)).serial_no == before + 1


# ------------------------------------------------------------------- 3: financial year


def test_the_financial_year_turns_on_1_april_ist_not_utc() -> None:
    # 23:59:59 IST on 31 March 2027 is 18:29:59 UTC; 00:00 IST on 1 April is 18:30 UTC.
    assert financial_year(datetime(2027, 3, 31, 18, 29, 59, tzinfo=UTC)) == "26-27"
    assert financial_year(datetime(2027, 3, 31, 18, 30, 0, tzinfo=UTC)) == "27-28"
    assert financial_year(datetime(2027, 1, 1, tzinfo=UTC)) == "26-27"
    assert financial_year(datetime(2099, 12, 1, tzinfo=UTC)) == "99-00"


async def test_a_new_financial_year_counts_on_its_own() -> None:
    old_year, new_year = await _billed_tenant(), await _billed_tenant()
    late_march = datetime(2027, 3, 31, 18, 0, tzinfo=UTC)
    first_april = datetime(2027, 3, 31, 18, 30, tzinfo=UTC)
    before_new = await _last_serial("27-28")

    await _issue(old_year, now=late_march)
    await _issue(new_year, now=first_april)

    old_row, new_row = await _issued_row(old_year), await _issued_row(new_year)
    assert old_row.financial_year == "26-27"
    assert new_row.financial_year == "27-28"
    assert new_row.serial_no == before_new + 1
    assert new_row.invoice_number == f"WHV/27-28/{before_new + 1:06d}"


# ------------------------------------------------------------- 4: length and charset


def test_every_number_fits_the_rule() -> None:
    for serial in (1, 42, 999_999):
        number = format_invoice_number("26-27", serial)
        assert len(number) <= 16
        assert INVOICE_NUMBER_RE.match(number)
    assert format_invoice_number("26-27", 123) == "WHV/26-27/000123"
    with pytest.raises(ValueError):
        format_invoice_number("26-27", 1_000_000)
    with pytest.raises(ValueError):
        format_invoice_number("26-27", 0)


def test_a_new_number_cannot_equal_an_old_one() -> None:
    old = legacy_invoice_number(uuid.uuid4(), "2026-08")
    assert len(old) == 16 and old.isalnum()
    assert "/" in format_invoice_number("26-27", 1) and "/" not in old


async def test_the_database_refuses_a_number_the_rule_would_not() -> None:
    tenant = await _billed_tenant()
    with pytest.raises(DBAPIError):
        async with tenant_session(tenant) as session:
            await session.execute(
                text(
                    "INSERT INTO issued_invoices (id, tenant_id, month, financial_year, "
                    "serial_no, invoice_number, document_type, issued_at, document) VALUES "
                    "(:i, :t, '2026-10', '26-27', 999999, 'WHV 26 27 #1', 'invoice', now(), "
                    "'{}'::jsonb)"
                ),
                {"i": uuid7(), "t": tenant},
            )


# ------------------------------------------------------------------ 5: old numbers kept


async def test_a_month_before_the_series_keeps_its_number_and_is_not_issued(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(invoice_module, "SERIES_START_MONTH", "2027-01")
    monkeypatch.setattr(invoice_series, "SERIES_START_MONTH", "2027-01")
    tenant = await _billed_tenant()

    outcome, _ = await _issue(tenant)
    async with tenant_session(tenant) as session:
        shown = await build_invoice(session, tenant_id=tenant, month=MONTH)

    assert outcome == "before_series"
    assert shown["invoice_number"] == legacy_invoice_number(tenant, MONTH)
    assert shown["issued_at"] is None


async def test_an_unissued_month_from_the_series_has_no_number_yet() -> None:
    tenant = await _billed_tenant()
    async with tenant_session(tenant) as session:
        shown = await build_invoice(session, tenant_id=tenant, month=MONTH)
    assert shown["invoice_number"] is None
    assert shown["issued_at"] is None


async def test_a_month_with_nothing_billed_takes_no_number() -> None:
    created = await create_org_with_receptionist(
        name="Quiet Co",
        slug=f"ser-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant = uuid.UUID(str(created["id"]))
    before = await _last_serial("26-27")
    outcome, _ = await _issue(tenant)
    assert outcome == "nothing_billed"
    assert await _last_serial("26-27") == before


# ------------------------------------------------------ 6: an issued document is frozen


async def test_an_issued_document_does_not_change_when_settings_do(registered: Any) -> None:
    tenant = await _billed_tenant()
    await _issue(tenant)
    async with tenant_session(tenant) as session:
        issued = await build_invoice(session, tenant_id=tenant, month=MONTH)

    registered()  # a GSTIN entered after the month was issued
    async with tenant_session(tenant) as session:
        later = await build_invoice(session, tenant_id=tenant, month=MONTH)

    assert later == issued
    assert later["document_type"] == "invoice"
    assert later["issued_at"] == NOW.isoformat()
    assert later["invoice_number"].startswith("WHV/26-27/")


async def test_the_issued_table_and_the_counter_refuse_edits() -> None:
    tenant = await _billed_tenant()
    await _issue(tenant)
    with pytest.raises(DBAPIError):
        async with tenant_session(tenant) as session:
            await session.execute(
                text("UPDATE issued_invoices SET serial_no = serial_no + 100 WHERE tenant_id = :t"),
                {"t": tenant},
            )
    with pytest.raises(DBAPIError):
        async with untenanted_session() as session:
            await session.execute(
                text(
                    "UPDATE invoice_serial_counters SET last_serial = last_serial - 1 "
                    "WHERE financial_year = '26-27'"
                )
            )
    with pytest.raises(DBAPIError):
        async with untenanted_session() as session:
            await session.execute(
                text("DELETE FROM invoice_serial_counters WHERE financial_year = '26-27'")
            )


async def test_another_client_cannot_see_an_issued_invoice() -> None:
    mine, theirs = await _billed_tenant(), await _billed_tenant()
    await _issue(mine)
    async with tenant_session(theirs) as session:
        seen = (
            await session.execute(
                text("SELECT count(*) FROM issued_invoices WHERE tenant_id = :t"), {"t": mine}
            )
        ).scalar_one()
    assert seen == 0


# --------------------------------------------- 7: what the document is, by registration


async def test_unregistered_issues_an_invoice_with_no_gst() -> None:
    tenant = await _billed_tenant()
    await _issue(tenant)
    document = (await _issued_row(tenant)).document

    assert document["document_type"] == "invoice"
    assert document["supplier"]["gstin"] is None
    assert document["tax_components"] == []
    assert document["gst_inr"] == "0.00"
    assert document["total_inr"] == document["subtotal_inr"]
    assert "bill of supply" not in document["tax_note"].lower()


async def test_registered_issues_a_tax_invoice_with_the_rule_46_particulars(
    registered: Any,
) -> None:
    registered()
    tenant = await _billed_tenant()
    outcome, blockers = await _issue(tenant)
    assert (outcome, blockers) == ("issued", ())
    row = await _issued_row(tenant)
    document = row.document

    assert row.document_type == document["document_type"] == "tax_invoice"
    supplier = document["supplier"]
    assert supplier["legal_name"] == "WHYB Voice"  # 46(a)
    assert supplier["address"]  # 46(a)
    assert supplier["gstin"] == SUPPLIER_GSTIN  # 46(a)
    assert document["invoice_number"] == row.invoice_number  # 46(b)
    assert document["issued_at"] == NOW.isoformat()  # 46(c)
    assert document["organization"]["name"]  # 46(d)-(f) recipient
    assert {item["sac"] for item in document["line_items"]} == {"998315"}  # 46(g)
    assert all(item["description"] for item in document["line_items"])  # 46(h)
    assert document["subtotal_inr"] == "999.00"  # 46(k)
    assert [(c["label"], c["rate_pct"]) for c in document["tax_components"]] == [
        ("CGST", "9"),
        ("SGST", "9"),
    ]  # 46(l)-(m)
    assert document["place_of_supply"]["state_name"] == "Telangana"  # 46(n)
    assert document["tax_note"] is None


async def test_registered_without_an_address_refuses_to_issue_and_alarms(
    registered: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    registered(address=None)
    tenant = await _billed_tenant()
    before = await _last_serial("26-27")
    raised: list[tuple[str, str]] = []
    monkeypatch.setattr(
        invoices_worker, "alert", lambda stage, code, **_: raised.append((stage, code))
    )

    counts = await invoices_worker.issue_tenant(tenant, opened=MONTH, now=NOW, delay_days=1)

    assert counts == {"issued": 0, "blocked": 1}
    assert raised == [("WORKER_TERMINAL", "invoice_issue_blocked")]
    assert await _last_serial("26-27") == before
    async with tenant_session(tenant) as session:
        none = (
            await session.execute(
                text("SELECT count(*) FROM issued_invoices WHERE tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
    assert none == 0


async def test_a_large_tax_invoice_to_an_unregistered_client_needs_their_address(
    registered: Any,
) -> None:
    """Rule 46(e): fifty thousand rupees or more needs the recipient's address, which is
    not held — so it is refused rather than issued without it."""
    registered()
    tenant = await _billed_tenant(fee="50000.00")
    outcome, blockers = await _issue(tenant)
    assert outcome == "blocked"
    assert any("46(e)" in reason for reason in blockers)


# ----------------------------------------------------------------------- the worker


def test_a_month_is_due_only_after_it_closes_and_the_delay_passes() -> None:
    # MONTH ends at 2026-11-30T18:30Z (1 Dec 00:00 IST); one day later is 1 Dec 18:30Z.
    just_before = datetime(2026, 12, 1, 18, 29, tzinfo=UTC)
    just_after = datetime(2026, 12, 1, 18, 30, tzinfo=UTC)
    assert invoices_worker.months_due(opened=MONTH, now=just_before, delay_days=1) == []
    assert invoices_worker.months_due(opened=MONTH, now=just_after, delay_days=1) == [MONTH]
    assert invoices_worker.months_due(opened="2026-09", now=just_after, delay_days=1) == [
        "2026-09",
        "2026-10",
        "2026-11",
    ]


async def test_the_worker_issues_a_due_month_once() -> None:
    tenant = await _billed_tenant()
    first = await invoices_worker.issue_tenant(tenant, opened=MONTH, now=NOW, delay_days=1)
    again = await invoices_worker.issue_tenant(tenant, opened=MONTH, now=NOW, delay_days=1)
    assert first == {"issued": 1, "blocked": 0}
    assert again == {"issued": 0, "blocked": 0}
