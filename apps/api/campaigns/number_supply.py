"""Buying, releasing and reconciling a number at the voice engine (D-537).

**THE ONLY MODULE IN THIS SYSTEM THAT SPENDS MONEY AT A VENDOR ON PURPOSE.** Everything
else here bills for work that already happened; this asks a vendor to charge us, now, for
an asset that will keep charging us every month until somebody gives it back. So it is
short, it has one caller per operation, and every irreversible step is preceded by the
check that would have made it unnecessary.

THE FOUR OPERATIONS, AND THE ORDER THEY MUST HAPPEN IN
------------------------------------------------------
    search  -> what could we buy (read-only, spends nothing)
    buy     -> POST /phone-numbers/buy, then one row, in that order
    bind    -> `agents/service.route_inbound_numbers`, already built, unchanged
    release -> unbind at the engine, DELETE at the engine, mark the row

**BUY IS NOT IDEMPOTENT AND CANNOT BE MADE SO.** The vendor's endpoint takes no
client-supplied key, so a retry buys a SECOND number and starts a SECOND rental. Three
things stand in front of that, in increasing order of how much they cost:

1. an advisory lock on the E.164 being bought, so two operators clicking at once
   serialize rather than both spending;
2. a read of `phone_numbers` under that lock — the number is globally UNIQUE there, so a
   number we already hold is refused before any vendor call;
3. and if the vendor charges us and our own INSERT then fails, the money is spent and the
   row is not written. That state is not recoverable inside a transaction, so it is
   ALARMED with the vendor's handle rather than swallowed, and
   `workers/number_rental.py::reconcile_engine_numbers` finds it again. Retrying is the
   one thing that must not happen, and the alarm says so.

**A RELEASE IS NOT WHAT HAPPENS WHEN AN AGENT IS DELETED, AND THAT IS DELIBERATE.**
`agents/lifecycle.py` releases an archived agent's numbers in the sense of UNBINDING them
at the engine (D-527), which is the property that matters — nothing of ours answers the
phone. It does NOT give the number back to the vendor, because the number belongs to the
TENANT and is routinely re-pointed at their next agent; deleting it on an agent's archival
would destroy a client's published contact point on an internal housekeeping action, and
Indian numbers are not reissued to the same holder on request. Giving it back is an
explicit offboarding act with its own route, its own audit row and its own confirmation.
What stops a paid asset being forgotten is not the delete path — it is the reconciliation
sweep, which alarms on a bought, unreleased number attached to no agent.

WHAT IS GATED AND WHAT IS NOT
------------------------------
Buying and SEARCH call `assert_number_supply_authorized()`, though a search spends nothing: a
search screen that works beside a buy button that refuses teaches an operator that the gate is a
glitch, and the gate is not a glitch: it is the founder's own condition on this decision,
sequenced rather than waived (`campaigns/provisioning.py`). A release is not gated.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.carrier import engine_holding
from whyb_shared.config import EngineName
from whyb_shared.engine import (
    AvailableNumber,
    NumberSearch,
    NumberSpec,
    ProvisionedNumber,
    VoiceEngine,
)

from apps.api.agents import service as agents_service
from apps.api.agents.models import series_for_e164
from apps.api.billing.cost_attestations import attested_cost, number_rent_subject_of
from apps.api.billing.number_rental import record_engine_number_rental, record_number_rental
from apps.api.campaigns.last_number import refuse_last_number
from apps.api.campaigns.provisioning import (
    PURCHASABLE_SERIES,
    assert_number_supply_authorized,
)
from apps.api.compliance.trial_access import refuse_trial_numbers
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.crm.performance import IST_ZONE
from apps.api.engine import acting_on, engine_named, number_holder_in_reach
from apps.api.engine.carriers import carrier, give_back_to_carrier
from apps.api.engine.number_shapes import renting_carrier
from apps.api.engine.plivo_hygiene import label_number
from apps.api.tenancy.lifecycle import assert_account_open

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BoughtNumber:
    """What a purchase produced: a row of ours, and the vendor's own facts about it."""

    number_id: UUID
    e164: str
    engine_number_ref: str
    provider: str | None
    purchase_price_usd: Decimal | None
    monthly_rental_usd: Decimal | None


async def search_numbers(
    engine: VoiceEngine,
    *,
    country: str,
    pattern: str | None,
    provider: str | None,
    most: int = 20,
) -> list[AvailableNumber]:
    """What the engine says it could sell us. Read-only; spends nothing; still gated.

    The country is narrowed to the engine's own two-value enum by `NumberSearch`, so an
    operator asking for a country this vendor does not serve gets a 422 naming the field
    rather than a vendor 400 naming nothing.
    """
    assert_number_supply_authorized()
    query = NumberSearch.model_validate(
        {"country": country, "pattern": pattern, "provider": provider, "most": most}
    )
    offers = list(await engine.search_numbers(query))
    log.info(
        "number_search",
        extra={"country": query.country, "provider": query.provider, "offers": len(offers)},
    )
    return offers


