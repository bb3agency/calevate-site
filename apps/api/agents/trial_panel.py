"""The free-trial panel a client reads (D-697): one builder, two routes.

`GET /v1/trial` serves it on its own (the header chip, an agent's Try it section), and
`GET /v1/dashboard` carries it so the dashboard's trial card arrives with the rest of the
dashboard instead of in a second round trip after it (D-787).

Dates, counts and sentences only; no cost, no number of ours, no vendor name.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.paid_test_calls import read_paid_test_access, shared_test_line_ready
from apps.api.agents.trial_calls import (
    NOT_READY_REASON,
    NOT_READY_RULE,
    TEST_CALL_ENGINES,
    trial_calling_ready,
)
from apps.api.compliance.outbound_pledge import pledge_blocker
from apps.api.compliance.trial_access import TRIAL_REFUSALS, read_trial_access
from apps.api.core.settings import get_settings
from apps.api.engine import acting_engine_name


class TrialPanelOut(BaseModel):
    """The trial as its own client reads it. `on_trial` false means the trial fields do not
    apply: the account has paid (then `paid_test_calls` carries its own test calls), or was
    never given a trial."""

    model_config = ConfigDict(extra="forbid")

    on_trial: bool
    #: The account has paid (D-859): its test calls ring from its own number, or before it has
    #: one from the shared trial line, and are billed. The panel shows today's test calls and
    #: the limits, never trial copy. `on_trial` is then false.
    paid_test_calls: bool = False
    #: `active`, `expired` or `stopped`; null when not on a trial.
    status: str | None = None
    ends_at: datetime | None = None
    days_remaining: int | None = None
    #: The free test-call minutes, used and left. Null on a trial with no minutes cap.
    free_minutes: int | None = None
    minutes_used: int = 0
    minutes_left: int | None = None
    calls_today: int = 0
    daily_cap: int = 0
    #: The longest one test call may run, in seconds. For a paying account this is the shared
    #: number's limit; from its own number see `own_number_max_call_seconds`.
    max_call_seconds: int = 0
    #: A paying account only: the most a test call from its own number may run, in seconds. Each
    #: agent's own longest-call setting applies up to this (D-904). Null otherwise.
    own_number_max_call_seconds: int | None = None
    #: A paying account only: whether a shared Calevate number is set for test calls. When it
    #: is not, test calls ring only from the account's own numbers.
    shared_line: bool = False
    #: A paying account only: no shared number and no number of its own, so a test call needs a
    #: number first (the screen offers getting one).
    needs_number: bool = False
    #: Whether the no-cold-calls pledge is accepted; a test call needs it.
    pledge_accepted: bool = False
    #: Whether a test call can be placed now, and the sentence that says why not.
    can_call: bool = False
    blocked_reason: str | None = None
    #: The rule behind `blocked_reason`, so the screen can offer that refusal's own way on
    #: (`trial_calling_not_ready`: type to the agent instead) rather than parse the sentence.
    blocked_rule: str | None = None
    #: Why an agent that only answers calls cannot be switched on to take them during the
    #: trial, for the line beside its locked "Taking calls" switch (D-853). The same
    #: sentence `publish_agent` refuses with, so the screen and the refusal cannot differ.
    answering_locked_reason: str | None = None


async def read_trial_panel(session: AsyncSession, *, tenant_id: UUID) -> TrialPanelOut:
    """This tenant's trial panel; one indexed read when the account is not on a trial."""
    now = datetime.now(UTC)
    access = await read_trial_access(session, tenant_id=tenant_id, at=now)
    if access is None:
        return await _paid_panel(session, tenant_id=tenant_id, at=now)
    unpledged = await pledge_blocker(session, tenant_id=tenant_id)
    blocker: tuple[str, str] | None = None
    if not trial_calling_ready():
        blocker = (NOT_READY_RULE, NOT_READY_REASON)
    elif access.blocker is not None:
        blocker = access.blocker
    elif unpledged is not None:
        blocker = unpledged
    return TrialPanelOut(
        on_trial=True,
        status=access.trial.status,
        ends_at=access.trial.ends_at,
        days_remaining=access.trial.days_remaining(at=now),
        free_minutes=access.trial.free_minutes,
        minutes_used=access.minutes_used,
        minutes_left=access.minutes_left,
        calls_today=access.calls_today,
        daily_cap=access.daily_cap,
        max_call_seconds=access.call_seconds,
        pledge_accepted=unpledged is None,
        can_call=blocker is None,
        blocked_reason=blocker[1] if blocker else None,
        blocked_rule=blocker[0] if blocker else None,
        answering_locked_reason=TRIAL_REFUSALS["inbound"][1],
    )


#: Does this account hold a number it can call out from? Read under the tenant's RLS.
_CALLS_OUT_FROM_SQL: Final = (
    "SELECT EXISTS (SELECT 1 FROM phone_numbers WHERE released_at IS NULL "
    "AND engine_number_ref IS NOT NULL AND direction IN ('outbound', 'both'))"
)

NEEDS_NUMBER_RULE: Final = "test_call_needs_number"
NEEDS_NUMBER_REASON: Final = "Get a phone number first. Test calls ring from your number."


async def _paid_panel(session: AsyncSession, *, tenant_id: UUID, at: datetime) -> TrialPanelOut:
    """A paid account's test calls (D-859), or the empty panel for an account that has
    neither paid nor a trial."""
    paid = await read_paid_test_access(session, tenant_id=tenant_id, at=at)
    if paid is None or acting_engine_name() not in TEST_CALL_ENGINES:
        return TrialPanelOut(on_trial=False)
    unpledged = await pledge_blocker(session, tenant_id=tenant_id)
    shared = shared_test_line_ready()
    has_number = bool((await session.execute(text(_CALLS_OUT_FROM_SQL))).scalar())
    needs_number = not shared and not has_number
    blocker: tuple[str, str] | None = None
    if paid.blocker is not None:
        blocker = paid.blocker
    elif needs_number:
        blocker = (NEEDS_NUMBER_RULE, NEEDS_NUMBER_REASON)
    elif unpledged is not None:
        blocker = unpledged
    return TrialPanelOut(
        on_trial=False,
        paid_test_calls=True,
        calls_today=paid.calls_today,
        daily_cap=paid.daily_cap,
        max_call_seconds=paid.max_call_seconds,
        own_number_max_call_seconds=get_settings().own_number_test_max_seconds,
        shared_line=shared,
        needs_number=needs_number,
        pledge_accepted=unpledged is None,
        can_call=blocker is None,
        blocked_reason=blocker[1] if blocker else None,
        blocked_rule=blocker[0] if blocker else None,
    )


__all__ = ["TrialPanelOut", "read_trial_panel"]
