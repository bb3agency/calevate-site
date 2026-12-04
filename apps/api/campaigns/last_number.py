"""A client is never left without a number that answers (D-1099).

The one rule behind every way of giving a number up: the client's own Release, the operator's
release and take-back on both number panels, the New numbers list, Pip's two, and closing the
records of an engine that is gone. It is asked inside the functions that give a number up, so a new
button cannot leave it out.

A number in use goes only while another one answers for the client: one beside it on the same
platform, or one on the platform in use once the client said its callers have it. A number nobody
uses goes freely, and so does every number of a client whose account is closed.

An operator may go past it knowingly, with a confirmation of its own (`last_number_confirmation`),
which no captured or habitual press of an ordinary release carries. A client may not: it writes to
us, or gets its new number first.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.campaigns import new_numbers
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.tenancy.closure import read_closure

LAST_NUMBER_CODE: Final = "number_is_the_last_that_answers"


def last_number_confirmation(tenant_id: UUID, number_id: UUID) -> str:
    """The step-up string of an operator giving a client's last number up knowingly."""
    return f"give_up_last_number:{tenant_id}:{number_id}"


async def left_without(
    session: AsyncSession, *, tenant_id: UUID, giving_up: Collection[UUID]
) -> bool:
    """Would this client's callers reach nobody once these numbers are gone?"""
    held = await new_numbers.held_numbers(session)
    going = [n for n in held if n.id in giving_up and n.in_use]
    if not going:
        return False
    if (await read_closure(session, tenant_id=tenant_id)).is_closed:
        return False
    selected = get_settings().engine
    staying = [n for n in held if n.id not in giving_up]

    def stands_in(one: new_numbers.HeldNumber, gone: new_numbers.HeldNumber) -> bool:
        if one.engine == gone.engine:
            # On a platform we left, our record of who answers is the new platform's: what rings
            # there is what was put to use there.
            return one.answers if one.engine == selected else one.in_use
        return one.answers and one.callers_have_it

    return any(not any(stands_in(one, gone) for one in staying) for gone in going)


async def refuse_last_number(
    session: AsyncSession, *, tenant_id: UUID, number_id: UUID, knowingly: bool
) -> None:
    """Refuse to give up the last number that answers for this client, unless an operator said so
    knowingly. Holds the client's other releases until this one's transaction ends: two asked
    side by side would each find the other number still there."""
    if knowingly:
        return
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"give-up-number:{tenant_id}"},
    )
    if not await left_without(session, tenant_id=tenant_id, giving_up={number_id}):
        return
    others = [n for n in await new_numbers.held_numbers(session) if n.id != number_id]
    if any(n.answers for n in others):
        raise ProblemError.conflict(
            LAST_NUMBER_CODE,
            "Callers do not have the new number yet. They still ring this one.",
            remediation="Wait until the business says its callers have the new number.",
        )
    raise ProblemError.conflict(
        LAST_NUMBER_CODE,
        "This is the last number that answers. Without it, callers reach nobody.",
        remediation="Get the new number first, and tell callers about it.",
    )


__all__ = [
    "LAST_NUMBER_CODE",
    "last_number_confirmation",
    "left_without",
    "refuse_last_number",
]
