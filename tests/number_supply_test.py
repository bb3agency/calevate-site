"""Buying, linking, metering and releasing a phone number (D-537).

Model A is adopted on the inbound leg: Calevate buys an Indian DID through the voice
engine and the clinic forwards its own published number to it. Five properties make that
a product rather than a code path, and each one is a section below.

1. **The going-live gate is a legal fact, not a feature flag.** Nothing buys, searches or
   releases until a written VNO/reseller authorisation is recorded, and the refusal names
   which of the two blockers it is.
2. **GAP-1 is closed end to end.** `phone_numbers.engine_number_ref` now has a writer on
   both paths — the purchase, and an operator recording the handle for a number the client
   brought — and a publish of an inbound agent binds instead of alarming.
3. **The money is NUMERIC INR and the recurring cost has a home.** One
   `number_rental` usage event per number per IST month, idempotent in the database.
4. **A purchase is not idempotent, so nothing may double-buy.** The E.164 is globally
   unique and the check runs under the lock.
5. **A paid asset is not orphaned.** Release unbinds, gives the number back and stops the
   meter; a number the CLIENT holds is refused.

Run: uv run pytest -q tests/number_supply_test.py
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from apps.api.agents import service as agents_service
from apps.api.billing import number_rental
from apps.api.billing.cost_attestations import AttestedCost
from apps.api.billing.number_rental import record_number_rental, rental_ref
from apps.api.billing.service import current_billing_month
from apps.api.campaigns import number_supply, provisioning
from apps.api.core.errors import ProblemError
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine import get_engine, reset_engine_cache
from calevate_shared.engine import NumberSearch, NumberSpec
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist

pytestmark = [pytest.mark.rls]


@pytest.fixture
def authorized(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deployment that has recorded the written reseller status.

    The setting holds a REFERENCE to the instrument, not a boolean, which is the whole
    point of the gate: an auditor and the next reader need to know which document was
    relied on. The value here is obviously a fixture and names no real authorisation.
    """
    from apps.api.core import settings as settings_module

    base = settings_module.get_settings()
    monkeypatch.setattr(
        settings_module,
        "get_settings",
        lambda: base.model_copy(update={"number_resale_authorization": "TEST-VNO-FIXTURE"}),
    )
    for module in (provisioning, number_supply):
        monkeypatch.setattr(module, "get_settings", settings_module.get_settings, raising=False)


async def _tenant() -> uuid.UUID:
    created = await create_org_with_receptionist(
        name="Guntur Clinic",
        slug=f"clinic-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id = uuid.UUID(str(created["id"]))
    await accept_agreements(tenant_id)
    return tenant_id


async def _offer(pattern: str) -> object:
    """One number the fake engine will sell, distinct per `pattern`.

    THE PATTERN IS PER TEST, and that is not incidental: `phone_numbers.e164` is globally
    UNIQUE — the constraint that makes a number one account's or nobody's — so two tests
    buying "the first offer" would collide with each other and with every other file in
    the suite. The fake derives its inventory deterministically from the search query,
    which is exactly what makes a distinct pattern produce a distinct number.
    """
    offers = await number_supply.search_numbers(
        get_engine(), country="IN", pattern=pattern, provider=None
    )
    assert offers, "the fake engine sells standard numbers and should offer some"
    return offers[0]


# ------------------------------------------------------- 1. the going-live gate


async def test_nothing_buys_until_the_written_authorisation_is_recorded() -> None:
    """The founder's condition on this decision, sequenced rather than waived.

    The playbook is explicit — "If you ever do it: incorporate first, get written
    VNO/reseller status from a licensed operator" (`docs/legal/LEGAL-OPS-PLAYBOOK.md:621`)
    — and neither exists today. "The code is ready" and "it is lawful for us to resell
    numbers" are different facts and this is what stops the product conflating them.
    """
    with pytest.raises(ProblemError) as raised:
        await number_supply.search_numbers(get_engine(), country="IN", pattern=None, provider=None)
    assert raised.value.code == "number_resale_not_authorized"


async def test_the_gate_bites_search_too_not_only_the_purchase(authorized: None) -> None:
    """And with it recorded, the search works — so the gate is what was refusing.

    Search spends nothing, and is gated anyway: a search screen that works beside a buy
    button that refuses teaches an operator that the gate is a glitch.
    """
    offers = await number_supply.search_numbers(
        get_engine(), country="IN", pattern=None, provider=None
    )
    assert offers, "the fake engine sells standard numbers and should offer some"
    assert all(offer.e164.startswith("+91") for offer in offers)
    assert all(offer.monthly_price_usd is not None for offer in offers)


# ------------------------------------------------------- 2. GAP-1, both writers


async def test_a_purchase_persists_the_engine_handle(authorized: None) -> None:
    """**THE FATAL SEAM.** `engine_number_ref` had no writer in production code: the
    INSERT omitted it, the request body forbade it and no screen set it — only test
    fixtures. It is READ on every inbound publish, so every one of them raised a
    CORE_LOGIC alarm while reporting success."""
    tenant_id = await _tenant()
    offer = await _offer(uuid.uuid4().hex[:6])
    async with tenant_session(tenant_id) as session:
        bought = await number_supply.buy_number(
            session,
            get_engine(),
            tenant_id=tenant_id,
            e164=offer.e164,
            country="IN",
            provider=offer.provider,
            monthly_rental_usd=offer.monthly_price_usd,
            agent_id=None,
            purpose="reception",
        )
    assert bought.engine_number_ref
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT engine_number_ref, engine_owned, monthly_rental_usd, released_at "
                    "FROM phone_numbers WHERE id = :id"
                ),
                {"id": bought.number_id},
            )
        ).first()
    assert row is not None
    assert row[0] == bought.engine_number_ref, "the vendor's handle must reach the column"
    assert row[1] is True, "a number WE bought is not a client's own connection"
    assert row[2] == Decimal("5.0000"), "the recurring cost must be on file or nothing meters it"
    assert row[3] is None


