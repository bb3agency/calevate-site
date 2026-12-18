"""Pointing a client's number at an agent, and the credit check before a number is bought.

`campaigns/engine_number_purchase.py` buys numbers, in the client's own business name; it
asks `assert_can_afford` before any money moves. `assign_number_to_agent` is the one door
that binds a number to an agent, and so the one place that asks whether the holder is
verified: a number bound to nothing cannot reach a handset in either direction (D-420).

**`direction` IS WHAT THE NUMBER IS FOR AND IS NOT A COMPLIANCE ANSWER.** Who may dial out
is the campaign launch gate's question (KYC and the no-cold-calls pledge, D-692), and no
gate matches a number's series to a campaign since D-775.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import service as agents_service
from apps.api.agents.models import NUMBER_DIRECTIONS
from apps.api.agents.service import InboundRouting
from apps.api.billing.display import display_inr
from apps.api.billing.number_rental import is_prepaid
from apps.api.billing.service import get_balance
from apps.api.billing.trials import trial_billing_active
from apps.api.campaigns.provisioning import assert_holder_verified_for_activation
from apps.api.core.errors import ProblemError
from apps.api.db.ownership import assert_visible

NumberDirection = Literal["inbound", "outbound", "both"]

#: Refused because the wallet cannot cover the first month.
NO_CREDIT_RULE: Final = "number_insufficient_credit"


async def assert_can_afford(session: AsyncSession, *, tenant_id: UUID, amount: Decimal) -> None:
    """Refuse a purchase the wallet cannot cover, BEFORE the vendor is called.

    ONLY FOR A PREPAID ACCOUNT. A managed client is invoiced against a retainer and has no
    wallet, so a balance test would refuse them for a number they are not paying from —
    the reasoning `wallet.read_wallet` gives for taking `prepaid` as an argument rather
    than deriving it.

    It is a PRE-CHECK, not a hold. The first month is debited after the carrier purchase,
    in the transaction that records the number (`collect_number_rental`); checking here
    rather than debiting here is what stops a part-completed purchase — a carrier charged
    and a client with no credit to meet the first month of it — without a reservation
    that would be a second money path for one charge. Skipped in a trial, where the first
    month is not debited at all.
    """
    if not await is_prepaid(session, tenant_id=tenant_id):
        return
    if await trial_billing_active(session, tenant_id=tenant_id):
        return
    balance = await get_balance(session, tenant_id=tenant_id)
    if balance.amount_inr >= amount:
        return
    raise ProblemError.business_rule(
        NO_CREDIT_RULE,
        f"There is not enough credit on this account to cover this number's first month "
        f"({display_inr(amount)}).",
        remediation="Top up, then come back and buy the number. Nothing has been charged.",
    )


_NUMBER_STATE = "SELECT activated_at, released_at FROM phone_numbers WHERE id = :nid FOR UPDATE"


async def assign_number_to_agent(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    number_id: UUID,
    agent_id: UUID | None,
    direction: NumberDirection | None = None,
    onto_line: UUID | None = None,
) -> InboundRouting:
    """Point a number at an agent — the act that makes every other gate mean something.

    `onto_line` is passed only by Inbound when it moves the number onto that line; every
    other caller is refused for a number on an Inbound line (`number_on_inbound_line`,
    D-1008, in `attach_number_to_agent`).

    **THIS IS THE ACTIVATION GATE, AND IT IS HERE BECAUSE THIS IS THE DOOR.** The outbound
    caller ID and the inbound answer are both resolved from `phone_numbers.agent_id`
    (D-420), so a number bound to nothing cannot reach a handset in either direction. An
    unverified holder's number is therefore stopped by refusing this one operation, rather
    than by a flag each dial path has to remember to read.

    It activates rather than merely checking: the holder may have been verified since the
    purchase, and a number that stayed unusable until somebody ran a second job would be a
    seam nobody comes back for. The write is under `FOR UPDATE` on the row, so two tabs
    cannot both decide.

    `agent_id=None` DETACHES, and is deliberately not gated on activation: taking a number
    off an agent is the safe direction, and refusing it would trap a client whose
    verification lapsed with a live binding they cannot remove.

    Every refusal about the AGENT — a neighbour's id, an archived agent, an agent that does
    not answer inbound — belongs to `agents/service.attach_number_to_agent` and is not
    re-implemented here (one way per problem). The one exception is visibility, checked
    first: the activation write and the holder gate below must not run for a neighbour's
    agent id, even though the 404 that follows would roll them back.
    """
    await assert_visible(session, "agent", agent_id)
    row = (await session.execute(text(_NUMBER_STATE), {"nid": number_id})).first()
    if row is None:
        raise ProblemError.not_found("Number")
    activated_at, released_at = row
    if agent_id is not None and released_at is None and activated_at is None:
        # RAISES on an unverified holder, in `provisioning.py` where the other two gates
        # live, so the three refusals a client can meet on a number are written once each.
        await assert_holder_verified_for_activation(session, tenant_id=tenant_id)
        await session.execute(
            text(
                "UPDATE phone_numbers SET activated_at = now(), updated_at = now() "
                "WHERE id = :nid AND activated_at IS NULL"
            ),
            {"nid": number_id},
        )
    if direction is not None:
        assert direction in NUMBER_DIRECTIONS
        await session.execute(
            text("UPDATE phone_numbers SET direction = :dir, updated_at = now() WHERE id = :nid"),
            {"dir": direction, "nid": number_id},
        )
    return await agents_service.attach_number_to_agent(
        session, number_id=number_id, agent_id=agent_id, onto_line=onto_line
    )


__all__ = [
    "NO_CREDIT_RULE",
    "NumberDirection",
    "assert_can_afford",
    "assign_number_to_agent",
]
