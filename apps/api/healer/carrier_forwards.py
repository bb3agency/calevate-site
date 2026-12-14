"""A broken agent's numbers on our own carrier account rung through to the owner's phone, and given
back (D-701, D-1097).

On Bolna the agent-level hold (`agents/service.ForwardsLine`) depends on the broken agent obeying
it. A number Bolna answers on our own Plivo account need not: the phone company is told to ring
the owner before the call reaches Bolna (`engine/carrier_hold.py`), and is told to answer through
Bolna again when the line is given back. Our own loop moves each call as it opens.

Runs inside the caller's `tenant_session`; RLS scopes the numbers read.
"""

from __future__ import annotations

from typing import Final
from uuid import UUID

from calevate_shared.engine_scope import engine_of_handle
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine import carrier_hold
from apps.api.engine.number_shapes import brought_to_bolna_sql

log = get_logger(__name__)

#: The agent's numbers Bolna answers without renting them (`number_shapes.brought_to_bolna_sql`).
#: Such a row is recorded under the platform, never its carrier (`agents.service.number_holder`),
#: and a client's own is among them, so which our Plivo account holds is Plivo's to say
#: (`carrier_hold.hold_number`).
_OWN_NUMBERS_SQL: Final = (
    "SELECT p.id, p.e164, p.engine_number_ref FROM phone_numbers p WHERE p.agent_id = :aid "
    "AND p.released_at IS NULL AND p.provider IN ('bolna', 'plivo') "
    f"AND {brought_to_bolna_sql('p')} "
    "AND p.engine_number_ref IS NOT NULL ORDER BY p.created_at, p.id"
)


def forwards_own_numbers() -> bool:
    """Whether we hold the keys to our own Plivo account. Asked of Plivo whichever carrier Bolna
    is set to dial new calls through: a number stays on the carrier that rents it, and one our
    Plivo account does not hold is left alone."""
    return carrier_hold.ready()


#: What a restore gives back: this agent's numbers, and any of the account's that left a held agent
#: while it was held (moved to another line or agent, or detached). The hold is on the NUMBER at
#: the phone company, so one moved away keeps ringing the old fallback phone, and nothing else
#: lifts it. A number now on another agent the healer holds stays held for that agent.
_TO_RESTORE_SQL: Final = (
    "SELECT p.id, p.e164, p.engine_number_ref FROM phone_numbers p "
    "LEFT JOIN agents a ON a.id = p.agent_id AND a.deleted_at IS NULL "
    "WHERE p.released_at IS NULL AND p.provider IN ('bolna', 'plivo') "
    f"AND {brought_to_bolna_sql('p')} "
    "AND p.engine_number_ref IS NOT NULL AND (p.agent_id = :aid OR a.id IS NULL "
    "OR a.inbound_silence_reason IS DISTINCT FROM :healer) ORDER BY p.created_at, p.id"
)


async def _own_numbers(
    session: AsyncSession, agent_id: UUID, *, restoring: bool = False
) -> list[tuple[UUID, str]]:
    from apps.api.agents.service import INBOUND_SILENCE_HEALER

    rows = (
        await session.execute(
            text(_TO_RESTORE_SQL if restoring else _OWN_NUMBERS_SQL),
            {"aid": agent_id, "healer": INBOUND_SILENCE_HEALER},
        )
    ).all()
    return [
        (UUID(str(r[0])), str(r[1]))
        for r in rows
        if engine_of_handle(str(r[2]), selected=get_settings().engine) == "bolna"
    ]


async def forward_own_numbers(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, phone_e164: str
) -> int:
    """Ring `phone_e164` for every call to this agent's own-account numbers. How many now do. A
    refusal alarms and leaves that number to the agent-level hold, which is in place too."""
    if not forwards_own_numbers():
        return 0
    forwarded = 0
    for number_id, e164 in await _own_numbers(session, agent_id):
        try:
            held = await carrier_hold.hold_number(e164, to=phone_e164)
        except ProblemError as exc:
            alert(
                "CORE_LOGIC",
                "healer_carrier_forward_refused",
                detail=(
                    "the phone company did not take a broken agent's number off to the client's "
                    f"fallback phone ({exc.code}), so its callers depend on the agent handing "
                    "them over, which it may not do."
                ),
                tenant_id=str(tenant_id),
                number_id=str(number_id),
            )
            continue
        forwarded += int(held)
    log.info(
        "healer_carrier_numbers_forwarded",
        extra={"tenant_id": str(tenant_id), "agent_id": str(agent_id), "count": forwarded},
    )
    return forwarded


async def restore_own_numbers(session: AsyncSession, *, tenant_id: UUID, agent_id: UUID) -> int:
    """Give each of this agent's own-account numbers back to the voice platform, with any that
    left a held agent meanwhile (`_TO_RESTORE_SQL`). How many were held. A failure alarms and
    raises: a number left forwarded keeps every caller away from the restored agent, so the line
    is not reported given back."""
    if not carrier_hold.ready():
        return 0
    restored = 0
    for number_id, e164 in await _own_numbers(session, agent_id, restoring=True):
        try:
            restored += int(await carrier_hold.release_number(e164))
        except ProblemError:
            alert(
                "CORE_LOGIC",
                "healer_carrier_forward_not_restored",
                detail=(
                    "a restored agent's number still rings the client's fallback phone, so "
                    "callers do not reach the agent."
                ),
                tenant_id=str(tenant_id),
                number_id=str(number_id),
            )
            raise
    return restored


__all__ = ["forward_own_numbers", "forwards_own_numbers", "restore_own_numbers"]