async def test_an_operator_can_record_the_handle_for_a_client_brought_number() -> None:
    """The other half of GAP-1. A client's own connection gets its handle only when an
    operator introduces it to the voice platform, which is a step outside this system —
    and until now there was no route that could accept the answer."""
    tenant_id = await _tenant()
    e164 = f"+9180{uuid.uuid4().int % 100000000:08d}"
    async with tenant_session(tenant_id) as session:
        number_id = await agents_service.provision_number(
            session,
            tenant_id=tenant_id,
            e164=e164,
            series="standard",
            agent_id=None,
            provider="exotel",
            purpose="reception",
        )
        routing = await agents_service.set_number_engine_ref(
            session, number_id=number_id, engine_number_ref="num_from_the_vendor_console"
        )
        stored = (
            await session.execute(
                text("SELECT engine_number_ref, engine_owned FROM phone_numbers WHERE id = :id"),
                {"id": number_id},
            )
        ).first()
    assert stored is not None
    assert stored[0] == "num_from_the_vendor_console"
    assert stored[1] is False, "recording a client's connection must not claim we bought it"
    # No agent attached, so nothing was routed — and that is a no-op, not a failure.
    assert (routing.bound, routing.failed) == (0, 0)


async def test_a_number_with_no_handle_is_reported_as_unanswerable() -> None:
    """The client's own list says so, rather than looking healthy until the phone
    does not ring. `answerable` is False exactly while `engine_number_ref` is NULL."""
    tenant_id = await _tenant()
    e164 = f"+9180{uuid.uuid4().int % 100000000:08d}"
    async with tenant_session(tenant_id) as session:
        number_id = await agents_service.provision_number(
            session,
            tenant_id=tenant_id,
            e164=e164,
            series="standard",
            agent_id=None,
            provider="exotel",
            purpose=None,
        )
        row = (
            await session.execute(
                text("SELECT engine_number_ref IS NOT NULL FROM phone_numbers WHERE id = :id"),
                {"id": number_id},
            )
        ).first()
    assert row is not None and row[0] is False


# ------------------------------------------------------- 3. the recurring cost


