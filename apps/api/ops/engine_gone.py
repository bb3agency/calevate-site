"""An engine that will never answer again, taken out of our records (D-1097).

Leaving an engine normally clears up after itself: what a moved agent left there goes once its
last call and its last number have gone (`agents/engine_moves`). When the vendor has closed, or
our account there has, nobody can be asked any more and those leftovers would stay for good: a
client paying for a number nobody can answer, a document still counted as held, an engine agent
every silence tries to reach.

So an operator says the engine is gone, and everything of it is closed in OUR records: the
routes, the knowledge claims, the test holders and the numbers, which stops their monthly
charge. No vendor call is made, then or later: the engine goes on the `closed_engines` setting,
so a key still saved does not keep our checks asking it (`engine.in_reach`). Refused while any
agent works there, because its callers would reach nobody: it is moved first.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Final
from uuid import UUID

from calevate_shared.carrier import ENGINE_NUMBER_PROVIDER
from calevate_shared.config import EngineName
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.campaigns.last_number import LAST_NUMBER_CODE, left_without
from apps.api.campaigns.number_holds import close_holds_of_released_numbers
from apps.api.compliance.audit import write_audit
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.platform_config import committed_value
from apps.api.core.settings import get_settings
from apps.api.db.result import rowcount_of
from apps.api.db.session import admin_session, tenant_session
from apps.api.engine.acting import handle_pattern
from apps.api.engine.number_shapes import listed_handle
from apps.api.ops.config_service import current_revision, set_value
from apps.api.reliability.service import enqueue_outbox

log = get_logger(__name__)

#: Every organization, erased ones included: an erased account's numbers are still recorded.
_DIRECTORY: Final = text("SELECT id FROM organizations ORDER BY id")

_LEFT_SQL: Final = text(
    "SELECT (SELECT count(*) FROM agents WHERE engine_agent_ref ~ :mine AND deleted_at IS NULL "
    "AND archived_at IS NULL AND status IN ('live', 'paused')) "
    "+ (SELECT count(*) FROM inbound_lines WHERE engine_agent_ref ~ :mine "
    "AND archived_at IS NULL AND published_at IS NOT NULL) "
    "+ (SELECT count(*) FROM campaigns WHERE engine_agent_ref ~ :mine AND archived_at IS NULL "
    "AND status IN ('running', 'paused')), "
    "(SELECT count(*) FROM engine_agent_routes WHERE engine = :engine AND active), "
    "(SELECT count(*) FROM phone_numbers WHERE provider = :provider AND released_at IS NULL)"
)

_CLOSE_ROUTES: Final = text(
    "UPDATE engine_agent_routes SET active = false, updated_at = now() "
    "WHERE engine = :engine AND active"
)
_CLOSE_NUMBERS: Final = text(
    "UPDATE phone_numbers SET released_at = now(), agent_id = NULL, updated_at = now() "
    "WHERE provider = :provider AND released_at IS NULL"
)
_NUMBERS_HERE: Final = text(
    "SELECT id FROM phone_numbers WHERE provider = :provider AND released_at IS NULL"
)
#: Numbers the engine answers and our own carrier account rents: closing their records would leave
#: us paying for numbers no client has.
_OUR_CARRIERS: Final = text(
    "SELECT engine_number_ref FROM phone_numbers WHERE provider = :provider AND released_at IS NULL"
)
#: Handles no caller reaches: drafts' test holders, test copies, ended campaigns. A publish
#: that found one would try to update an agent on an engine that is not there.
_FORGET: Final = (
    text("DELETE FROM agent_test_copies WHERE engine_agent_ref ~ :mine"),
    text("UPDATE agents SET engine_agent_ref = NULL WHERE engine_agent_ref ~ :mine"),
    text("UPDATE inbound_lines SET engine_agent_ref = NULL WHERE engine_agent_ref ~ :mine"),
    text("UPDATE campaigns SET engine_agent_ref = NULL WHERE engine_agent_ref ~ :mine"),
    text(
        "UPDATE prompt_experiment_variants SET engine_agent_ref = NULL "
        "WHERE engine_agent_ref ~ :mine"
    ),
)


@dataclass(frozen=True, slots=True)
class Left:
    """What our records still say is on an engine."""

    #: Agents, live lines and going campaigns whose calls run there.
    working: int = 0
    #: Engine agents, those working included.
    routes: int = 0
    numbers: int = 0

    def __add__(self, other: Left) -> Left:
        return Left(*(getattr(self, f.name) + getattr(other, f.name) for f in fields(self)))


async def _accounts() -> list[UUID]:
    """The directory: the one read under the admin role."""
    async with admin_session() as directory:
        return [UUID(str(t)) for t in (await directory.execute(_DIRECTORY)).scalars()]


def _params(engine: EngineName) -> dict[str, Any]:
    return {
        "engine": engine,
        "mine": handle_pattern(engine),
        "provider": ENGINE_NUMBER_PROVIDER.get(engine),
    }


async def _left_in(session: AsyncSession, engine: EngineName) -> Left:
    row = (await session.execute(_LEFT_SQL, _params(engine))).one()
    return Left(*(int(value) for value in row))


async def what_is_left(engine: EngineName) -> Left:
    """Every account's, each read in its own session."""
    total = Left()
    for tenant_id in await _accounts():
        async with tenant_session(tenant_id) as session:
            total += await _left_in(session, engine)
    return total


