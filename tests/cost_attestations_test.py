"""The attested cost inputs (D-840): the gateway fee and a rented number's rent, and what they
reach — the cost floor and the number-rent meter."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from apps.api.billing.cost_attestations import (
    AttestedCost,
    attest_cost,
    attested_cost,
    attested_costs,
    parse_cost_value,
)
from apps.api.billing.engine_minutes import EngineMinutePrice
from apps.api.billing.floor_inputs import floor_inputs
from apps.api.billing.number_rental import record_engine_number_rental
from apps.api.billing.plans import ist_billing_month
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.main import app
from apps.api.ops import config_routes
from apps.api.ops.engine_minute_routes import _cost_row, _row, cost_confirmation
from apps.workers import number_rental
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tests.model_pricing_test import _purge_table
from tests.spend_attribution_test import _tenant
from whyb_shared.config import Settings

#: Every row this suite attests carries this note, so the cleanup removes only those.
_NOTE = "cost-attestations-test fixture"


@pytest.fixture(autouse=True)
async def _clean() -> AsyncIterator[None]:
    yield
    owner_url = Settings().alembic_database_url
    assert owner_url, "ALEMBIC_DATABASE_URL required: platform_cost_attestations is append-only"
    engine = create_async_engine(owner_url)
    try:
        async with engine.begin() as conn:
            await _purge_table(conn, "platform_cost_attestations", "source_note", [_NOTE])
    finally:
        await engine.dispose()


async def _admin() -> uuid.UUID:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Costs', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return admin_id


async def _attest(subject: str, value: str, *, at: datetime) -> None:
    actor = await _admin()
    async with untenanted_session() as session:
        await attest_cost(
            session,
            subject=subject,
            value=parse_cost_value(subject, value),
            effective_from=at,
            source_note=_NOTE,
            actor_id=actor,
        )


def _past() -> datetime:
    """An instant in 2001 no other run attests at."""
    return datetime(2001, 1, 1, tzinfo=UTC) + timedelta(
        microseconds=uuid.uuid4().int % 86_400_000_000
    )


def test_a_fee_is_typed_in_percent_and_refused_at_a_hundred() -> None:
    assert parse_cost_value("razorpay_topup_fee", "2.36") == Decimal("0.0236")
    assert parse_cost_value("bolna_number_month", "349.00") == Decimal("349.00")
    for subject, raw in (
        ("razorpay_topup_fee", "100"),
        ("razorpay_topup_fee", "-1"),
        ("bolna_number_month", "0"),
        ("bolna_number_month", "abc"),
    ):
        with pytest.raises(ProblemError) as caught:
            parse_cost_value(subject, raw)
        assert caught.value.code == "cost_attestation_invalid"
    with pytest.raises(ProblemError):
        parse_cost_value("vat", "1")


def test_sarvams_voice_is_rupees_per_thousand_characters() -> None:
    from apps.api.ops.engine_minute_routes import _cost_row

    assert parse_cost_value("sarvam_voice_inr_kchar", "3.00") == Decimal("3.00")
    with pytest.raises(ProblemError) as caught:
        parse_cost_value("sarvam_voice_inr_kchar", "0")
    assert "1,000 characters" in str(caught.value.detail)
    row = _cost_row("sarvam_voice_inr_kchar", None)
    assert (row.unit, row.value) == ("inr_per_kchar", None)
    assert "Sarvam" in row.label


async def test_a_second_figure_at_the_same_instant_is_refused() -> None:
    at = _past()
    await _attest("razorpay_topup_fee", "2", at=at)
    with pytest.raises(ProblemError) as caught:
        await _attest("razorpay_topup_fee", "3", at=at)
    assert caught.value.code == "cost_attestation_duplicate_instant"


async def test_the_route_attests_a_fee_behind_step_up_and_audits_it() -> None:
    admin_id = await _admin()
    token = f"dev:admin:{admin_id}"
    started = datetime.now(UTC)
    body = {
        "value": "2.36",
        "source_note": _NOTE,
        "effective_from": _past().isoformat(),
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        bare = await client.post(
            "/v1/ops/cost-attestations/razorpay_topup_fee",
            headers={"Authorization": f"Bearer {token}"},
            json=body,
        )
        wrong = await client.post(
            "/v1/ops/cost-attestations/razorpay_topup_fee",
            headers={
                "Authorization": f"Bearer {token}",
                "X-Confirm-Action": cost_confirmation("bolna_number_month"),
            },
            json=body,
        )
        done = await client.post(
            "/v1/ops/cost-attestations/razorpay_topup_fee",
            headers={
                "Authorization": f"Bearer {token}",
                "X-Confirm-Action": cost_confirmation("razorpay_topup_fee"),
            },
            json=body,
        )
        listed = await client.get(
            "/v1/ops/engine-minute-prices", headers={"Authorization": f"Bearer {token}"}
        )
    assert bare.status_code >= 400 and wrong.status_code >= 400
    assert done.status_code == 200, done.text
    assert done.json()["unit"] == "percent"
    assert done.json()["value"] == "2.36"
    costs = {row["subject"]: row for row in listed.json()["costs"]}
    assert costs["razorpay_topup_fee"]["value"] == "2.36"
    async with untenanted_session() as session:
        audited = (
            await session.execute(
                text(
                    "SELECT count(*) FROM audit_log WHERE action = 'platform.cost_attested' "
                    "AND object_id = 'razorpay_topup_fee' AND at >= :t"
                ),
                {"t": started},
            )
        ).scalar_one()
    assert audited == 1


async def test_the_floor_names_the_gateway_fee_until_it_is_attested_and_then_counts_it() -> None:
    async with untenanted_session() as session:
        before = await floor_inputs(session, engine="bolna", at=datetime.now(UTC))
    assert "razorpay_topup_fee" in before.unattested
    await _attest("razorpay_topup_fee", "2", at=_past())
    async with untenanted_session() as session:
        after = await floor_inputs(session, engine="bolna", at=datetime.now(UTC))
    assert after.gateway_fee == Decimal("0.02")
    assert after.unattested == ()


# --- the rent of a number rented at the engine ------------------------------------------------


async def _rented_number(tenant_id: uuid.UUID) -> uuid.UUID:
    number_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, provider, engine_number_ref, "
                "engine_owned, created_at, updated_at) VALUES (:id, :tid, :e164, 'bolna', "
                ":ref, true, now(), now())"
            ),
            {
                "id": number_id,
                "tid": tenant_id,
                "e164": f"+9180{uuid.uuid4().int % 10**8:08d}",
                "ref": f"{uuid.uuid4().int % 10**10}",
            },
        )
    return number_id


async def test_an_engine_rented_number_is_metered_at_the_attested_rent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A number the engine rented has no dollar quote, so its rent reaches `unit_cost_paid`
    only at the attested monthly figure, once per number per month."""
    tenant_id, _agent = await _tenant(monthly_fee=None)
    number_id = await _rented_number(tenant_id)
    alarms: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        number_rental, "alert", lambda _stage, code, **fields: alarms.append((code, fields))
    )

    await number_rental.meter_number_rentals({})
    mine = [code for code, fields in alarms if fields.get("number_id") == str(number_id)]
    assert mine == ["number_rental_price_missing"], "an unattested rent must alarm, not skip"

    await _attest("bolna_number_month", "349.00", at=_past())
    await number_rental.meter_number_rentals({})
    second = await number_rental.meter_number_rentals({})
    assert "'failed': 0" in second
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT unit_cost_paid, meta->>'source_inr' "
                    "FROM usage_events WHERE unit_type = 'number_rental' AND ref = :ref"
                ),
                {"ref": f"number_rental:{number_id}:{ist_billing_month(datetime.now(UTC))}"},
            )
        ).all()
    assert len(rows) == 1, "one row per number per month, however often the job runs"
    assert rows[0][0] == Decimal("349.0000")
    assert rows[0][1] == "349.000000"


