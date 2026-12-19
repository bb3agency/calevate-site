"""An amount from another company is held with its currency, and judged only once that is known
(D-1138): `core/vendor_money`, `engine/plivo_units`, the guard that keeps every read that way, and
the proof that no client charge or recorded cost can be reached by a figure whose unit is not."""

from __future__ import annotations

import ast
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from apps.api.billing.cost_attestations import AttestedCost
from apps.api.core import fx
from apps.api.core.settings import get_settings
from apps.api.core.vendor_money import (
    VendorAmount,
    looks_like,
    stated_currency,
    vendor_amount,
)
from apps.api.db.session import tenant_session
from apps.api.engine.carriers import CarrierCharge
from apps.api.engine.plivo_units import confirmed_currency, likely_currency, plivo_inr_per_usd
from apps.workers import number_rental
from scripts import check_vendor_amounts as guard
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

ROOT = Path(__file__).resolve().parent.parent
RUPEES = VendorAmount(Decimal("10"), "INR")
DOLLARS = VendorAmount(Decimal("12.5"), "USD")
UNKNOWN = VendorAmount(Decimal("12.5"), None)


# --- the value ------------------------------------------------------------------------------


@pytest.mark.parametrize("other", [RUPEES, UNKNOWN, Decimal("10"), 10])
def test_two_amounts_are_never_added_or_compared_as_stated(other: Any) -> None:
    for act in (lambda: DOLLARS + other, lambda: other > DOLLARS, lambda: sum([DOLLARS, other])):
        with pytest.raises(TypeError):
            act()
    assert other != DOLLARS


def test_rupees_come_only_from_a_known_currency_and_a_stated_rate() -> None:
    assert DOLLARS.in_rupees(Decimal("80")) == Decimal("1000")
    assert DOLLARS.in_rupees(None) is None
    assert RUPEES.in_rupees(None) == RUPEES.in_rupees(Decimal("80")) == Decimal("10")
    assert UNKNOWN.in_rupees(Decimal("80")) is None
    assert VendorAmount(Decimal("0.000"), None).in_rupees(None) == 0


def test_only_a_plain_figure_is_an_amount() -> None:
    assert vendor_amount(" 12.50 ", currency="USD") == VendorAmount(Decimal("12.50"), "USD")
    assert vendor_amount(0.1, currency=None) == VendorAmount(Decimal("0.1"), None)
    for not_one in (None, "", "lots", "-1", "NaN", "Infinity", True, {}):
        assert vendor_amount(not_one, currency="USD") is None


def test_a_currency_is_read_only_where_the_answer_names_one_we_know() -> None:
    assert [stated_currency(raw) for raw in ("inr", " USD ", "EUR", "", None, 1)] == [
        "INR",
        "USD",
        None,
        None,
        None,
        None,
    ]


def test_a_figure_an_eightieth_of_what_we_expect_looks_like_dollars() -> None:
    rate = Decimal("80")
    assert looks_like(Decimal("0.0047"), Decimal("0.376"), rate) == "USD"
    assert looks_like(Decimal("0.38"), Decimal("0.376"), rate) == "INR"
    assert looks_like(Decimal("0.05"), Decimal("0.376"), rate) is None
    assert looks_like(Decimal("0"), Decimal("0.376"), rate) is None
    assert looks_like(Decimal("1"), Decimal("0"), rate) is None