async def buy_number(
    session: AsyncSession,
    engine: VoiceEngine,
    *,
    tenant_id: UUID,
    e164: str,
    country: str,
    provider: str | None,
    monthly_rental_usd: Decimal | None,
    agent_id: UUID | None,
    purpose: str | None,
    direction: str = "inbound",
    application_ref: str | None = None,
    rent_in_dollars: bool = True,
) -> BoughtNumber:
    """Buy `e164` for this tenant, then record it. **Irreversible at step two.**

    `monthly_rental_usd` COMES FROM THE SEARCH RESULT THE OPERATOR ACCEPTED, not from the
    purchase: the buy response carries a one-off `price` and a `renewal` boolean and no
    recurring figure at all (`buy.md:78-135`). Passing it in is how the recurring cost gets
    a value at all, and a purchase without one is refused rather than recorded — a number
    with no rental on file is a number the monthly meter will silently skip for ever, which
    is precisely the leak this whole decision had to close.

    `rent_in_dollars` is False when the account states its rents in another currency, or in one
    nobody has confirmed (`engine/carriers.rent_currency`): the quote then says only that the
    number has a price, and is not kept in the dollar column. Such an account's rent is metered
    at the operator-attested figure (`_meter_purchase_month`).

    `application_ref` is this client's own accepted application: the number is rented in its name
    (`campaigns/new_number_papers.application_for`).

    THE SERIES IS READ OUT OF THE NUMBER, NEVER ASSERTED. `series_for_e164` is the same
    authority `agents/service.provision_number` uses, and a bought number whose own prefix
    makes it a 140 or a 160 is REFUSED: this product does not claim a DLT class it cannot
    show the vendor can issue, and a misclassified header is the ₹2/₹5/₹10 lakh ladder
    under the 2025 TCCCPR amendments.
    """
    assert_number_supply_authorized()
    await assert_account_open(session, tenant_id=tenant_id)
    await refuse_trial_numbers(session, tenant_id=tenant_id)
    if monthly_rental_usd is None or monthly_rental_usd <= 0:
        raise ProblemError.business_rule(
            "number_rental_price_unknown",
            "This number cannot be bought because its monthly rental price is not known.",
            remediation=(
                "Search again and buy a number the search returned a price for. A number "
                "with no rental on file would never be billed and its cost would go "
                "unmeasured."
            ),
        )
    declared = series_for_e164(e164)
    if declared is not None and declared != PURCHASABLE_SERIES:
        raise ProblemError.business_rule(
            "number_series_not_purchasable",
            f"This number's own prefix makes it a {declared}-series connection, which "
            "cannot be bought through the voice platform.",
            remediation=(
                "The 140 and 160 series are taken on an Indian operator's own account "
                "against a registered Principal Entity, and recorded here afterwards. "
                "Buy an ordinary number for answering incoming calls."
            ),
        )
    account_ref = None
    if application_ref is not None and engine.name == "pipecat":
        # Bought into the sub-account its application was filed for (D-1126).
        from apps.api.campaigns.new_number_papers import account_for

        account_ref = await account_for(session, tenant_id=tenant_id, engine="pipecat")
    if application_ref is None and country == "IN" and engine.name == "bolna":
        # A buy whose caller named no application (the catalogue's) is made under the
        # client's own, never left for Bolna to pick one of the account's (D-1117).
        from apps.api.campaigns.new_number_papers import application_for

        application_ref = await application_for(session, tenant_id=tenant_id, engine="bolna")
    # SERIALIZE ON THE NUMBER, and hold it across the vendor call. That is a lock held
    # across a vendor request, which BACKEND-PATTERNS §5 refuses as a general shape — and
    # this is the exception it names: the resource being protected IS the vendor-side
    # purchase, the alternative is two operators buying the same number twice, and there
    # is no second key to reconcile on afterwards. The key is the E.164, not the tenant:
    # two tenants racing for one number is the collision that matters.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"number-buy:{e164}"},
    )
    # UNDER THE LOCK. This probe runs under the tenant's RLS, so it sees only this tenant's
    # live numbers; another tenant's live number is refused by `uq_phone_numbers_e164_live`
    # at the INSERT in `provision_number`. A released row does not hold the number.
    held = (
        await session.execute(
            text("SELECT 1 FROM phone_numbers WHERE e164 = :e AND released_at IS NULL"),
            {"e": e164},
        )
    ).first()
    if held is not None:
        raise ProblemError.conflict(
            "number_taken",
            "This number is already recorded against an account.",
            remediation=(
                "Numbers are unique across the platform. Check which account already "
                "holds this connection before buying it again."
            ),
        )
    bought: ProvisionedNumber = await engine.provision_number(
        NumberSpec(
            series=PURCHASABLE_SERIES,
            country=country,  # type: ignore[arg-type]
            e164=e164,
            provider=provider,
            purpose=purpose,
            application_ref=application_ref,
            account_ref=account_ref,
        )
    )
    ref = bought.engine_number_ref
    if ref is None:  # pragma: no cover - the adapter refuses before returning
        raise ProblemError(
            kind="dependency",
            code="engine_number_purchase_unusable",
            title="The number was bought and cannot be used",
            detail="The voice platform returned no identifier for the number it sold.",
        )
    try:
        number_id = await agents_service.provision_number(
            session,
            tenant_id=tenant_id,
            e164=bought.e164,
            # The series is read out of what the vendor actually sold us, not out of what
            # we asked for: a vendor that handed us a different number than we named must
            # be recorded as having done so.
            series=series_for_e164(bought.e164) or PURCHASABLE_SERIES,
            agent_id=agent_id,
            provider=bought.provider or provider,
            purpose=purpose,
            direction=direction,
            engine_number_ref=ref,
            engine_owned=True,
            purchase_price_usd=bought.purchase_price_usd,
            monthly_rental_usd=monthly_rental_usd if rent_in_dollars else None,
        )
    except Exception:
        # THE MONEY IS ALREADY SPENT. This is the one failure in this module that cannot be
        # made safe by retrying — a retry buys a second number — so it is alarmed with the
        # vendor's own handle, which is the only thing that can find the purchase again.
        # Hard rule 6: the handle and the tenant id, never the E.164.
        alert(
            "CORE_LOGIC",
            "number_bought_but_not_recorded",
            detail=(
                "a phone number was bought at the voice platform and could not be "
                "recorded here, so it is being rented with nothing pointing at it. DO NOT "
                "RETRY THE PURCHASE — it would buy a second number. Find it in the voice "
                "platform's own number list by this handle and record or release it."
            ),
            tenant_id=str(tenant_id),
            engine_number_ref=ref,
        )
        raise
    await _meter_purchase_month(
        session,
        tenant_id=tenant_id,
        number_id=number_id,
        monthly_rental_usd=monthly_rental_usd,
        # Who holds it, as its row says: a carrier of our own loop sells under its own name.
        provider=agents_service.number_holder(bought.provider or provider, ref),
    )
    # So Plivo's console says whose number it is; the daily account sweep labels any missed.
    await label_number(ref, number_id)
    log.info(
        "number_bought",
        extra={"tenant_id": str(tenant_id), "number_id": str(number_id), "ref": ref},
    )
    return BoughtNumber(
        number_id=number_id,
        e164=bought.e164,
        engine_number_ref=ref,
        provider=bought.provider or provider,
        purchase_price_usd=bought.purchase_price_usd,
        monthly_rental_usd=monthly_rental_usd,
    )