async def test_one_rental_row_per_number_per_month_and_a_replay_writes_nothing() -> None:
    """Idempotent in the DATABASE on `number_rental:<number_id>:<YYYY-MM>`, not in an
    `if`: the failure it survives is the same tick arriving twice, and a check-then-write
    would let both copies read "not metered yet"."""
    tenant_id = await _tenant()
    number_id = uuid7()
    async with tenant_session(tenant_id) as session:
        first = await record_number_rental(
            session,
            tenant_id=tenant_id,
            number_id=number_id,
            month="2026-09",
            monthly_rental_usd=Decimal("5.00"),
            provider="plivo",
        )
        second = await record_number_rental(
            session,
            tenant_id=tenant_id,
            number_id=number_id,
            month="2026-09",
            monthly_rental_usd=Decimal("5.00"),
            provider="plivo",
        )
        rows = (
            await session.execute(
                text(
                    "SELECT unit_type, qty, unit_cost_paid, call_id FROM usage_events "
                    "WHERE ref = :ref"
                ),
                {"ref": rental_ref(number_id, "2026-09")},
            )
        ).all()
    assert first.recorded is True
    assert second.recorded is False, "a replay must not charge a second month"
    assert len(rows) == 1
    unit_type, qty, cost, call_id = rows[0]
    assert unit_type == "number_rental"
    assert qty == Decimal("1"), "a month is one unit — not thirty days and not a proration"
    # NUMERIC INR, never a float (hard rule 7). The rupee is the dollar figure at the
    # configured rate, because no published quote is installed in a test process.
    assert isinstance(cost, Decimal) and cost > 0
    assert call_id is None, "a rental belongs to no call — that is what makes it unattributed"


@pytest.mark.parametrize("attested", [True, False])
async def test_a_number_our_own_loop_rents_is_metered_at_the_attested_rent_from_day_one(
    authorized: None, monkeypatch: pytest.MonkeyPatch, attested: bool
) -> None:
    """An India account's rent is quoted in rupees under a field the vendor calls dollars. Priced
    off the quote, the first month of a 200-rupee number was recorded as about 19,000 rupees, on
    a ledger nothing corrects, and the daily run then found the month already there."""
    tenant_id = await _tenant()
    offer = await _offer(uuid.uuid4().hex[:6])

    async def rent(*_a: object, **_kw: object) -> AttestedCost | None:
        now = datetime.now(UTC)
        return (
            AttestedCost("carrier_number_month", Decimal("200"), now, now, "ops", "invoice")
            if attested
            else None
        )

    monkeypatch.setattr(number_supply, "attested_cost", rent)
    monkeypatch.setattr(agents_service, "number_holder", lambda *_a: "pipecat")
    async with tenant_session(tenant_id) as session:
        await number_supply.buy_number(
            session,
            get_engine(),
            tenant_id=tenant_id,
            e164=offer.e164,
            country="IN",
            provider=offer.provider,
            monthly_rental_usd=Decimal("200"),
            agent_id=None,
            purpose=None,
        )
        rows = (
            await session.execute(
                text("SELECT unit_cost_paid FROM usage_events WHERE unit_type = 'number_rental'")
            )
        ).all()
    # Unattested, the daily run alarms and records the month once a rent is.
    assert [Decimal(str(row[0])) for row in rows] == ([Decimal("200")] if attested else [])


async def test_a_price_we_could_not_read_is_refused_rather_than_recorded_as_free() -> None:
    """A zero is not a free number, it is a price we failed to read — and an append-only
    ledger cannot be corrected in place, so a permanent ₹0 is worse than a loud refusal."""
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ValueError):
            await record_number_rental(
                session,
                tenant_id=tenant_id,
                number_id=uuid7(),
                month="2026-09",
                monthly_rental_usd=Decimal("0"),
                provider=None,
            )


async def test_a_number_cannot_be_bought_without_a_rental_price(authorized: None) -> None:
    """Because a number with no rental on file is one the monthly meter skips for ever —
    which is precisely the silent leak this decision had to close."""
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as raised:
            await number_supply.buy_number(
                session,
                get_engine(),
                tenant_id=tenant_id,
                e164="+918000000099",
                country="IN",
                provider="plivo",
                monthly_rental_usd=None,
                agent_id=None,
                purpose=None,
            )
    assert raised.value.code == "number_rental_price_unknown"


# ------------------------------------------------------- 4. no double purchase


