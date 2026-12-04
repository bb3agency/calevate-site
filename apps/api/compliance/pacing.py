"""How often one person may be rung by one account (D-1046).

Two limits, both counted from `calls` rather than from a table of their own, because a call
row is the one record every dial path already writes before the phone can ring
(`agents.service.dispatch_call`'s intent row):

* **Calls to one person in 24 hours** (`person_daily_call_cap`, default 3). Asked by the dial
  gate (`compliance.service.check_dispatch`) on every outbound path: campaigns, a new lead's
  first call, call-backs, follow-ups, Make a call, Pip's calls. Rolling rather than per IST
  day, so a person rung three times at 8 PM is not rung three more at 9 AM. Transient: it
  lifts when the oldest of those calls is 24 hours old, and the refusal carries that instant
  so a campaign contact waits exactly that long instead of being settled.
* **Skip people another campaign reached recently** (`campaigns.skip_recent_days`, default 7,
  NULL = off). Asked by the campaign dispatcher only, because it is the campaign's setting:
  a call that reached the person from anywhere but this campaign in the last N days holds
  the contact until N days after that call. The campaign's own earlier tries do not count,
  or its retry ladder would hold itself.

Both are per account. RLS scopes the read to the tenant, and the tenant id is in the WHERE
clause as well so the index's leading column is used; one account never learns how often
another rang a number.

What counts. A dial with a `not_placed_reason` proved nothing rang (`calevate_shared.events`),
so it is not counted by either, as the daily test-call caps do not count one. Inbound calls are
never counted. For the campaign skip, an attempt nobody answered (`no_answer`, `busy`,
`voicemail`) is not "reached": otherwise a "call the people we did not reach" duplicate of a
campaign would wait a week to call anyone, and unanswered rings are bounded by the 24-hour
cap already. Test calls are not counted for the skip either: an owner who rang their own
number to hear the agent is not then skipped by their own campaign.

Not a limit but asked beside them: whether a call with the person is on now
(`person_on_a_call`), on every path, because one person can be due from two at once.

Two dials to one number gated in the same instant both pass the gate, whose reads and the
dial's row are separate transactions. `hold_person` closes that: it asks `person_on_a_call`
again in the transaction that writes the row, one dial per person at a time, so the second
meets the first's row. That also keeps the pair from both taking the last call under the cap.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import UUID

from calevate_shared.calling_window import DEFAULT_WINDOW, IST
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.errors import ProblemError
from apps.api.engine.dial_lines import ENGINE_LINE_HORIZON

#: The rolling window the per-person cap counts over.
PERSON_PACING_WINDOW: Final = timedelta(hours=24)

#: The campaign dispatcher's refusal for a contact another campaign reached recently.
RECENTLY_CALLED_RULE: Final = "recently_called"
#: A new campaign skips people reached in the last week; an owner may pick 1 to 30 days or off.
RECENT_SKIP_DEFAULT_DAYS: Final = 7
RECENT_SKIP_MIN_DAYS: Final = 1
RECENT_SKIP_MAX_DAYS: Final = 30

#: Outbound calls to one number in the window, newest first. Served by
#: `ix_calls_outbound_to_person` (tenant, number, created_at; outbound only).
_PERSON_CALLS_SQL: Final = text(
    "SELECT created_at FROM calls WHERE tenant_id = :tid AND to_e164 = :phone "
    "AND direction = 'outbound' AND not_placed_reason IS NULL "
    "AND created_at > now() - make_interval(secs => :window) "
    "ORDER BY created_at DESC LIMIT :cap"
)

#: A call that reached (or may have reached) the person: placed, and not one of the endings
#: that say nobody picked up.
_REACHED: Final = (
    "c.direction = 'outbound' AND c.not_placed_reason IS NULL "
    "AND c.status NOT IN ('no_answer', 'busy', 'voicemail') "
    "AND NOT c.trial_call AND NOT c.paid_test_call "
    "AND c.campaign_id IS DISTINCT FROM :cid "
    "AND c.created_at > now() - make_interval(days => :days)"
)

_LAST_REACHED_SQL: Final = text(
    "SELECT max(c.created_at) FROM calls c WHERE c.tenant_id = :tid AND c.to_e164 = :phone "
    f"AND {_REACHED}"
)

_LIVE: Final = (
    "status IN ('queued', 'ringing', 'in_progress') AND not_placed_reason IS NULL "
    "AND created_at > now() - make_interval(secs => :horizon)"
)

#: Contacts of one campaign still to be called whom the skip would hold now.
_WAITING_SQL: Final = text(
    "SELECT count(*) FROM campaign_contacts cc WHERE cc.campaign_id = :cid "
    "AND cc.status = 'pending' AND cc.included AND EXISTS ("
    "  SELECT 1 FROM calls c WHERE c.tenant_id = cc.tenant_id AND c.to_e164 = cc.phone_e164 "
    f"  AND {_REACHED})"
)


async def person_pacing_opens_at(
    session: AsyncSession, *, tenant_id: UUID, phone_e164: str, cap: int
) -> datetime | None:
    """When this person may be rung again, or None when the account is under its cap.

    With `cap` calls in the window, the next call waits until the oldest of them is 24 hours
    old, which is the moment the count drops back under the cap."""
    rows = (
        await session.execute(
            _PERSON_CALLS_SQL,
            {
                "tid": tenant_id,
                "phone": phone_e164,
                "window": PERSON_PACING_WINDOW.total_seconds(),
                "cap": cap,
            },
        )
    ).all()
    if len(rows) < cap:
        return None
    oldest: datetime = rows[-1][0]
    return oldest + PERSON_PACING_WINDOW


#: The account is on a call with the person now. Transient: it lifts when that call ends.
PERSON_ON_A_CALL_RULE: Final = "person_on_a_call"
PERSON_ON_A_CALL_REASON: Final = (
    "You are already on a call with this person. They can be called once it ends."
)

#: A call with this person that has not ended: one we placed, or one they rang in. The two
#: arms are separate so each is answered from its own number's index.
_ON_A_CALL_SQL: Final = text(
    "SELECT EXISTS (SELECT 1 FROM calls WHERE tenant_id = :tid AND to_e164 = :phone "
    f"AND direction = 'outbound' AND {_LIVE}) "
    "OR EXISTS (SELECT 1 FROM calls WHERE tenant_id = :tid AND from_e164 = :phone "
    f"AND direction = 'inbound' AND {_LIVE})"
)


async def person_on_a_call(session: AsyncSession, *, tenant_id: UUID, phone_e164: str) -> bool:
    """Is this account on a call with the person now? A call whose end was never reported
    stops counting when it stops holding a line (`ENGINE_LINE_HORIZON`)."""
    return bool(
        (
            await session.execute(
                _ON_A_CALL_SQL,
                {
                    "tid": tenant_id,
                    "phone": phone_e164,
                    "horizon": ENGINE_LINE_HORIZON.total_seconds(),
                },
            )
        ).scalar_one()
    )


async def hold_person(session: AsyncSession, *, tenant_id: UUID, phone_e164: str) -> None:
    """Let one dial at a time write its row for this person, and refuse this one while the
    account is on a call with them.

    In the dial's own intent transaction and before any lock every dial takes (the account's
    lines, a number lent): a dial waiting here holds none of them, and one past here waits on
    no other person's, so two dials cannot wait on each other. The lock ends with that
    transaction, and from its commit the row itself is what the next dial meets."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"dial-person:{tenant_id}:{phone_e164}"},
    )
    if await person_on_a_call(session, tenant_id=tenant_id, phone_e164=phone_e164):
        raise ProblemError(
            kind="transient",
            code=PERSON_ON_A_CALL_RULE,
            title="Already on a call",
            detail=PERSON_ON_A_CALL_REASON,
            remediation="Try again when that call ends.",
            failure_stage="CORE_LOGIC",
        )


