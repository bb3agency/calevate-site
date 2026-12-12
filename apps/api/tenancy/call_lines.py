"""How many calls one client may have at once (founder decision F7, 12 Oct 2026).

An operator sets it per client on the admin client page, and a paying client may raise its own
to four while the platform's shared ceiling has room (W6.6, `raise_call_lines_self_serve`);
`organizations.call_lines` NULL is WHYB Voice's default: 2 for a paying client, 1 on a free trial.

Every client shares one voice-platform account, so nothing at the engine holds a client to its
number: WHYB Voice enforces it. A free trial's calls are counted by the dial gate
(`compliance/service.check_dispatch`), which refuses one more with `call_lines_busy`; a paying
client's are counted in each dial's own intent transaction (`hold_account_line`). A raise
therefore holds the moment it is saved, and closes the client's open request in that
transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Final, Literal
from uuid import UUID

from whyb_shared.config import Settings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.trial_access import restricting_trial, trial_line_horizon
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.engine.dial_lines import ENGINE_LINE_HORIZON, engine_concurrency_cap
from apps.api.tenancy.call_line_requests import LineRequest, ask_for_more, close_on_raise
from apps.api.tenancy.models import CALL_LINES_MAX, CALL_LINES_MIN

log = get_logger(__name__)

#: WHYB Voice's defaults (F7): a paying client two calls at once, a free trial one.
PAID_CALL_LINES_DEFAULT: Final = 2
TRIAL_CALL_LINES_DEFAULT: Final = 1

CALL_LINES_BUSY_RULE: Final = "call_lines_busy"

#: A call row in one of these holds a line until it ends (`agents/service._hold_trial_line`).
_LIVE_STATUSES: Final = ["queued", "ringing", "in_progress"]


@dataclass(frozen=True, slots=True)
class CallLines:
    #: The number in force.
    lines: int
    #: The operator's choice, or None for WHYB Voice's default.
    chosen: int | None
    on_trial: bool
    source: Literal["organization", "platform"]


async def read_call_lines(session: AsyncSession, *, tenant_id: UUID) -> CallLines:
    """The client's calls at once, in its tenant session. An organization that does not
    exist is a 404, never WHYB Voice's default."""
    row = (
        await session.execute(
            text("SELECT call_lines FROM organizations WHERE id = :tid"),
            {"tid": tenant_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Business")
    chosen = row[0]
    on_trial = await restricting_trial(session, tenant_id=tenant_id) is not None
    source: Literal["organization", "platform"] = "organization"
    if chosen is not None:
        lines = int(chosen)
    else:
        lines = TRIAL_CALL_LINES_DEFAULT if on_trial else PAID_CALL_LINES_DEFAULT
        source = "platform"
    return CallLines(lines, None if chosen is None else int(chosen), on_trial, source)


def refuse_call_lines_out_of_range(lines: int | None) -> None:
    if lines is None or CALL_LINES_MIN <= lines <= CALL_LINES_MAX:
        return
    raise ProblemError(
        kind="validation",
        code="call_lines_out_of_range",
        title="Calls at once is out of range",
        detail=f"A client can have {CALL_LINES_MIN} to {CALL_LINES_MAX} calls at once.",
        remediation=(
            f"Choose {CALL_LINES_MIN}-{CALL_LINES_MAX}, or clear it to use the default "
            f"({PAID_CALL_LINES_DEFAULT} for a paying client, {TRIAL_CALL_LINES_DEFAULT} on a "
            "free trial)."
        ),
        fields=[
            {
                "field": "call_lines",
                "rule": "out_of_range",
                "message": f"Must be {CALL_LINES_MIN}-{CALL_LINES_MAX}, or null for the default.",
            }
        ],
    )


async def set_call_lines(
    session: AsyncSession, *, tenant_id: UUID, lines: int | None, admin_id: UUID | None = None
) -> tuple[CallLines, bool, LineRequest | None]:
    """Set the client's calls at once (None: WHYB Voice's default). A raise above what the
    client had when it asked closes its open request in this transaction. Answers the state,
    whether it moved, and the request it closed."""
    refuse_call_lines_out_of_range(lines)
    row = (
        await session.execute(
            text(
                "SELECT call_lines FROM organizations WHERE id = :tid AND deleted_at IS NULL "
                "FOR UPDATE"
            ),
            {"tid": tenant_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Business")
    before = await read_call_lines(session, tenant_id=tenant_id)
    moved = row[0] != lines
    if moved:
        await session.execute(
            text("UPDATE organizations SET call_lines = :n, updated_at = now() WHERE id = :tid"),
            {"n": lines, "tid": tenant_id},
        )
    after = await read_call_lines(session, tenant_id=tenant_id)
    closed = None
    if after.lines != before.lines:
        closed = await close_on_raise(
            session, tenant_id=tenant_id, lines_in_force=after.lines, admin_id=admin_id
        )
    log.info(
        "call_lines_set",
        extra={
            "tenant_id": str(tenant_id),
            "lines": after.lines,
            "moved": moved,
        },
    )
    return after, moved, closed


#: The most calls at once a paying client may give itself from the Phone number screen
#: (W6.6, BIZ P-4): one or two above the default, at no fee, while the shared pool has room.
SELF_SERVE_LINES_MAX: Final = 4
#: The share of the voice platform's simultaneous-call ceiling past which a raise waits for
#: an operator instead: every client draws on that one ceiling.
SELF_SERVE_POOL_SHARE: Final = Decimal("0.8")

SelfServeRefusal = Literal["on_trial", "above_self_serve", "pool_busy"]


@dataclass(frozen=True, slots=True)
class SelfServeRoom:
    """Whether this client may raise its own lines to `up_to` now, and if not, why."""

    lines: int
    up_to: int
    refusal: SelfServeRefusal | None


def account_ceiling(settings: Settings | None = None) -> int:
    """The simultaneous calls the voice platform gives our whole account: the engine's own
    ceiling, or the carrier's on an engine without one."""
    cfg = settings or get_settings()
    cap = engine_concurrency_cap(cfg)
    return cfg.carrier_concurrency if cap is None else cap


def pool_has_room(*, committed_elsewhere: int, wanted: int, ceiling: int) -> bool:
    """Would every client's calls at once, with this one at `wanted`, stay under the share
    of the ceiling self-serve may fill? Pure, for the test of the boundary."""
    return Decimal(committed_elsewhere + wanted) < SELF_SERVE_POOL_SHARE * ceiling


async def committed_call_lines() -> int:
    """Calls at once every client with a published agent holds (`committed_call_lines`,
    migration c2d8e4a1f6b9), each organization read under its own policy. Run in a session
    with no tenant: the function walks every client's agent routes, which a tenant session
    sees only its own of. Open it BEFORE the caller's tenant session, not inside it."""
    async with untenanted_session() as session:
        return int(
            (
                await session.execute(
                    text("SELECT committed_call_lines(:paid)"), {"paid": PAID_CALL_LINES_DEFAULT}
                )
            ).scalar_one()
        )


async def self_serve_room(
    session: AsyncSession, *, tenant_id: UUID, wanted: int, committed: int
) -> SelfServeRoom:
    """Can this client raise itself to `wanted` calls at once now? Tenant session;
    `committed` is `committed_call_lines()`, which counts this client too once it has a
    published agent."""
    state = await read_call_lines(session, tenant_id=tenant_id)
    up_to = max(state.lines, SELF_SERVE_LINES_MAX)
    counted = (
        await session.execute(
            text("SELECT 1 FROM engine_agent_routes WHERE tenant_id = :tid AND active LIMIT 1"),
            {"tid": tenant_id},
        )
    ).first()
    elsewhere = committed - (state.lines if counted is not None else 0)
    refusal: SelfServeRefusal | None = None
    if state.on_trial:
        refusal = "on_trial"
    elif wanted > SELF_SERVE_LINES_MAX:
        refusal = "above_self_serve"
    elif not pool_has_room(committed_elsewhere=elsewhere, wanted=wanted, ceiling=account_ceiling()):
        refusal = "pool_busy"
    return SelfServeRoom(lines=state.lines, up_to=up_to, refusal=refusal)


#: What the client is told when a raise waits for an operator, by refusal.
SELF_SERVE_REFUSALS: Final[dict[SelfServeRefusal, str]] = {
    "on_trial": "A free trial has one call at a time. Once you pay, you can add more.",
    "above_self_serve": (
        f"More than {SELF_SERVE_LINES_MAX} at once is set up by our team. We have asked them."
    ),
    "pool_busy": (
        "Lines are busy across our service, so our team will add this one. We have asked them."
    ),
}


@dataclass(frozen=True, slots=True)
class SelfServeOutcome:
    #: `raised`: applied now; `queued`: an operator was asked (the open request).
    outcome: Literal["raised", "queued"]
    lines: CallLines
    request: LineRequest | None
    #: Why it was queued, in the client's words; None when raised.
    reason: str | None


async def raise_call_lines_self_serve(
    session: AsyncSession, *, tenant_id: UUID, user_id: UUID, wanted: int, committed: int
) -> SelfServeOutcome:
    """The client's own raise (W6.6). Within `SELF_SERVE_LINES_MAX` and while the shared pool
    has room, it is applied at once through the writer an operator uses (`set_call_lines`).
    Above that, or with the pool nearly spoken for, it becomes a request an operator answers
    (`call_line_requests.ask_for_more`). A trial is refused."""
    before = await read_call_lines(session, tenant_id=tenant_id)
    if wanted <= before.lines:
        raise ProblemError(
            kind="validation",
            code="call_lines_not_a_raise",
            title="Choose more calls than you have now",
            detail=f"You have {before.lines} now.",
        )
    refuse_call_lines_out_of_range(wanted)
    room = await self_serve_room(session, tenant_id=tenant_id, wanted=wanted, committed=committed)
    if room.refusal == "on_trial":
        raise ProblemError(
            kind="business_rule",
            code=f"call_lines_self_serve_{room.refusal}",
            title="You can't add a line right now",
            detail=SELF_SERVE_REFUSALS[room.refusal],
        )
    if room.refusal is not None:
        request, _created = await ask_for_more(
            session,
            tenant_id=tenant_id,
            user_id=user_id,
            lines_now=before.lines,
            on_trial=False,
            wanted=wanted,
            note=None,
        )
        return SelfServeOutcome("queued", before, request, SELF_SERVE_REFUSALS[room.refusal])
    after, _moved, closed = await set_call_lines(session, tenant_id=tenant_id, lines=wanted)
    return SelfServeOutcome("raised", after, closed, None)


async def calls_in_progress(
    session: AsyncSession, *, tenant_id: UUID, horizon: timedelta | None = None
) -> int:
    """This client's calls holding a line now. A row whose end was never reported stops
    counting at `horizon`, by default `trial_line_horizon()` (the longest test call plus a
    margin), so a lost delivery cannot hold a line for good."""
    return int(
        (
            await session.execute(
                text(
                    "SELECT count(*) FROM calls WHERE tenant_id = :tid "
                    "AND status = ANY(:statuses) "
                    "AND created_at > now() - make_interval(secs => :horizon)"
                ),
                {
                    "tid": tenant_id,
                    "statuses": _LIVE_STATUSES,
                    "horizon": (horizon or trial_line_horizon()).total_seconds(),
                },
            )
        ).scalar_one()
    )


def call_lines_busy_reason(lines: int) -> str:
    calls = "call" if lines == 1 else "calls"
    return (
        f"This account can have {lines} {calls} at once, and that many are in progress. "
        "Try again when a call ends."
    )


async def hold_account_line(session: AsyncSession, *, tenant_id: UUID) -> None:
    """Refuse a paying client's dial past its calls at once. In the dial's intent transaction,
    after `_hold_engine_line` took the lock every dial takes, so two dials cannot both be the
    last; from commit the intent row is the hold. The number is calls at once, not calls
    placed."""
    lines = (await read_call_lines(session, tenant_id=tenant_id)).lines
    in_progress = await calls_in_progress(session, tenant_id=tenant_id, horizon=ENGINE_LINE_HORIZON)
    if in_progress < lines:
        return
    log.info(
        "dial_refused_call_lines_busy",
        extra={"tenant_id": str(tenant_id), "lines": lines, "in_progress": in_progress},
    )
    # A conflict, not a transient failure: it is the client's own number, so no alarm.
    raise ProblemError.conflict(
        CALL_LINES_BUSY_RULE,
        call_lines_busy_reason(lines),
        remediation="Try again when a call ends.",
    )


async def call_lines_blocker(session: AsyncSession, *, tenant_id: UUID) -> tuple[str, str] | None:
    """`(rule, reason)` when a free-trial account already has as many calls in progress as it
    may hold, else None. A paying client's cap is held at the dial (`hold_account_line`)."""
    lines = await read_call_lines(session, tenant_id=tenant_id)
    if not lines.on_trial:
        return None
    in_progress = await calls_in_progress(session, tenant_id=tenant_id)
    if in_progress < lines.lines:
        return None
    log.info(
        "dial_refused_call_lines_busy",
        extra={"tenant_id": str(tenant_id), "lines": lines.lines, "in_progress": in_progress},
    )
    return CALL_LINES_BUSY_RULE, call_lines_busy_reason(lines.lines)


__all__ = [
    "CALL_LINES_BUSY_RULE",
    "PAID_CALL_LINES_DEFAULT",
    "SELF_SERVE_LINES_MAX",
    "SELF_SERVE_POOL_SHARE",
    "SELF_SERVE_REFUSALS",
    "TRIAL_CALL_LINES_DEFAULT",
    "CallLines",
    "SelfServeOutcome",
    "SelfServeRefusal",
    "SelfServeRoom",
    "account_ceiling",
    "call_lines_blocker",
    "call_lines_busy_reason",
    "calls_in_progress",
    "committed_call_lines",
    "hold_account_line",
    "pool_has_room",
    "raise_call_lines_self_serve",
    "read_call_lines",
    "refuse_call_lines_out_of_range",
    "self_serve_room",
    "set_call_lines",
]