async def test_a_number_the_platform_already_holds_is_refused_before_any_vendor_call(
    authorized: None,
) -> None:
    """The vendor's buy endpoint takes no idempotency key, so a repeat buys a SECOND
    number and starts a SECOND rental. The check is against the GLOBALLY unique column,
    under the advisory lock — a tenant-scoped probe would report "available" for exactly
    the number another tenant holds, because RLS hides their row."""
    tenant_id = await _tenant()
    offer = await _offer(uuid.uuid4().hex[:6])
    async with tenant_session(tenant_id) as session:
        await number_supply.buy_number(
            session,
            get_engine(),
            tenant_id=tenant_id,
            e164=offer.e164,
            country="IN",
            provider=offer.provider,
            monthly_rental_usd=offer.monthly_price_usd,
            agent_id=None,
            purpose=None,
        )
        with pytest.raises(ProblemError) as raised:
            await number_supply.buy_number(
                session,
                get_engine(),
                tenant_id=tenant_id,
                e164=offer.e164,
                country="IN",
                provider=offer.provider,
                monthly_rental_usd=offer.monthly_price_usd,
                agent_id=None,
                purpose=None,
            )
    assert raised.value.code == "number_taken"


async def test_a_dlt_series_number_is_never_bought_through_the_engine(authorized: None) -> None:
    """140 and 160 are taken on an Indian operator's own account against a registered
    Principal Entity. Nothing read at source says this engine's buy endpoint can issue
    either, and a misclassified header is the ₹2/₹5/₹10 lakh ladder under the 2025 TCCCPR
    amendments — so the series is read out of the NUMBER and refused, never asserted."""
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as raised:
            await number_supply.buy_number(
                session,
                get_engine(),
                tenant_id=tenant_id,
                e164="+911600000001",
                country="IN",
                provider="plivo",
                monthly_rental_usd=Decimal("5.00"),
                agent_id=None,
                purpose=None,
            )
    assert raised.value.code == "number_series_not_purchasable"


async def test_the_port_refuses_a_purchase_nobody_chose() -> None:
    """search -> pick -> buy. The vendor requires the exact E.164 and has no "one like
    this" mode, so an adapter that invented one would spend real money on a number nobody
    picked. Asserted on the adapter directly, because it is the adapter's contract."""
    with pytest.raises(ProblemError) as raised:
        await get_engine().provision_number(NumberSpec(series="standard", purpose="probe"))
    assert raised.value.code == "number_not_chosen"


# ------------------------------------------------------- 5. release


async def test_releasing_gives_the_number_back_and_stops_the_meter(authorized: None) -> None:
    """UNBIND, then DELETE at the vendor, then mark — and the ROW survives, because a
    closed month's cost query still refers to it and `released_at` is what stops the
    monthly meter. Releasing twice succeeds: the postcondition is "we are not billed for
    this", and an offboarding step that raises on a step already taken is one somebody
    abandons half done."""
    tenant_id = await _tenant()
    offer = await _offer(uuid.uuid4().hex[:6])
    async with tenant_session(tenant_id) as session:
        bought = await number_supply.buy_number(
            session,
            get_engine(),
            tenant_id=tenant_id,
            e164=offer.e164,
            country="IN",
            provider=offer.provider,
            monthly_rental_usd=offer.monthly_price_usd,
            agent_id=None,
            purpose=None,
        )
        await number_supply.release_number(session, get_engine(), number_id=bought.number_id)
        await number_supply.release_number(session, get_engine(), number_id=bought.number_id)
        row = (
            await session.execute(
                text("SELECT released_at, agent_id FROM phone_numbers WHERE id = :id"),
                {"id": bought.number_id},
            )
        ).first()
    assert row is not None
    assert row[0] is not None, "the row survives, marked released — it is not deleted"
    assert row[1] is None
    # And the engine no longer holds it, so the rental has genuinely stopped.
    held = {number.engine_number_ref for number in await get_engine().list_engine_numbers()}
    assert bought.engine_number_ref not in held


async def test_a_released_number_can_be_bought_again_and_is_live_once(authorized: None) -> None:
    """A released row keeps its history and no longer holds the number: the client who
    released it can buy it back. While that new row is live, no other tenant can record it."""
    tenant_id = await _tenant()
    offer = await _offer(uuid.uuid4().hex[:6])

    async def buy(session: Any) -> number_supply.BoughtNumber:
        return await number_supply.buy_number(
            session,
            get_engine(),
            tenant_id=tenant_id,
            e164=offer.e164,
            country="IN",
            provider=offer.provider,
            monthly_rental_usd=offer.monthly_price_usd,
            agent_id=None,
            purpose=None,
        )

    async with tenant_session(tenant_id) as session:
        first = await buy(session)
        await number_supply.release_number(session, get_engine(), number_id=first.number_id)
        again = await buy(session)
    assert again.number_id != first.number_id

    other = await _tenant()
    async with tenant_session(other) as session:
        with pytest.raises(ProblemError) as raised:
            await agents_service.provision_number(
                session,
                tenant_id=other,
                e164=offer.e164,
                series="standard",
                agent_id=None,
                provider="exotel",
                purpose=None,
            )
    assert raised.value.code == "number_taken"