async def recently_called_opens_at(
    session: AsyncSession, *, tenant_id: UUID, phone_e164: str, campaign_id: UUID, days: int
) -> datetime | None:
    """When a campaign skipping people reached in the last `days` may ring this person, or
    None when nothing outside the campaign reached them in that time."""
    last = (
        await session.execute(
            _LAST_REACHED_SQL,
            {"tid": tenant_id, "phone": phone_e164, "cid": campaign_id, "days": days},
        )
    ).scalar()
    if last is None:
        return None
    opens: datetime = last + timedelta(days=days)
    return opens


async def recently_called_waiting(session: AsyncSession, *, campaign_id: UUID, days: int) -> int:
    """How many of the campaign's people still to call the skip holds right now."""
    count = (await session.execute(_WAITING_SQL, {"cid": campaign_id, "days": days})).scalar_one()
    return int(count)


def next_callable_instant(at: datetime) -> datetime:
    """`at`, or the next opening of the 09:00-21:00 IST window after it, in IST.

    The time an owner is told they can call again has to be one the calling-hours check will
    then allow; a limit that lifts at 10 PM lifts, for them, at 9 AM."""
    local = at.astimezone(IST)
    start, end = DEFAULT_WINDOW
    if local.time() < start:
        return datetime.combine(local.date(), start, tzinfo=IST)
    if local.time() >= end:
        return datetime.combine(local.date() + timedelta(days=1), start, tzinfo=IST)
    return local


def _clock(at: datetime) -> str:
    hour = at.hour % 12 or 12
    meridiem = "AM" if at.hour < 12 else "PM"
    return f"{hour}:{at:%M} {meridiem}"


def when_text(at: datetime, *, now: datetime | None = None) -> str:
    """When, in IST: "at 4:10 PM", "tomorrow at 9:00 AM" or "on 3 Dec at 9:00 AM"."""
    local = next_callable_instant(at)
    today = (now or datetime.now(UTC)).astimezone(IST).date()
    if local.date() == today:
        return f"at {_clock(local)}"
    if local.date() == today + timedelta(days=1):
        return f"tomorrow at {_clock(local)}"
    return f"on {local.day} {local:%b} at {_clock(local)}"


def pacing_reason(cap: int, opens_at: datetime, *, now: datetime | None = None) -> str:
    """The owner's sentence for the per-person cap."""
    times = "once" if cap == 1 else "twice" if cap == 2 else f"{cap} times"
    return f"Called {times} in the last 24 hours. Can call again {when_text(opens_at, now=now)}."


__all__ = [
    "PERSON_ON_A_CALL_REASON",
    "PERSON_ON_A_CALL_RULE",
    "PERSON_PACING_WINDOW",
    "RECENTLY_CALLED_RULE",
    "RECENT_SKIP_DEFAULT_DAYS",
    "RECENT_SKIP_MAX_DAYS",
    "RECENT_SKIP_MIN_DAYS",
    "hold_person",
    "next_callable_instant",
    "pacing_reason",
    "person_on_a_call",
    "person_pacing_opens_at",
    "recently_called_opens_at",
    "recently_called_waiting",
    "when_text",
]