_NUMBER_FOR_RELEASE = (
    "SELECT e164, series, provider, engine_number_ref, engine_owned, released_at, tenant_id "
    "FROM phone_numbers WHERE id = :id"
)


async def release_number(
    session: AsyncSession,
    engine: VoiceEngine,
    *,
    number_id: UUID,
    keep: bool = False,
    knowingly: bool = False,
) -> None:
    """Take a number off this client. It goes back to the vendor and the rental stops, unless
    `keep`: then it stays in our account, answering nobody, to be given to another client.

    Acts on the engine whose account holds it (`provider`), so a number on an engine we have left
    is still given up there. One we hold no key to any more is released in our record only, and
    the client pays nothing for it from then. `engine` acts for a number no engine's account holds.

    NOT GATED on the permission to supply numbers: this ends a charge, and an operator who may no
    longer buy must still be able to stop paying.

    UNBIND FIRST, THEN DELETE, THEN MARK. The order is the safety property: a number
    deleted at the vendor while still bound would leave our routing table pointing at a
    handle that no longer exists, and a row marked released before the vendor agreed would
    stop the meter on a rental that is still being charged. Each step is idempotent on its
    own — `unbind_inbound_number` and `release_number` both treat absent as success — so a
    retry after a partial failure completes rather than compounding.

    A NUMBER WE DID NOT BUY IS REFUSED. Under Model B the client is the subscriber of
    record on their own carrier account; "releasing" it here would delete our record of a
    connection the vendor never held and the client still pays for.

    The row SURVIVES, with `released_at` set. It is what a closed month's cost query still
    needs, it is what stops the monthly meter, and deleting it would break `e164`'s global
    uniqueness as a record of who once held what.
    """
    row = (await session.execute(text(_NUMBER_FOR_RELEASE), {"id": number_id})).first()
    if row is None:
        raise ProblemError.not_found("Number")
    e164, series, provider, engine_number_ref, engine_owned, released_at, tenant_id = row
    holder_name = engine_holding(provider)
    in_reach = number_holder_in_reach(provider)
    if not engine_owned:
        raise ProblemError.business_rule(
            "number_not_ours_to_release",
            "This number is the client's own connection, so it cannot be given back here.",
            remediation=(
                "The client is the subscriber of record with their own operator and "
                "cancels it there. Detach it from the agent instead."
            ),
        )
    if released_at is not None:
        # Already given back. The caller's postcondition holds, so this is success and not
        # a conflict — an offboarding that raises on a step already taken is an offboarding
        # somebody abandons half done.
        return
    await refuse_last_number(session, tenant_id=tenant_id, number_id=number_id, knowingly=knowingly)
    spec = ProvisionedNumber(
        e164=str(e164),
        provider=provider,
        engine_number_ref=engine_number_ref,
        series=series,
    )
    if in_reach:
        elsewhere = holder_name is not None and engine.name not in (holder_name, "fake")
        holder = engine_named(cast(EngineName, holder_name)) if elsewhere else engine
        with acting_on(holder.name):
            await holder.unbind_inbound_number(spec)
            if not keep:
                await holder.release_number(spec)
    else:
        log.warning("number_released_in_record_only", extra={"number_id": str(number_id)})
        renter = renting_carrier(engine_number_ref)
        if not keep and renter is not None and carrier(renter).ready():
            # The platform that answered it is out of reach; our own carrier account, which rents
            # it, is not.
            await give_back_to_carrier(str(e164), engine_number_ref)
    await session.execute(
        text(
            "UPDATE phone_numbers SET released_at = now(), agent_id = NULL, "
            "updated_at = now() WHERE id = :id AND released_at IS NULL"
        ),
        {"id": number_id},
    )
    log.info("number_released", extra={"number_id": str(number_id), "kept": keep})