async def test_a_clients_own_connection_cannot_be_released_here(authorized: None) -> None:
    """Model B is not withdrawn and is still half the product. "Releasing" a number the
    client holds in their own name would delete our record of a connection the vendor
    never held and the client still pays for."""
    tenant_id = await _tenant()
    e164 = f"+9180{uuid.uuid4().int % 100000000:08d}"
    async with tenant_session(tenant_id) as session:
        number_id = await agents_service.provision_number(
            session,
            tenant_id=tenant_id,
            e164=e164,
            series="standard",
            agent_id=None,
            provider="exotel",
            purpose=None,
        )
        with pytest.raises(ProblemError) as raised:
            await number_supply.release_number(session, get_engine(), number_id=number_id)
    assert raised.value.code == "number_not_ours_to_release"


# ------------------------------------------------------- the cron that writes it


async def test_the_monthly_meter_reaches_every_tenants_bought_numbers(
    authorized: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**THE JOB THAT ACTUALLY HAS TO RUN, AGAINST THE REAL POLICY.**

    `phone_numbers` is FORCE-RLS'd, so an untenanted read of it returns zero rows, and
    `SET LOCAL row_security = off` is refused outright — the app role holds no BYPASSRLS
    and Postgres answers *"query would be affected by row-level security policy"*. The
    first version of this job did exactly that and would have metered nothing, for ever,
    silently: a rental leak whose whole symptom is the absence of a row. So this test runs
    the CRON rather than the writer, and asserts on rows that reached the ledger.

    The cron walks the whole shared test database, so its summary counts every suite's
    numbers; what this test owns is its own number's outcome, read off the alarms it raised.
    """
    from apps.workers import number_rental as rental_worker
    from apps.workers.number_rental import meter_number_rentals

    tenant_id = await _tenant()
    offer = await _offer(uuid.uuid4().hex[:6])
    async with tenant_session(tenant_id) as session:
        bought = await number_supply.buy_number(
            session,
            get_engine(),
            tenant_id=tenant_id,
            e164=offer.e164,
            country="IN",
            provider=offer.provider,
            monthly_rental_usd=offer.monthly_price_usd,
            agent_id=None,
            purpose=None,
        )

    alarms: list[tuple[str, dict[str, Any]]] = []
    real_alert = rental_worker.alert

    def _recording_alert(stage: Any, code: str, **fields: Any) -> None:
        alarms.append((code, fields))
        real_alert(stage, code, **fields)

    monkeypatch.setattr(rental_worker, "alert", _recording_alert)
    first = await meter_number_rentals({})
    # A SECOND RUN IS A NO-OP, which is what makes a re-run after a failure safe.
    second = await meter_number_rentals({})

    assert "'failed': 0" in first, first
    own = [code for code, fields in alarms if fields.get("number_id") == str(bought.number_id)]
    assert not own, f"this test's number was not metered cleanly: {own}"
    assert "'metered': 0" in second, f"a re-run must replay, not charge again: {second}"
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT unit_cost_paid FROM usage_events "
                    "WHERE unit_type = 'number_rental' AND ref LIKE :prefix"
                ),
                {"prefix": f"number_rental:{bought.number_id}:%"},
            )
        ).all()
    assert len(rows) == 1, "one row per number per month, whatever the job is run"
    assert rows[0][0] > 0


async def test_a_released_number_stops_being_metered(authorized: None) -> None:
    """`released_at` is the meter's off switch, and the row survives so a closed month's
    cost query still refers to it. A release that only deleted the row would take the
    history with it; one that left the row untouched would keep charging.

    The purchase month itself is charged: the vendor billed it at the purchase, release or
    no release. What the release stops is every month after."""
    from apps.workers.number_rental import meter_number_rentals

    tenant_id = await _tenant()
    offer = await _offer(uuid.uuid4().hex[:6])
    async with tenant_session(tenant_id) as session:
        bought = await number_supply.buy_number(
            session,
            get_engine(),
            tenant_id=tenant_id,
            e164=offer.e164,
            country="IN",
            provider=offer.provider,
            monthly_rental_usd=offer.monthly_price_usd,
            agent_id=None,
            purpose=None,
        )
        await number_supply.release_number(session, get_engine(), number_id=bought.number_id)

    await meter_number_rentals({})
    async with tenant_session(tenant_id) as session:
        refs = (
            (
                await session.execute(
                    text("SELECT ref FROM usage_events WHERE ref LIKE :prefix"),
                    {"prefix": f"number_rental:{bought.number_id}:%"},
                )
            )
            .scalars()
            .all()
        )
    assert refs == [rental_ref(bought.number_id, current_billing_month())], (
        "only the month the vendor already billed; nothing after the release"
    )


async def test_a_purchase_records_the_month_it_was_bought_in(authorized: None) -> None:
    """The monthly meter runs on the 1st and sees only numbers held then, so a number
    bought mid-month would otherwise never have its first month recorded."""
    tenant_id = await _tenant()
    offer = await _offer(uuid.uuid4().hex[:6])
    async with tenant_session(tenant_id) as session:
        bought = await number_supply.buy_number(
            session,
            get_engine(),
            tenant_id=tenant_id,
            e164=offer.e164,
            country="IN",
            provider=offer.provider,
            monthly_rental_usd=offer.monthly_price_usd,
            agent_id=None,
            purpose=None,
        )
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text("SELECT unit_cost_paid FROM usage_events WHERE ref = :ref"),
                {"ref": rental_ref(bought.number_id, current_billing_month())},
            )
        ).all()
    assert len(rows) == 1
    assert rows[0][0] > 0


async def test_the_purchase_month_and_its_instant_come_from_one_clock(
    authorized: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rental row's `occurred_at` is the transaction's `now()`, so its month has to be
    read off that same instant. Reading it off the application clock let a purchase that
    straddled IST midnight on the last day file one month's ref under the other month's
    date. The application clock is skewed a month here to prove it is no longer asked."""
    monkeypatch.setattr(number_supply, "current_billing_month", lambda: "1999-01", raising=False)
    tenant_id = await _tenant()
    offer = await _offer(uuid.uuid4().hex[:6])
    async with tenant_session(tenant_id) as session:
        bought = await number_supply.buy_number(
            session,
            get_engine(),
            tenant_id=tenant_id,
            e164=offer.e164,
            country="IN",
            provider=offer.provider,
            monthly_rental_usd=offer.monthly_price_usd,
            agent_id=None,
            purpose=None,
        )
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT ref, to_char(occurred_at AT TIME ZONE 'Asia/Kolkata', 'YYYY-MM') "
                    "FROM usage_events WHERE unit_type = 'number_rental' "
                    "AND meta->>'number_id' = :n"
                ),
                {"n": str(bought.number_id)},
            )
        ).all()
    assert len(rows) == 1
    ref, occurred_month = rows[0]
    assert ref == rental_ref(bought.number_id, occurred_month)