async def test_the_rent_in_force_is_the_newest_attestation_before_now() -> None:
    first = _past()
    await _attest("bolna_number_month", "300", at=first)
    await _attest("bolna_number_month", "349", at=first + timedelta(microseconds=1))
    async with untenanted_session() as session:
        found = await attested_cost(
            session,
            subject="bolna_number_month",
            at=first + timedelta(microseconds=2),
        )
    assert found is not None and found.value == Decimal("349")


# --- the refusals and skips each reader owes --------------------------------------------------


async def test_a_reader_refuses_a_naive_instant() -> None:
    async with untenanted_session() as session:
        with pytest.raises(ValueError, match="timezone-aware"):
            await attested_costs(session, at=datetime(2026, 1, 1))


async def test_a_rent_too_small_for_the_ledger_column_is_refused_before_it_is_recorded() -> None:
    """₹0.000001 a month parses (six decimals) but stores as 0.0000 in `unit_cost_paid`."""
    actor = await _admin()
    async with untenanted_session() as session:
        with pytest.raises(ProblemError) as caught:
            await attest_cost(
                session,
                subject="bolna_number_month",
                value=parse_cost_value("bolna_number_month", "0.000001"),
                effective_from=_past(),
                source_note=_NOTE,
                actor_id=actor,
            )
    assert caught.value.code == "attested_price_not_meterable"


