"""The phone-number accounts an operator gives a client a number from (D-1097).

Bolna and our own call loop keep every client's numbers in ONE account of ours, so giving a
client a number is either recording one that account already holds and nobody uses, or
buying a new one.

Every account this deployment can reach is offered, not only the selected engine's: a client is
given its number on the next engine BEFORE the switch to it.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.carrier import ENGINE_NUMBER_PROVIDER, engine_holding
from whyb_shared.config import EngineName
from whyb_shared.engine import ProvisionedNumber

from apps.api.agents import service as agents_service
from apps.api.agents.engine_moves import kept_ref
from apps.api.agents.where_it_works import engine_of_holder
from apps.api.billing.number_rental import RentalOutcome, collect_number_rental, ist_date
from apps.api.campaigns.carrier_accounts import read_carrier_account
from apps.api.campaigns.engine_numbers import is_platform_line, platform_lines
from apps.api.campaigns.number_pricing import attested_price_inr
from apps.api.campaigns.provisioning import (
    PURCHASABLE_SERIES,
    number_provisioning_capability,
    number_purchase_available,
)
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.session import number_is_held, tenant_session, untenanted_session
from apps.api.engine import (
    acting_engine_name,
    acting_on,
    engine_named,
    engines_holding_credentials,
    number_holder_in_reach,
)
from apps.api.engine.carrier_refusals import NUMBER_TIED_TO_ACCOUNT, account_refusal
from apps.api.engine.carriers import on_our_plivo
from apps.api.engine.hosted_platform import (
    engine_platform_label,
    incoming_calls_blocked,
    number_buying_place,
)
from apps.api.engine.number_shapes import digits, on_our_carrier, renting_carrier
from apps.api.ops.trial_number import recorded_number_digits

log = get_logger(__name__)

NOT_AUTHORIZED: Final = (
    "Buying here needs our written permission to supply numbers: save its reference in Platform "
    "configuration, Credentials and keys, Number Resale Authorization. Or rent the number in the "
    "carrier's own console, and it shows here."
)
#: Not the client's price, which is always rupees.
RentCurrency = Literal["INR", "USD"]
NOT_SOLD: Final = "This platform sells no numbers."


@dataclass(frozen=True, slots=True)
class NumberAccount:
    """One account of ours that holds phone numbers."""

    engine: EngineName
    label: str
    #: New calls run here now. False: an engine we may move to, or are leaving.
    in_use: bool
    #: Why a new number cannot be bought from this screen, and what to do; None: it can.
    buying_blocked: str | None
    #: Why an incoming call would reach nobody yet; None: it would be answered.
    answering_blocked: str | None
    #: What its rents are stated in; None: the carrier named no currency and nobody has said.
    rent_currency: RentCurrency | None


def rent_currency(engine: str | None) -> RentCurrency | None:
    """The currency a number's rent is stated in by the account that holds it. Plivo's answer
    names none, and an account that rents Indian numbers must be in rupees ("Account currency:
    Must be INR", `own-loop-findings/2026-12-02/plivo/voice-agents_audio-streaming_concepts_
    audio-streaming-guide.md`, India Numbers), so it is rupees unless an operator recorded
    otherwise."""
    if engine == "pipecat":
        return get_settings().plivo_price_list_currency or "INR"
    return "USD"


def clients_buy_on() -> EngineName | None:
    """The engine a client buys its own number on, on its own screen: the one in use, when its
    account sells numbers through its API and we may buy them. None where an operator gets each
    number instead. Reads no vendor."""
    name = acting_engine_name()
    if name not in ENGINE_NUMBER_PROVIDER or number_buying_place(name) is not None:
        return None
    return name if number_purchase_available() else None


def _buying_blocked(engine: EngineName) -> str | None:
    if (place := number_buying_place(engine)) is not None:
        return place
    with acting_on(engine):
        capability = number_provisioning_capability()
    if capability.available:
        return None
    sells = engine_named(engine).capabilities.provisions(PURCHASABLE_SERIES)
    return NOT_AUTHORIZED if sells else NOT_SOLD


def number_accounts() -> list[NumberAccount]:
    """The accounts a number can be given from, the one in use first. Reads no vendor."""
    selected = get_settings().engine
    return [
        NumberAccount(
            engine=cast("EngineName", engine.name),
            label=engine_platform_label(engine),
            in_use=engine.name == selected,
            buying_blocked=_buying_blocked(cast("EngineName", engine.name)),
            answering_blocked=incoming_calls_blocked(engine.name),
            rent_currency=rent_currency(engine.name),
        )
        for engine in engines_holding_credentials()
        if engine.name in ENGINE_NUMBER_PROVIDER
    ]


def account_of(engine: str) -> NumberAccount:
    """The account of `engine`, or a refusal naming what to do."""
    found = next((a for a in number_accounts() if a.engine == engine), None)
    if found is None:
        raise ProblemError(
            kind="validation",
            code="number_account_not_reachable",
            title="That phone-number account is not set up",
            detail="This deployment has no key for the platform that holds these numbers.",
            remediation="Add that platform's key in Platform configuration, then try again.",
        )
    return found


async def free_numbers(
    engine: EngineName, *, moving_for: UUID | None = None
) -> list[ProvisionedNumber]:
    """What the account holds that no client has and our own test calls do not ring from. With
    `moving_for`, that client's numbers on our own carrier account that another platform answers
    now are listed too: recording one here moves it (`record_held_number`)."""
    held = await engine_named(engine).list_engine_numbers()
    taken = await recorded_number_digits()
    if moving_for is not None:
        taken -= await movable_digits(moving_for, to=engine)
    async with untenanted_session() as glob:
        taken |= await platform_lines(glob)
    return [n for n in held if digits(n.e164) not in taken]


async def movable_digits(tenant_id: UUID, *, to: EngineName) -> set[str]:
    """The digits of this client's numbers our own carrier account rents and a platform other
    than `to` answers."""
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text(
                "SELECT e164, engine_number_ref FROM phone_numbers WHERE released_at IS NULL "
                "AND provider <> :here"
            ),
            {"here": ENGINE_NUMBER_PROVIDER[to]},
        )
        return {digits(str(e164)) for e164, handle in rows.all() if renting_carrier(handle)}


@dataclass(frozen=True, slots=True)
class ClientPrice:
    """What the client pays for a number just given to it."""

    #: None while no monthly price is set: nothing is charged until one is.
    inr_per_month: Decimal | None
    first_period: RentalOutcome | None


async def price_from_today(
    session: AsyncSession, *, tenant_id: UUID, number_id: UUID
) -> ClientPrice:
    """Charge the client for `number_id` from today at the price an operator set, in the
    transaction that recorded it. With no price set nothing is charged, and the daily number
    check charges it from its next renewal once one is (`engine_numbers.
    price_recorded_number`)."""
    price = await attested_price_inr(session)
    if price is None:
        return ClientPrice(inr_per_month=None, first_period=None)
    recorded_at = (
        await session.execute(
            text(
                "UPDATE phone_numbers SET client_inr_per_month = :inr, updated_at = now() "
                "WHERE id = :id RETURNING created_at"
            ),
            {"inr": price.inr_per_month, "id": number_id},
        )
    ).scalar_one()
    outcome = await collect_number_rental(
        session,
        tenant_id=tenant_id,
        number_id=number_id,
        recorded_at=recorded_at,
        charged_from=None,
        period_start=ist_date(recorded_at),
        inr_per_month=price.inr_per_month,
    )
    return ClientPrice(inr_per_month=price.inr_per_month, first_period=outcome)


@dataclass(frozen=True, slots=True)
class HeldNumberRecorded:
    number_id: UUID
    #: What the client is charged for it; None for a number somebody else rents, and for one
    #: moved here, which goes on at the price and on the day it had.
    price: ClientPrice | None
    #: The client had it already and another platform answered it: same record, new platform.
    moved: bool = False


async def _who_rents(held: ProvisionedNumber) -> ProvisionedNumber:
    """`held` with who pays for it settled. A platform says only whether IT rents the number; one
    it does not is ours when our own carrier account holds it, and a client's own otherwise."""
    if held.engine_owned is not False or held.engine_number_ref is None:
        return held
    ours = await on_our_plivo(held.e164)
    if ours is None:
        return held
    return held.model_copy(
        update={
            "engine_owned": True,
            "engine_number_ref": on_our_carrier(held.engine_number_ref, "plivo"),
            "account_ref": ours.account_ref,
        }
    )


async def _move_here(
    session: AsyncSession, *, tenant_id: UUID, engine: EngineName, held: ProvisionedNumber
) -> HeldNumberRecorded | None:
    """Have `engine` answer a number this client already has, when our own carrier account rents
    it and another platform answers it now; None when it is no such number.

    The record is kept, with its agent, its line and the day its rent renews, so the client pays
    one rent and is not charged again for a month it has paid."""
    row = (
        await session.execute(
            text(
                "SELECT id, provider, engine_number_ref, agent_id, inbound_line_id, direction "
                "FROM phone_numbers WHERE e164 = :e AND released_at IS NULL FOR UPDATE"
            ),
            {"e": held.e164},
        )
    ).first()
    here = ENGINE_NUMBER_PROVIDER[engine]
    if row is None or row.provider == here or engine_holding(row.provider) is None:
        return None
    renter = renting_carrier(held.engine_number_ref)
    if renter is None or renting_carrier(row.engine_number_ref) not in (None, renter):
        return None
    answered = row.direction != "outbound" and (row.agent_id or row.inbound_line_id) is not None
    if answered and not await _answered_on(
        session, engine=engine, agent_id=row.agent_id, line_id=row.inbound_line_id
    ):
        raise ProblemError.conflict(
            "number_agent_elsewhere",
            "The agent that answers this number does not work on that platform, so its callers "
            "would reach nobody.",
            remediation="Move the agent there first, then the number.",
        )
    left = cast("EngineName", engine_holding(row.provider))
    if left != "pipecat" and number_holder_in_reach(row.provider):
        # Our own loop needs telling nothing: pointing the number at the other platform takes it
        # off us, and taking it off after that would leave it pointing nowhere.
        with acting_on(left):
            await engine_named(left).unbind_inbound_number(
                ProvisionedNumber(
                    e164=held.e164, provider=row.provider, engine_number_ref=row.engine_number_ref
                )
            )
    await session.execute(
        text(
            "UPDATE phone_numbers SET provider = :here, engine_number_ref = :ref, "
            "engine_owned = true, updated_at = now() WHERE id = :id"
        ),
        {"here": here, "ref": held.engine_number_ref, "id": row.id},
    )
    from apps.api.campaigns import new_numbers

    await new_numbers.planned_on(session, tenant_id=tenant_id, engine=engine)
    if answered and (await agents_service.route_number(session, number_id=row.id)).failed:
        # Rolled back: the record goes on naming the platform it named, and both steps repeat.
        raise ProblemError(
            kind="dependency",
            code="number_not_moved",
            title="The number was not moved",
            detail="The platform did not take the number, so nothing was changed here.",
            remediation="Try again now: until it goes through, callers may not be answered.",
        )
    log.info(
        "account_number_moved",
        extra={"tenant_id": str(tenant_id), "number_id": str(row.id), "engine": engine},
    )
    return HeldNumberRecorded(number_id=row.id, price=None, moved=True)


async def _answered_on(
    session: AsyncSession, *, engine: EngineName, agent_id: UUID | None, line_id: UUID | None
) -> bool:
    """Does what answers this number work on `engine`, or still stand there since it moved?"""
    if await engine_of_holder(session, agent_id=agent_id, line_id=line_id) == engine:
        return True
    like = await session.scalar(
        text(
            "SELECT COALESCE((SELECT engine_agent_ref FROM inbound_lines WHERE id = :lid "
            "AND archived_at IS NULL AND published_at IS NOT NULL), "
            "(SELECT engine_agent_ref FROM agents WHERE id = :aid))"
        ),
        {"lid": line_id, "aid": agent_id},
    )
    return like is not None and await kept_ref(session, engine=engine, like=str(like)) is not None


async def _in_another_clients_account(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    engine: EngineName,
    account_ref: str,
    moved_in: bool,
) -> bool:
    """Would this client be given a number that stays in another client's sub-account (D-1126)?
    A number taken back with `keep` stays in the sub-account it was in, under that client's
    papers. Calls on it are placed acting as the sub-account holding it
    (`carriers.line_of_number`), so left there they would go out under the other business's
    application. It may be given when it is already in this client's own sub-account, or when
    `put_in_own_name` will move it into the one this client's accepted papers were filed for
    (the phone company refuses that move for a number still tied to the other's papers)."""
    own = await read_carrier_account(session, tenant_id=tenant_id)
    if own is not None and own.status == "active" and own.vendor_ref == account_ref:
        return False
    from apps.api.campaigns.new_number_papers import account_for

    return not (moved_in and await account_for(session, tenant_id=tenant_id, engine=engine))


async def record_held_number(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    provider: str,
    e164: str,
    series: str,
    direction: str,
    agent_id: UUID | None,
    purpose: str | None,
    under_own_application: bool = False,
) -> HeldNumberRecorded:
    """Give this client a number our account already holds, or have that account answer one the
    client already has on our carrier account (`_move_here`).

    The handle and the rent are read from the account's own list: a hand-typed handle is the
    value most likely to be wrong, and a number the account does not hold answers nobody.
    `under_own_application`: the client bought it under its own application (a purchase whose
    answer was lost, finished by reading it back), so it is in the client's name already and is
    not put under that application again."""
    # Both read this module.
    from apps.api.campaigns import new_number_papers, new_numbers

    engine = engine_holding(provider)
    assert engine is not None
    if await is_platform_line(session, e164):
        raise ProblemError.conflict(
            "engine_number_is_platform_line",
            "WHYB Voice's own test calls ring from this number, so it cannot be given to a client.",
            remediation="Pick another number, or set a different test number first.",
        )
    listed = await engine_named(cast("EngineName", engine)).list_engine_numbers()
    held = next((n for n in listed if n.e164 == e164), None)
    if held is None:
        raise ProblemError.business_rule(
            "engine_number_not_held",
            "This number is not in our account there.",
            remediation="Buy or bring it there first, then record it here.",
        )
    held = await _who_rents(held)
    if (
        moved := await _move_here(
            session, tenant_id=tenant_id, engine=cast("EngineName", engine), held=held
        )
    ) is not None:
        return moved
    if await number_is_held(session, e164):
        # Recording it would be refused too, but only after the client that has it had seen its
        # number put under this one's documents at the phone company.
        raise agents_service.number_taken()
    if held.account_ref is not None and await _in_another_clients_account(
        session,
        tenant_id=tenant_id,
        engine=cast("EngineName", engine),
        account_ref=held.account_ref,
        moved_in=not under_own_application,
    ):
        raise account_refusal(NUMBER_TIED_TO_ACCOUNT)
    if not under_own_application:
        await new_number_papers.put_in_own_name(
            session,
            tenant_id=tenant_id,
            engine=cast("EngineName", engine),
            e164=e164,
            handle=held.engine_number_ref,
        )
    # Every number in our account bills us unless the platform says somebody else rents it.
    ours = held.engine_owned is not False
    # A client's own purchase keeps no rent stated in rupees: the column is dollars, and what a
    # number costs us is the rent an operator attests (`number_supply._meter_purchase_month`).
    in_dollars = not under_own_application or rent_currency(engine) == "USD"
    number_id = await agents_service.provision_number(
        session,
        tenant_id=tenant_id,
        e164=e164,
        series=series,
        agent_id=agent_id,
        provider=provider,
        direction=direction,
        purpose=purpose,
        engine_number_ref=held.engine_number_ref,
        engine_owned=ours,
        monthly_rental_usd=held.monthly_rental_usd if in_dollars else None,
    )
    await new_numbers.given(session, tenant_id=tenant_id, number_id=number_id, engine=engine)
    price = (
        await price_from_today(session, tenant_id=tenant_id, number_id=number_id) if ours else None
    )
    log.info(
        "account_number_recorded",
        extra={"tenant_id": str(tenant_id), "number_id": str(number_id), "engine": engine},
    )
    return HeldNumberRecorded(number_id=number_id, price=price)


async def put_on_first_line(
    *, tenant_id: UUID, number_id: UUID, engine: str, direction: str
) -> str | None:
    """Put a number just given to the client on its first inbound line, since only a line answers
    a number (D-1019), and say which. None for a number that only makes calls, or while the
    client has no line yet.

    A number on a platform new calls do not run on yet is answered there at once when the line
    already works there (one agent being tried on it, or not moved off it). Otherwise it is put on
    the line without telling that platform anything: nothing of this client's is there to answer
    it until the switch, which makes the line there and routes its numbers."""
    from apps.api.inbound import lines
    from apps.api.inbound.publish import onto_first_line

    if direction == "outbound":
        return None
    if engine == get_settings().engine:
        line_id = await onto_first_line(tenant_id=tenant_id, number_id=number_id)
    else:
        async with tenant_session(tenant_id) as session:
            line_id = await lines.first_line(session)
            if line_id is not None:
                await lines.assign_number(session, line_id, number_id)
                if await engine_of_holder(session, line_id=line_id) == engine:
                    await agents_service.route_number(session, number_id=number_id)
    return None if line_id is None else await line_of(tenant_id, number_id)


async def line_of(tenant_id: UUID, number_id: UUID) -> str | None:
    """The inbound line a number is on, by name."""
    async with tenant_session(tenant_id) as session:
        name = await session.scalar(
            text(
                "SELECT l.name FROM phone_numbers n JOIN inbound_lines l "
                "ON l.id = n.inbound_line_id AND l.archived_at IS NULL WHERE n.id = :nid"
            ),
            {"nid": number_id},
        )
    return None if name is None else str(name)


__all__ = [
    "ClientPrice",
    "HeldNumberRecorded",
    "NumberAccount",
    "account_of",
    "clients_buy_on",
    "free_numbers",
    "line_of",
    "movable_digits",
    "number_accounts",
    "price_from_today",
    "put_on_first_line",
    "record_held_number",
    "rent_currency",
]