async def test_a_purchase_month_that_cannot_be_metered_keeps_the_number_and_alarms(
    authorized: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The number is already paid for, so the record pointing at it must survive a
    metering failure; the missing month is alarmed because no later pass revisits it."""
    raised: list[str] = []

    async def _unmeterable(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("no usd-inr rate")

    monkeypatch.setattr(number_supply, "record_number_rental", _unmeterable)
    monkeypatch.setattr(number_supply, "alert", lambda _stage, code, **_fields: raised.append(code))
    tenant_id = await _tenant()
    offer = await _offer(uuid.uuid4().hex[:6])
    async with tenant_session(tenant_id) as session:
        bought = await number_supply.buy_number(
            session,
            get_engine(),
            tenant_id=tenant_id,
            e164=offer.e164,
            country="IN",
            provider=offer.provider,
            monthly_rental_usd=offer.monthly_price_usd,
            agent_id=None,
            purpose=None,
        )
    async with tenant_session(tenant_id) as session:
        held = (
            await session.execute(
                text("SELECT count(*) FROM phone_numbers WHERE id = :id"),
                {"id": bought.number_id},
            )
        ).scalar()
    assert held == 1
    assert raised == ["number_purchase_month_unmetered"]


# ------------------------------------------------------- hard rule 1


async def test_one_tenants_bought_number_is_invisible_to_another(authorized: None) -> None:
    """Cross-tenant zero rows on the columns D-537 added, not only on the old ones — a
    price and a vendor handle are as much a tenant's business as the number itself."""
    owner = await _tenant()
    stranger = await _tenant()
    offer = await _offer(uuid.uuid4().hex[:6])
    async with tenant_session(owner) as session:
        bought = await number_supply.buy_number(
            session,
            get_engine(),
            tenant_id=owner,
            e164=offer.e164,
            country="IN",
            provider=offer.provider,
            monthly_rental_usd=offer.monthly_price_usd,
            agent_id=None,
            purpose=None,
        )
    async with tenant_session(stranger) as session:
        seen = (
            await session.execute(
                text("SELECT count(*) FROM phone_numbers WHERE id = :id AND engine_owned"),
                {"id": bought.number_id},
            )
        ).scalar()
    assert seen == 0


def test_the_rental_key_is_minted_in_the_shape_the_meter_asserts() -> None:
    """The namespace is OURS and the SHAPE is what makes the idempotency meaningful — one
    row per number per IST billing month. `record_number_rental` asserts the shape as its
    postcondition and can never be handed a wrong one (`rental_ref` is the only mint), so
    the mint is where the contract is testable: it holds here, and a month it cannot parse
    is refused rather than turned into a key no month will ever collide with.
    """
    number_id = uuid7()
    minted = rental_ref(number_id, "2026-09")
    assert minted == f"number_rental:{number_id}:2026-09"
    assert number_rental._REF_RE.match(minted), minted

    with pytest.raises(ProblemError) as refused:
        rental_ref(number_id, "2026-13")
    assert refused.value.code == "invalid_billing_month"


def test_the_search_query_is_the_vendors_own_two_country_enum() -> None:
    """Narrowed at OUR boundary, so an operator asking for a country this vendor does not
    serve gets a 422 naming the field rather than a vendor 400 naming nothing."""
    with pytest.raises(Exception):  # noqa: B017 - pydantic's own ValidationError
        NumberSearch(country="GB")  # type: ignore[arg-type]


# `set_number_engine_ref` DECIDES WHETHER A PHONE RINGS, and its three decisions were
# reached by exactly one test between them — the one where no agent is attached. The other
# arms are the ones that cost something: recording a handle against a number that does not
# exist, and the routing call that is the entire reason this function routes in the same
# breath rather than waiting for the next publish (D-420's defect class).


async def _tenant_with_agent() -> tuple[uuid.UUID, uuid.UUID]:
    """The organisation and the agent its vertical template creates.

    `_tenant()` above throws the agent away because most of this file is about numbers with
    nothing attached. These three cases are about what happens when something IS.
    """
    created = await create_org_with_receptionist(
        name="Guntur Clinic",
        slug=f"clinic-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id = uuid.UUID(str(created["id"]))
    await accept_agreements(tenant_id)
    return tenant_id, uuid.UUID(str(created["agent_id"]))


async def test_recording_a_handle_for_a_number_we_do_not_hold_is_refused() -> None:
    """A 404 and not a silent no-op. The operator is typing a handle read off the vendor's
    console against a number id read off ours; a mistyped id that returned "nothing routed"
    would look exactly like the ordinary no-agent-attached answer, and the handle would be
    on file nowhere while the console said the step was done."""
    with pytest.raises(ProblemError) as raised:
        async with tenant_session(await _tenant()) as session:
            await agents_service.set_number_engine_ref(
                session, number_id=uuid7(), engine_number_ref="num_typed_against_the_wrong_row"
            )
    assert raised.value.status == 404


async def test_a_handle_recorded_against_an_unpublished_agent_routes_nothing() -> None:
    """THE ORDINARY ONBOARDING ORDER, and it must not fail. A clinic's number usually gets
    its handle before the receptionist is published — routing an agent the engine has never
    heard of would be a call with no ref to make it with. The handle is still stored; the
    binding is `activate`'s job, and this is the no-op the docstring promises."""
    tenant_id, agent_id = await _tenant_with_agent()
    e164 = f"+9180{uuid.uuid4().int % 100000000:08d}"
    async with tenant_session(tenant_id) as session:
        number_id = await agents_service.provision_number(
            session,
            tenant_id=tenant_id,
            e164=e164,
            series="standard",
            agent_id=agent_id,
            provider="exotel",
            purpose="reception",
        )
        routing = await agents_service.set_number_engine_ref(
            session, number_id=number_id, engine_number_ref="num_before_the_agent_went_live"
        )
        stored = (
            await session.execute(
                text("SELECT engine_number_ref FROM phone_numbers WHERE id = :id"),
                {"id": number_id},
            )
        ).scalar_one()

    assert (routing.bound, routing.released, routing.failed) == (0, 0, 0)
    assert stored == "num_before_the_agent_went_live", (
        "the handle is the operator's answer and is kept whether or not it routes today"
    )


async def test_a_handle_recorded_against_a_live_receptionist_binds_in_the_same_call() -> None:
    """WHAT THE FUNCTION IS FOR. An assignment that works only if somebody happens to
    republish the agent afterwards is a screen with nothing behind it — the whole of D-420.
    So the binding happens here, on the engine, before the operator leaves the page."""
    tenant_id, agent_id = await _tenant_with_agent()
    ref = f"fakeagent_num_{uuid.uuid4().hex[:8]}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agents SET engine_agent_ref = :r, status = 'live', "
                "direction = 'inbound' WHERE id = :a"
            ),
            {"r": ref, "a": agent_id},
        )
    e164 = f"+9180{uuid.uuid4().int % 100000000:08d}"
    async with tenant_session(tenant_id) as session:
        number_id = await agents_service.provision_number(
            session,
            tenant_id=tenant_id,
            e164=e164,
            series="standard",
            agent_id=agent_id,
            provider="exotel",
            purpose="reception",
        )
        routing = await agents_service.set_number_engine_ref(
            session, number_id=number_id, engine_number_ref="num_from_the_vendor_console"
        )

    assert routing.bound == 1, "a live inbound agent takes the number on the engine now"
    assert (routing.released, routing.failed) == (0, 0)