def _refuse_if_working(label: str, left: Left) -> None:
    if left.working:
        raise ProblemError.conflict(
            "engine_still_works",
            f"Agents still work on {label}, so their callers would reach nobody.",
            remediation="Move every agent to the engine in use first.",
        )


async def clients_left(engine: EngineName) -> int:
    """Open clients whose callers would reach nobody once these numbers are closed, by the rule of
    every release (`campaigns/last_number`)."""
    provider = ENGINE_NUMBER_PROVIDER.get(engine)
    count = 0
    for tenant_id in await _accounts():
        async with tenant_session(tenant_id) as session:
            going = (await session.scalars(_NUMBERS_HERE, {"provider": provider})).all()
            count += bool(going) and await left_without(
                session, tenant_id=tenant_id, giving_up=set(going)
            )
    return count


async def _numbers_we_still_rent(engine: EngineName) -> int:
    """How many numbers of `engine` we would go on renting from the phone company without it."""
    provider = ENGINE_NUMBER_PROVIDER.get(engine)
    count = 0
    for tenant_id in await _accounts():
        async with tenant_session(tenant_id) as session:
            handles = (await session.scalars(_OUR_CARRIERS, {"provider": provider})).all()
        count += sum(listed_handle(str(h)) != h for h in handles if h)
    return count


async def _closed_now(session: AsyncSession) -> tuple[set[str], int]:
    """The engines said to be gone as committed now, with the revision they were read at.

    Not `get_settings()`: that is this process's last refresh, seconds behind a save another
    process has just committed, and a list rebuilt from it would put back an engine that was
    just used again, or drop one that was just said to be gone. The revision is read first,
    so a save landing between the two reads fails `set_value`'s check instead of being
    overwritten."""
    revision = await current_revision(session, "closed_engines")
    names = set(str(await committed_value(session, "closed_engines") or "").split(","))
    return names - {""}, revision


async def _store_closed(
    session: AsyncSession, names: set[str], *, revision: int, actor_id: UUID, note: str
) -> None:
    """Write which engines are gone, in the request's transaction."""
    await set_value(
        session,
        key="closed_engines",
        value=",".join(sorted(names)),
        note=note,
        actor_id=actor_id,
        expected_revision=revision,
    )


async def stop_asking(session: AsyncSession, engine: EngineName, *, actor_id: UUID) -> None:
    """Nothing of ours asks this engine again, though a key to it may still be saved: the vendor
    would never answer, and each check would raise its alarm for ever."""
    names, revision = await _closed_now(session)
    await _store_closed(
        session, names | {engine}, revision=revision, actor_id=actor_id, note="This engine is gone"
    )


async def ask_again(session: AsyncSession, engine: EngineName, *, actor_id: UUID) -> bool:
    """An engine said to be gone is used again. False when nobody had said so. Bolna runs our
    calls on the keys it holds for us, and was sent none saved meanwhile."""
    names, revision = await _closed_now(session)
    if engine not in names:
        return False
    if engine == "bolna":
        await enqueue_outbox(session, job="push_bolna_keys", payload={"key": ""})
    await _store_closed(
        session, names - {engine}, revision=revision, actor_id=actor_id, note="Used again"
    )
    return True


async def close_records(
    engine: EngineName, *, label: str, actor: Principal, ip: str | None, knowingly: bool = False
) -> Left:
    """Close everything of `engine` in our records, one account at a time, and say what was
    closed. Pressing again finishes one that was interrupted and changes nothing else."""
    if engine == get_settings().engine:
        raise ProblemError.conflict(
            "engine_in_use",
            f"{label} is the engine in use.",
            remediation="Switch to another engine first.",
        )
    _refuse_if_working(label, await what_is_left(engine))
    if ours := await _numbers_we_still_rent(engine):
        raise ProblemError.conflict(
            "engine_answers_our_numbers",
            f"{label} answers {ours} number{'s' if ours > 1 else ''} we rent from our own phone "
            "company, and closing the record would not end that rent.",
            remediation="On each client's Numbers page, move the number to the engine in use, or "
            "release it.",
        )
    if not knowingly and (alone := await clients_left(engine)):
        raise ProblemError.conflict(
            LAST_NUMBER_CODE,
            f"{alone} client{'s have' if alone > 1 else ' has'} no other number that answers, so "
            "their callers would reach nobody.",
            remediation="Give each its new number first, and have its callers told.",
        )
    params = _params(engine)
    closed = Left()
    for tenant_id in await _accounts():
        async with tenant_session(tenant_id) as session:
            # Asked again here: an agent moved back since the count above keeps its calls.
            _refuse_if_working(label, await _left_in(session, engine))
            routes = rowcount_of(await session.execute(_CLOSE_ROUTES, params))
            numbers = rowcount_of(await session.execute(_CLOSE_NUMBERS, params))
            for forget in _FORGET:
                await session.execute(forget, params)
            if numbers:
                await close_holds_of_released_numbers(session)
                await write_audit(
                    session,
                    action="number.released",
                    actor=actor,
                    tenant_id=tenant_id,
                    object_type="engine",
                    object_id=engine,
                    ip=ip,
                    summary={"numbers": numbers, "reason": "engine_gone", "last": str(knowingly)},
                )
        closed += Left(routes=routes, numbers=numbers)
    log.warning(
        "engine_records_closed",
        extra={"engine": engine, "routes": closed.routes, "numbers": closed.numbers},
    )
    return closed


__all__ = ["Left", "ask_again", "clients_left", "close_records", "stop_asking", "what_is_left"]