async def test_the_number_rent_meter_refuses_a_rent_that_is_not_a_price() -> None:
    async with untenanted_session() as session:
        with pytest.raises(ValueError, match="not a price"):
            await record_engine_number_rental(
                session,
                tenant_id=uuid.uuid4(),
                number_id=uuid.uuid4(),
                month=ist_billing_month(datetime.now(UTC)),
                inr_per_month=Decimal("0"),
                provider="bolna",
            )


async def test_a_rate_card_saved_with_every_floor_input_attested_raises_no_alarm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _attest("razorpay_topup_fee", "2", at=_past())
    async with untenanted_session() as session:
        inputs = await floor_inputs(session, engine="bolna", at=datetime.now(UTC))
    assert inputs.unattested == ()
    alarms: list[str] = []
    monkeypatch.setattr(config_routes, "alert", lambda _stage, code, **_: alarms.append(code))
    config_routes._log_margins((), own_model_prompt_tokens=None, inputs=inputs)
    assert alarms == []


@pytest.mark.parametrize(
    ("recorded", "fee", "minute"),
    [
        ("200", "200.00", "200"),
        ("1000", "1000.00", "1000"),
        ("2E+2", "200.00", "200"),
        ("0.0005", "0.0005", "0.0005"),
        ("200.000000", "200.00", "200.000000"),
        ("0.000500", "0.0005", "0.000500"),
        ("3.54", "3.54", "3.54"),
    ],
)
def test_a_recorded_figure_is_served_in_plain_digits(recorded: str, fee: str, minute: str) -> None:
    """Production showed the rent as "₹2E+2 a month" (19 Dec 2026)."""
    now = datetime.now(UTC)
    for subject in ("carrier_number_month", "pipecat_cloud_warm_usd_min", "bolna_number_month"):
        cost = AttestedCost(subject, Decimal(recorded), now, now, "ops", _NOTE)
        assert _cost_row(subject, cost).value == fee
    price = EngineMinutePrice("pipecat", "carrier", Decimal(recorded), now, now, "ops", _NOTE)
    assert _row("pipecat", "carrier", price).inr_per_min == minute


def test_no_screen_is_sent_a_normalized_decimal_through_str() -> None:
    """`str` of a normalized round figure is an exponent; `format(..., "f")` never is."""
    apps = Path(__file__).resolve().parent.parent / "apps"
    sent = [
        f"{path.relative_to(apps)}:{n}"
        for path in apps.rglob("*.py")
        if not path.name.endswith("_test.py") and ".venv" not in path.parts
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if re.search(r"\bstr\([^)]*\.normalize\(\)", line)
    ]
    assert sent == []