def test_plivos_units_are_what_an_operator_confirmed_and_start_as_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = get_settings()
    fields = {
        "balance": "plivo_balance_currency",
        "charge": "plivo_charge_currency",
        "price_list": "plivo_price_list_currency",
        "rent": "plivo_rent_currency",
    }
    for field in (*fields.values(), "plivo_inr_per_usd"):
        assert type(cfg).model_fields[field].default is None, "a unit is data, never a default"
        monkeypatch.setattr(cfg, field, None)
    for figure, field in fields.items():
        monkeypatch.setattr(cfg, field, "USD")
        assert {f: confirmed_currency(f) for f in fields} == {  # type: ignore[arg-type]
            f: "USD" if f == figure else None for f in fields
        }, "one figure being dollars proves nothing about the others"
        monkeypatch.setattr(cfg, field, None)
    # With Plivo's own rate not recorded, the hint uses ours; nothing converts at it.
    monkeypatch.setattr(cfg, "usd_inr_rate_override", True)
    monkeypatch.setattr(cfg, "usd_inr_rate", Decimal("95"))
    assert plivo_inr_per_usd() is None
    assert likely_currency(Decimal("0.0047"), Decimal("0.376")) == "USD"


def test_plivos_rate_never_becomes_ours(monkeypatch: pytest.MonkeyPatch) -> None:
    before = fx.usd_inr_rate_now().rate
    monkeypatch.setattr(get_settings(), "plivo_inr_per_usd", Decimal("2"))
    assert fx.usd_inr_rate_now().rate == before


# --- client money ---------------------------------------------------------------------------

#: Where a raw vendor figure may be held. None of these writes a cost, a charge or a price.
MAY_HOLD_ONE = {
    "apps/api/core/vendor_money.py",
    "apps/api/engine/carriers.py",
    "apps/api/engine/plivo_reads.py",
    "apps/api/engine/plivo_units.py",
    "apps/api/ops/carrier_balance.py",
    "apps/workers/carrier_balance.py",
    "apps/workers/carrier_charges.py",
    "apps/workers/plivo_reads.py",
    # It names the job's module to settle a call and passes the charge on unread.
    "apps/workers/voice_calls.py",
    "apps/workers/settings.py",
}
HOLDERS = {
    "VendorAmount",
    "vendor_amount",
    "CarrierCharge",
    "ChargedFacts",
    "carrier_charges",
    "plivo_units",
    "plivo_inr_per_usd",
}
MONEY_TABLES = (
    "usage_events",
    "credit_ledger",
    "one_time_charges",
    "invoices",
    "unit_cost_paid",
    "client_inr_per_month",
)


def _imports(tree: ast.AST) -> Iterator[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            yield from (node.module or "").split(".")
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            yield from (part for alias in node.names for part in alias.name.split("."))


def test_no_module_that_prices_charges_or_records_a_cost_holds_a_raw_vendor_amount() -> None:
    holding = {
        path.relative_to(ROOT).as_posix()
        for root in ("apps/api", "apps/workers")
        for path in (ROOT / root).rglob("*.py")
        if not path.name.endswith("_test.py")
        and HOLDERS & set(_imports(ast.parse(path.read_text(encoding="utf-8"))))
    }
    assert holding <= MAY_HOLD_ONE, "a raw vendor figure reached a module that may not hold one"
    for file in MAY_HOLD_ONE:
        tree = ast.parse((ROOT / file).read_text(encoding="utf-8"))
        written = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and ("INSERT INTO" in node.value or node.value.lstrip().startswith("UPDATE"))
        ]
        assert not [s for s in written if any(table in s for table in MONEY_TABLES)], file


