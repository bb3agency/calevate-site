"""What our records say about a client's numbers, on whichever engine holds them.

**WE ARE THE MASTER OF THE ATTACHMENT.** `phone_numbers.agent_id` (or the published inbound
line it is on) says which agent a number belongs to; the engine is told exactly that when the
number is recorded or its agent is published (`agents/service.route_inbound_numbers`). The
wanted state, from our rows (`wanted_attachment`):

* a released or held number, or one bound to no live published agent: nobody answers, nobody
  calls;
* an agent that answers (`inbound`, `both`): it is the number's line;
* an outbound-only agent: it calls out on the number, answering nothing.

**A NUMBER IS PRICED FOR THE CLIENT FROM THE OPERATOR-ATTESTED MONTHLY RATE** (`number_pricing`,
OPERATIONS §2 gate 26), never from the vendor's price. One recorded before a rate was attested
is priced from its next renewal (`price_recorded_number`), never back-charged.

The numbers Calevate's own test calls ring from (`platform_lines`) are never a client's.

Ids and counts in every log line; never a phone number (hard rule 6).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.number_rental import ist_date, rental_period_start, today_ist
from apps.api.campaigns.number_pricing import attested_price_inr
from apps.api.core.logging import get_logger
from apps.api.core.platform_config import committed_value
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session
from apps.api.engine.number_shapes import digits

log = get_logger(__name__)


def answers_calls(
    *,
    engine_number_ref: str | None,
    agent_ref: str | None,
    agent_status: str | None,
    agent_direction: str | None,
    agent_deleted: bool,
    held: bool = False,
) -> bool:
    """Does our record put an answering agent on this number? The engine routes the number to
    exactly the agent `wanted_attachment` names. A held number (D-860) answers nothing."""
    if not engine_number_ref:
        return False
    agent, _calling = wanted_attachment(
        released=held,
        direction=agent_direction,
        status=agent_status,
        engine_agent_ref=agent_ref,
        archived=agent_deleted,
    )
    return agent is not None


def wanted_attachment(
    *,
    released: bool,
    direction: str | None,
    status: str | None,
    engine_agent_ref: str | None,
    archived: bool,
) -> tuple[str | None, str | None]:
    """`(answering agent, calling agent)` as our rows say they should be. See the module docstring.
    `released` is also passed for a held number (D-860): it is still ours, and nobody
    answers it or calls out on it until the hold ends."""
    if released or archived or not engine_agent_ref or status != "live" or direction is None:
        return None, None
    if direction in ("inbound", "both"):
        return engine_agent_ref, None
    return None, engine_agent_ref


_UNPRICED_SQL: Final = (
    "SELECT created_at FROM phone_numbers WHERE id = :id AND client_inr_per_month IS NULL "
    "AND released_at IS NULL FOR UPDATE"
)


def _next_renewal(anchor: date, today: date) -> date:
    """The first renewal date of a number anchored on `anchor` that is after `today`."""
    current = rental_period_start(anchor, today)
    day = today
    while rental_period_start(anchor, day) == current:
        day += timedelta(days=1)
    return day


async def price_recorded_number(session: AsyncSession, *, number_id: UUID) -> bool:
    """Price a RENTED number that was recorded before recording priced it. True if priced.

    The period already under way is not charged: `rental_charged_from` is set to the next
    renewal date, the rule D-665 applied to numbers recorded before client rental existed,
    so a client is never back-charged for a month nobody quoted them. Unpriced while no
    rate is attested — the attestation is the only source a client price may come from.
    """
    recorded_at = (await session.execute(text(_UNPRICED_SQL), {"id": number_id})).scalar()
    if recorded_at is None:
        return False
    price = await attested_price_inr(session)
    if price is None:
        return False
    starts = _next_renewal(ist_date(recorded_at), today_ist())
    await session.execute(
        text(
            "UPDATE phone_numbers SET client_inr_per_month = :inr, engine_owned = true, "
            "rental_charged_from = :starts, updated_at = now() WHERE id = :id"
        ),
        {"inr": price.inr_per_month, "starts": starts, "id": number_id},
    )
    log.info(
        "engine_number_priced",
        extra={"number_id": str(number_id), "charged_from": starts.isoformat()},
    )
    return True


_DIRECTORY: Final = "SELECT id FROM organizations WHERE deleted_at IS NULL ORDER BY id"


async def live_tenants() -> list[UUID]:
    """The directory: the one read under the admin role."""
    async with admin_session() as directory:
        return [UUID(str(t)) for t in (await directory.execute(text(_DIRECTORY))).scalars()]


# --- the numbers Calevate's own test calls ring from ------------------------------------


#: The console settings that name a number Calevate's own test calls ring from.
PLATFORM_LINE_KEYS: Final = ("trial_caller_number", "forwarding_test_second_number")


def trial_number_ref() -> str | None:
    """The shared trial number's digits, or None while the console names none."""
    number = get_settings().trial_caller_number
    return digits(number) if number else None


async def platform_lines(session: AsyncSession) -> frozenset[str]:
    """The digits of every number Calevate's own test calls ring from: the shared free-trial
    number (D-697) and the forwarding test's second number (D-746). Each is lent per test
    call, so none may ever be a client's number.

    Read as committed rather than from this process's settings, which lag a save made on
    another process: a number set as a test line a moment ago must already be refused to a
    client, and one just taken off test use must already be given."""
    numbers = [await committed_value(session, key) for key in PLATFORM_LINE_KEYS]
    return frozenset(digits(str(number)) for number in numbers if number)


async def is_platform_line(session: AsyncSession, *e164_or_refs: str | None) -> bool:
    """Whether any of the given numbers or handles is a platform line."""
    lines = await platform_lines(session)
    return any(value and digits(str(value)) in lines for value in e164_or_refs)


__all__ = [
    "PLATFORM_LINE_KEYS",
    "answers_calls",
    "is_platform_line",
    "live_tenants",
    "platform_lines",
    "price_recorded_number",
    "trial_number_ref",
    "wanted_attachment",
]