async def _meter_purchase_month(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    number_id: UUID,
    monthly_rental_usd: Decimal,
    provider: str | None,
) -> None:
    """Record the rental for the month the number was bought in.

    The vendor charges a month at purchase, and `workers/number_rental` meters only the
    numbers still held when it runs: without this, one bought and released the same day is
    never recorded at all. Same price and same ref (`rental_ref(number, month)`) as that run,
    whichever comes first: a number one of our engines rents is metered at the operator-attested
    rent, never at the quote, whose currency the vendor does not say for our account. While none
    is attested nothing is written here; the daily run alarms it and records the month once one is.

    In a savepoint, because the number is already bought: a metering failure (an FX rate we
    cannot read, say) must not roll back the only record that points at the purchase.

    The month is read off the transaction's own `now()`, the instant the rental row is
    stamped with, rather than off this process's clock: two clocks straddling IST
    midnight on the last day would file one month's ref under the other month's date.
    """
    at, month = (
        await session.execute(
            text(f"SELECT now(), to_char(now() AT TIME ZONE '{IST_ZONE}', 'YYYY-MM')")
        )
    ).one()
    subject = number_rent_subject_of(provider)
    try:
        async with session.begin_nested():
            if subject is None:
                await record_number_rental(
                    session,
                    tenant_id=tenant_id,
                    number_id=number_id,
                    month=month,
                    monthly_rental_usd=monthly_rental_usd,
                    provider=provider,
                )
            elif (rent := await attested_cost(session, subject=subject, at=at)) is not None:
                await record_engine_number_rental(
                    session,
                    tenant_id=tenant_id,
                    number_id=number_id,
                    month=month,
                    inr_per_month=rent.value,
                    provider=str(provider),
                )
    except Exception as exc:
        alert(
            "CORE_LOGIC",
            "number_purchase_month_unmetered",
            detail=(
                "a phone number was bought and recorded, but the rental for the month it "
                "was bought in could not be metered. The daily pass records it this month if "
                "the number is still held then, and never revisits a past month."
            ),
            tenant_id=str(tenant_id),
            number_id=str(number_id),
            month=month,
            error=exc.__class__.__name__,
        )


__all__ = ["BoughtNumber", "buy_number", "release_number", "search_numbers"]