@pytest.mark.parametrize(("attested", "recorded"), [(None, []), ("200", [Decimal("200")])])
async def test_a_plivo_numbers_stated_rent_is_never_its_recorded_cost(
    monkeypatch: pytest.MonkeyPatch, attested: str | None, recorded: list[Decimal]
) -> None:
    """Plivo says 2.5 for a number; its cost is the rupee rent an operator attested, or nothing."""
    org = await create_org_with_receptionist(
        name="Rent Stores",
        slug=f"rent-{uuid.uuid4().hex[:8]}",
        vertical_template="retail",
        billing_email=None,
        created_by=None,
    )
    tenant_id = UUID(str(org["id"]))

    async def directory() -> list[UUID]:
        return [tenant_id]

    async def bought(_tenant: UUID) -> list[Any]:
        return [(uuid.uuid4(), "pipecat", Decimal("2.5"), "pipecat:plivo:918040000001")]

    async def rent(_session: Any, *, subject: Any, at: datetime) -> AttestedCost | None:
        now = datetime.now(UTC)
        if attested is None:
            return None
        return AttestedCost(subject, Decimal(attested), now, now, "ops", "invoice")

    monkeypatch.setattr(number_rental, "_directory", directory)
    monkeypatch.setattr(number_rental, "_tenant_bought", bought)
    monkeypatch.setattr(number_rental, "attested_cost", rent)
    await number_rental.meter_number_rentals({"job_try": 3})
    async with tenant_session(tenant_id) as session:
        costs = await session.scalars(
            text("SELECT unit_cost_paid FROM usage_events WHERE unit_type = 'number_rental'")
        )
        assert [Decimal(c) for c in costs] == recorded


def test_a_charge_offers_no_total_across_two_currencies() -> None:
    charge = CarrierCharge(amount=RUPEES, streams=DOLLARS)
    with pytest.raises(TypeError):
        charge.amount + charge.streams  # type: ignore[operator]


# --- the guard ------------------------------------------------------------------------------


def _refused(source: str, file: str = "apps/workers/new_vendor.py") -> list[str]:
    said, _ = guard.failures(iter([(file, source)]), {})
    return said


def test_the_tree_names_every_currency(capsys: pytest.CaptureFixture[str]) -> None:
    assert guard.main() == 0
    assert "VENDOR AMOUNTS: OK" in capsys.readouterr().out


@pytest.mark.parametrize(
    "source",
    [
        'x = Decimal(body["billed_amount"])',
        'x = Decimal(str(body.get("TotalCost")))',
        'x = body.pop("cash_credits", None)',
        'x = row.get("monthly_rental_rate")',
        'x = vendor_amount(body.get("price"))',
        'x = vendor_amount(body.get("price"), currency=None)',
    ],
)
def test_a_vendor_amount_read_without_its_currency_fails(source: str) -> None:
    assert len(_refused(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        'x = vendor_amount(body.get("price"), currency="USD")',
        'x = vendor_amount(body["amount"], currency=confirmed_currency("charge"))',
        'x = paise_to_inr(entity.get("amount"))',
        'x = body["amount_inr"]',
        'x = body["sample_rate"]',
        'body["amount"] = 5',
        'x: Literal["prices"]',
        'log("the price moved")',
    ],
)
def test_a_named_amount_and_what_is_not_one_pass(source: str) -> None:
    assert _refused(source) == []


def test_a_field_reached_through_a_helper_is_seen_where_vendors_are_read() -> None:
    source = 'x = _at(voice, "local", "rate")'
    assert _refused(source) == []
    assert len(_refused(source, "apps/api/engine/new_carrier.py")) == 1


def test_an_accepted_read_is_counted_so_one_more_or_one_fewer_fails() -> None:
    accepted = {("a.py", "credits"): (1, "ours")}
    one = 'x = row["credits"]'
    assert guard.failures(iter([("a.py", one)]), accepted) == ([], 1)
    for source in ("x = 1", f"{one}\n{one}"):
        said, _ = guard.failures(iter([("a.py", source)]), accepted)
        assert len(said) == 1 and "accepted 1 time(s)" in said[0]


def test_a_failure_and_a_scan_that_finds_nothing_both_stop_the_build(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(guard, "ACCEPTED", {})
    monkeypatch.setattr(guard, "_sources", lambda: iter([("a.py", 'x = row["price"]')]))
    assert guard.main() == 1
    assert "a.py:1: `price`" in capsys.readouterr().out
    monkeypatch.setattr(guard, "_sources", lambda: iter([("a.py", "x = 1")]))
    assert guard.main() == 1
    assert "the scan is broken" in capsys.readouterr().out