async def test_a_handle_of_a_number_on_a_live_line_binds_to_the_line() -> None:
    """An agent holds no engine agent of its own; its lines do (D-1019). Asked of the agent
    alone, the handle was recorded, nothing was told to the engine and the phone did not ring."""
    tenant_id, agent_id = await _tenant_with_agent()
    line_ref = f"fakeagent_line_{uuid.uuid4().hex[:8]}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agents SET engine_agent_ref = NULL, status = 'live', "
                "direction = 'inbound' WHERE id = :a"
            ),
            {"a": agent_id},
        )
        number_id = await agents_service.provision_number(
            session,
            tenant_id=tenant_id,
            e164=f"+9180{uuid.uuid4().int % 100000000:08d}",
            series="standard",
            agent_id=agent_id,
            provider="exotel",
            purpose="reception",
        )
        line_id = uuid7()
        await session.execute(
            text(
                "INSERT INTO inbound_lines (id, tenant_id, agent_id, name, engine_agent_ref, "
                "published_at) VALUES (:id, :t, :a, 'Reception', :r, now())"
            ),
            {"id": line_id, "t": tenant_id, "a": agent_id, "r": line_ref},
        )
        await session.execute(
            text("UPDATE phone_numbers SET inbound_line_id = :l WHERE id = :n"),
            {"l": line_id, "n": number_id},
        )
        handle = f"num_{uuid.uuid4().hex[:8]}"
        routing = await agents_service.set_number_engine_ref(
            session, number_id=number_id, engine_number_ref=handle
        )
    assert (routing.bound, routing.failed) == (1, 0)
    assert get_engine().inbound_agent_for(handle) == line_ref  # type: ignore[attr-defined]


async def test_a_handle_that_names_its_engine_says_who_holds_the_number() -> None:
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        number_id = await agents_service.provision_number(
            session,
            tenant_id=tenant_id,
            e164=f"+9180{uuid.uuid4().int % 100000000:08d}",
            series="standard",
            agent_id=None,
            provider="plivo",
            purpose=None,
        )
        await agents_service.set_number_engine_ref(
            session, number_id=number_id, engine_number_ref=f"bolna:{uuid.uuid4()}"
        )
        holder = await session.scalar(
            text("SELECT provider FROM phone_numbers WHERE id = :id"), {"id": number_id}
        )
    assert holder == "bolna"


@pytest.fixture(autouse=True)
def _fresh_engine() -> None:
    """The fake engine holds its purchases in memory, so a stale cached instance would
    leak one test's inventory into the next."""
    reset_engine_cache()
