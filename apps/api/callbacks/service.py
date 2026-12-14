"""Requested callbacks — every read and write of `scheduled_callbacks`, in one module.

A caller says "ring me back Tuesday at four". The agent books it mid-call through the
engine's call-back action, which writes the row inside the request
(`apps/api/worker/in_call_tools.book_callback_for`), the campaign dispatch tick dials it at
its time through
`agents.service.dispatch_call` — the ONE outbound entry point — and the client watches all
of it on `GET /v1/callbacks`.

WHAT MAKES THIS DIFFERENT FROM A CAMPAIGN CONTACT, AND WHY THE DIFFERENCE IS THE DESIGN
--------------------------------------------------------------------------------------
**A promise was made to a human being.** A campaign contact that is refused goes back on a
thirty-minute ladder and nobody is waiting; a callback that is refused has somebody sitting
by a phone. That single fact decides three things this module does that the dispatcher
does not:

1. **NOTHING RETRIES FOR EVER, AND THE BOUND IS THE CLOCK RATHER THAN A COUNT.**
   `tests/dispatch_refusal_settlement_test.py` records three livelocks that shipped on the
   campaign side, all the same shape: a refusal classified as transient about a fact that
   could never change, re-claimed every thirty minutes for the life of the campaign, and
   nothing errored. The classification here is the SAME one — `PERSON_LEVEL_REFUSALS`,
   imported from the gate that owns it, never a second opinion — but it is not what stops
   the livelock. `GRACE` is: past `requested_at + GRACE` a callback is `missed`, whatever
   the refusal was and whether or not anybody classified it. A rule nobody thought about
   costs a client two hours of retries and then settles with a visible reason, instead of
   running until the heat death of the campaign.
2. **EVERY ENDING SAYS WHY, IN THE GATE'S OWN CLIENT-FACING WORDS.** `last_refusal_reason`
   is `DispatchDecision.reason` — the sentence the gate already writes for a person
   ("This number is on the do-not-call list.") — so a client reading their callbacks list
   sees the same explanation the dial button would have shown them.
3. **THE PROMISED TIME IS NOT A SUGGESTION.** A callback is claimed only from its own
   instant onward, and a transient refusal defers it by `RETRY_AFTER` rather than by the
   dispatcher's thirty minutes: half an hour of a two-hour grace is four attempts, and
   somebody who was told "four o'clock" should not first hear from us at half past five
   because the first tick found an empty wallet.

CANCELLATION AND DNC REACH A BOOKED CALLBACK BY TWO SEPARATE DOORS, BOTH REAL
--------------------------------------------------------------------------------------
* `cancel_for_phones` is the FAST door: the in-call "actually, don't call me" tool and the
  client's own cancel button both land here, and the row stops being claimable at once.
* `check_dispatch` at fire time is the door that CANNOT be forgotten. Every callback dial
  passes it (hard rule 5), its DNC read is uncached and per-number, and `dnc` is a
  person-level refusal — so a number added to the list at any point between booking and
  ringing settles the callback `refused` on the very next tick, exactly as CLAUDE.md
  requires DNC additions to propagate before the next dispatch tick. The fast door is a
  courtesy that makes the screen truthful sooner; the gate is the enforcement.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal
from uuid import UUID

from calevate_shared.calling_window import IST
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.models import CALL_CAP_MAX_S
from apps.api.callbacks import on_call
from apps.api.callbacks.models import STATUSES
from apps.api.campaigns.business_window import effective_hours_sql
from apps.api.compliance.audit import write_audit
from apps.api.db.result import rowcount_of
from apps.api.engine.vendor_http import ENGINE_UNREACHABLE_CODE, LINES_BUSY_CODE
from apps.workers.redaction import redact

#: How long past the promised time we keep trying before giving up and SAYING SO, for a
#: business that has not set its own (`lead_call_policies.callback_grace_minutes`, 30
#: minutes to six hours, on Leads & hours; `expire_stale` reads it per call-back).
#:
#: Two hours is chosen against what a caller remembers rather than against what a queue
#: can afford. A callback that arrives ninety minutes late is still recognisably the call
#: they asked for; one that arrives the next morning is a cold call from a company they
#: spoke to yesterday, and the person who answers it did not agree to that. It is also
#: long enough to outlast every transient blocker that realistically clears by itself — a
#: topped-up wallet, a lifted platform halt, a worker restart — and short enough that a
#: callback promised at 20:00 does not survive into the next day's calling window, which
#: is the case that would otherwise ring somebody at 09:00 with no idea why. The six-hour
#: ceiling on a business's own keeps that true: 21:00 to 09:00 is twelve hours.
GRACE: Final[timedelta] = timedelta(hours=2)

#: The call-back aliased `s`'s grace: its business's own, else `GRACE`.
_GRACE_SQL: Final = (
    "make_interval(mins => coalesce((SELECT p.callback_grace_minutes FROM lead_call_policies p "
    "WHERE p.tenant_id = s.tenant_id), :default_grace_minutes))"
)

#: How long a transient refusal defers a callback. The campaign dispatcher waits thirty
#: minutes because its contacts are interchangeable and its list is long; a callback has
#: an appointment, so it re-tries at the granularity of the promise instead. Five minutes
#: inside a two-hour grace is twenty-four attempts, each one a single indexed read plus a
#: gate the tick was going to run anyway.
RETRY_AFTER: Final[timedelta] = timedelta(minutes=5)

#: A `dialing` callback whose call never reached a terminal status. The SAME derivation
#: `campaign_dispatch.STUCK_DIALING_AFTER` uses, from the same constant, because it
#: answers the same question — "could this call still legitimately be in progress?" — and
#: two numbers for it would mean one of the two reapers was wrong.
STUCK_DIALING_AFTER: Final[timedelta] = timedelta(seconds=CALL_CAP_MAX_S) + timedelta(minutes=10)

#: How long after its claim a call-back nobody dialled is put back: past the longest a
#: dispatch tick can run (`campaign_dispatch.TICK_LEASE_TTL_S`), so the one that claimed it
#: is gone.
CLAIM_ABANDONED_AFTER: Final[timedelta] = timedelta(minutes=6)

#: What the client reads on a call-back a later call took the place of.
REPLACED_BY_CALLER_REASON: Final = "They asked again on a later call."

#: What the client reads on a call-back whose dial never reached the phone system.
DIAL_LOST_REASON: Final = "The phone system was not answering, so nobody was rung; trying again."
#: And on one the phone system took and then would not place.
DIAL_REFUSED_RULE: Final = "engine_rejected"
DIAL_REFUSED_REASON: Final = "This call could not be started, so nobody was rung; trying again."
#: And on one held back, or dropped unrung, because every line was in use.
LINES_BUSY_REASON: Final = "All our phone lines were busy; we will try again shortly."

#: How much of the caller's stated reason we keep. It is model-written text about what a
#: person said, arriving on an unsigned endpoint, and it is spoken back into the callback
#: as context — so it is bounded where it enters, on the same argument (and at the same
#: size) as `campaigns.routes.MAX_CONTACT_CUSTOM_VALUE_LEN`.
MAX_NOTE: Final[int] = 200

#: The two states a promise is still ALIVE in: waiting for its time, or being dialled.
#: Named rather than derived because these are the ones with behaviour attached —
#: `claim_due` claims from the first and `settle_dialled` ends the second.
LIVE_STATUSES: Final[frozenset[str]] = frozenset({"scheduled", "dialing"})

#: Every other ending a call-back can reach. The screen renders a SENTENCE for each and
#: never the word (`callbacks/routes._ENDINGS`): "refused" is our vocabulary and "we were
#: not allowed to make this call" is theirs, and `refused`/`missed` usually carry the
#: compliance gate's own more specific words on the row.
#:
#: **DERIVED FROM `models.STATUSES`, NOT RETYPED**, and the model's docstring said it was
#: before it was — which is the defect class this repo keeps a decision log about. A
#: literal here is a second copy of the vocabulary the CHECK constraint enforces, and the
#: way it would fail is silent: a status added to the schema and not to this set makes
#: `settle()` refuse a legal ending at 3am in a worker, with a message naming a mistake
#: nobody made.
#:
#: THE SUBTRACTION RUNS THE SAFE WAY ROUND. A status added without thought lands here, in
#: the endings, so `settle()` accepts it; landing in `LIVE_STATUSES` instead would make the
#: tick try to CLAIM and DIAL it. Between "an ending nobody wrote a screen sentence for"
#: and "an unplanned state the dispatcher rings people from", the first is the survivable
#: one.
TERMINAL_STATUSES: Final[frozenset[str]] = frozenset(STATUSES) - LIVE_STATUSES

#: What a client is told when we ran out of time without the gate ever saying anything —
#: the worker was down, or the whole window passed inside one outage. Rare, and it must
#: still be a sentence rather than a blank cell.
UNATTEMPTED_REASON: Final[str] = (
    "We were not able to place this call in time. Nothing blocked it — it simply did not "
    "go out while it still made sense to."
)


#: A CAMPAIGN'S CALL-BACKS FOLLOW THE CAMPAIGN (D-914, founder 28 Oct 2026). A call-back
#: belongs to the campaign of the call it was promised on (D-905, `_CAMPAIGN_OF`); one
#: promised on a call outside any campaign is unaffected by all of this.
#:
#: * While the campaign is PAUSED, for any reason, its call-backs are held: never claimed,
#:   never expired, and the row says so (`CAMPAIGN_PAUSED_RULE`/`_REASON`).
#: * When it RESUMES, each held call-back whose time has passed is dialled at the next
#:   moment the platform's and the campaign's calling hours allow, through the ordinary
#:   claim, so `MAX_PER_TICK` and the tick's line budget pace them (no burst); DNC, credit
#:   and the halt are the gate's at dial time as for every call-back. Its two hours of
#:   `GRACE` count from that moment (`grace_from`), not from the promised time that passed
#:   during the pause.
#: * When it is STOPPED (cancelled), its waiting call-backs are called off with
#:   `CAMPAIGN_STOPPED_REASON`, audited.
#:
#: A pause therefore holds a promise rather than breaking it: a pause is "not now", and the
#: caller who asked to be rung back still wants the call once the business says go.
CAMPAIGN_PAUSED_RULE: Final = "campaign_paused"
CAMPAIGN_PAUSED_REASON: Final = (
    "On hold while its campaign is paused. It will be called once the campaign resumes."
)
CAMPAIGN_STOPPED_RULE: Final = "campaign_stopped"
CAMPAIGN_STOPPED_REASON: Final = "Its campaign was stopped."

#: The campaign of the call-back aliased `s` is `campaigns c` reached through `calls k`, the
#: call it was promised on. A call-back of a call-back follows the chain, because the first
#: call-back's own call carries the campaign (`link_callback_to_call`).
_PAUSED_OR_STOPPED: Final = (
    "EXISTS (SELECT 1 FROM calls k JOIN campaigns c ON c.id = k.campaign_id "
    "WHERE k.id = s.source_call_id AND c.status IN ('paused', 'cancelled'))"
)
#: Whether the call-back aliased `s` is held right now: waiting, and its campaign paused.
#: Read live for the screen, so a pause shows the moment it lands rather than on the next
#: tick's mark.
_HELD: Final = (
    "(s.status = 'scheduled' AND EXISTS (SELECT 1 FROM calls k JOIN campaigns c "
    "ON c.id = k.campaign_id WHERE k.id = s.source_call_id AND c.status = 'paused'))"
)


@dataclass(frozen=True, slots=True)
class DueCallback:
    """One claimed promise, with everything the dial needs and nothing more."""

    id: UUID
    agent_id: UUID
    lead_id: UUID | None
    phone_e164: str
    requested_at: datetime
    note: str | None
    #: What booked it (`lead-ingest:`, `lead-retry:` … for a new lead's call, D-716).
    source_execution_id: str | None = None
    booked_at: datetime | None = None
    #: The call it was promised on, whose campaign and list row the dial inherits (D-905).
    source_call_id: UUID | None = None
    #: Set when a campaign pause held it (D-914); such a call-back also keeps to its
    #: campaign's calling hours, given here (None: the platform window only).
    grace_from: datetime | None = None
    campaign_calling_hours: dict[str, Any] | None = None


#: `source_execution_id` prefix of a call-back a PERSON in the account scheduled for a lead
#: (the swipe's "Call back later", D-869). Its agent is told the business arranged the call,
#: not that the person asked for it — they may not have.
CLIENT_SCHEDULE_PREFIX: Final = "client-schedule:"

#: `source_execution_id` prefixes of a call-back the post-call reading booked because the
#: caller asked to talk again and no call-back was booked in the call
#: (`workers/after_call_callbacks`): at the time they named, or at the default when they
#: named none. The call page says which.
AFTER_CALL_PREFIX: Final = "after-call:"
AFTER_CALL_DEFAULT_PREFIX: Final = "after-call-default:"

#: Who booked a call-back ON a call, read from its key: the call itself (the agent's action,
#: or a hand-over that reached nobody; both key on the engine's call id), the after-call
#: reading, or a person in the account.
CallbackBookedBy = Literal["in_call", "after_call", "person"]


def booked_by(source_execution_id: str | None) -> CallbackBookedBy:
    """Who booked a call-back, from its `source_execution_id`."""
    key = source_execution_id or ""
    if key.startswith((AFTER_CALL_PREFIX, AFTER_CALL_DEFAULT_PREFIX)):
        return "after_call"
    if key.startswith(CLIENT_SCHEDULE_PREFIX):
        return "person"
    return "in_call"


def time_from(source_execution_id: str | None) -> Literal["caller", "default"] | None:
    """For an after-call booking, whether it keeps the time the caller named or the default
    because they named none; None for any other booking."""
    key = source_execution_id or ""
    if key.startswith(AFTER_CALL_DEFAULT_PREFIX):
        return "default"
    if key.startswith(AFTER_CALL_PREFIX):
        return "caller"
    return None


def context_note(requested_at: datetime, note: str | None, *, source: str | None = None) -> str:
    """What the agent is told this call is FOR, as one sentence in the prompt.

    It rides `CallContext.context_note`, which is the field the D-21 "call this lead"
    button and `crm.service.plan_callback` already use — deliberately not a new channel
    into the prompt, for the reason `CallContext` states about the summary field it
    deleted: a second door into what the agent says is a second door that can forget a
    redaction. Nothing transcript-derived goes in here; the note is the agent's own
    one-line summary of the request, bounded at `MAX_NOTE` where it entered.

    IST, because it is read out to a person in India.

    The note goes through the transcript redactor (D-905): the agent wrote it from what the
    caller said, and it reaches the agent's instructions as a call variable.
    """
    note = redact(note).text if note else note
    when = requested_at.astimezone(IST).strftime("%d %b at %H:%M")
    if source is not None and source.startswith(CLIENT_SCHEDULE_PREFIX):
        opening = f"The business arranged this follow-up call for {when}."
        return f"{opening} What it is about: {note}" if note else opening
    opening = f"This is the call-back they asked for on {when}."
    return f"{opening} They said: {note}" if note else opening


_UPSERT = text(
    # ON CONFLICT on the execution: one live promise per conversation (migration
    # d8f31a7c2409 argues the key). The guard is `booked_at`, not `DO NOTHING`, because
    # the caller changing their mind — "make it five, not four" — is an ordinary sentence
    # and must move the time; and because two jobs racing must land on the caller's LATER
    # word whichever of them reaches the row first.
    #
    # A row that has already been claimed, cancelled or settled is NOT re-opened: a
    # `status = 'scheduled'` predicate keeps a late duplicate from resurrecting a callback
    # the client cancelled or the gate refused. The one exception is the caller's own
    # cancel on this conversation followed by a booking they asked for AFTER it
    # ("don't ring me back" ... "actually, call me at five"): only a booking that names the
    # cancel's reason (`:reopen`) and was asked after it settled re-opens the row, so a
    # client's cancel, a DNC entry or a refusal is never undone by it.
    "INSERT INTO scheduled_callbacks ("
    "  id, tenant_id, agent_id, source_call_id, source_execution_id, lead_id, phone_e164, "
    "  requested_at, booked_at, status, note, language, created_at, updated_at) "
    "VALUES (:id, :tid, :aid, :call_id, :execution_id, :lead_id, :phone, :requested_at, "
    "  :booked_at, 'scheduled', :note, :language, now(), now()) "
    "ON CONFLICT (tenant_id, source_execution_id) DO UPDATE SET "
    "  requested_at = EXCLUDED.requested_at, booked_at = EXCLUDED.booked_at, "
    "  note = EXCLUDED.note, language = EXCLUDED.language, agent_id = EXCLUDED.agent_id, "
    "  source_call_id = coalesce(EXCLUDED.source_call_id, scheduled_callbacks.source_call_id), "
    "  lead_id = coalesce(EXCLUDED.lead_id, scheduled_callbacks.lead_id), "
    "  last_refusal_reason = CASE WHEN scheduled_callbacks.status = 'cancelled' THEN NULL "
    "    ELSE scheduled_callbacks.last_refusal_reason END, "
    "  status = 'scheduled', settled_at = NULL, updated_at = now() "
    "WHERE scheduled_callbacks.booked_at < EXCLUDED.booked_at "
    "  AND (scheduled_callbacks.status = 'scheduled' "
    "    OR (scheduled_callbacks.status = 'cancelled' "
    "      AND scheduled_callbacks.last_refusal_reason = CAST(:reopen AS text) "
    "      AND scheduled_callbacks.settled_at < EXCLUDED.booked_at)) "
    "RETURNING id, requested_at"
)


async def book(
    session: AsyncSession,
    *,
    callback_id: UUID,
    tenant_id: UUID,
    agent_id: UUID,
    source_call_id: UUID | None,
    source_execution_id: str,
    lead_id: UUID | None,
    phone_e164: str,
    requested_at: datetime,
    booked_at: datetime,
    note: str | None,
    language: str | None,
    reopen_cancelled_reason: str | None = None,
) -> tuple[UUID, datetime] | None:
    """Write (or move) the promise. None when an older duplicate lost to what is on file.

    Returns the row's id and the time it is now booked for — which is NOT necessarily
    `requested_at`: a job that arrives after a later booking has already landed changes
    nothing and is told so, rather than being allowed to drag the promise backwards.

    `reopen_cancelled_reason` is the reason the caller's own cancel writes: a row this
    conversation cancelled with it before `booked_at` is booked again (`_UPSERT`).
    """
    row = (
        await session.execute(
            _UPSERT,
            {
                "id": callback_id,
                "tid": tenant_id,
                "aid": agent_id,
                "call_id": source_call_id,
                "execution_id": source_execution_id,
                "lead_id": lead_id,
                "phone": phone_e164,
                "requested_at": requested_at,
                "booked_at": booked_at,
                "note": (note or None) and note[:MAX_NOTE],
                "language": (language or None) and language[:8],
                "reopen": reopen_cancelled_reason,
            },
        )
    ).first()
    return (UUID(str(row[0])), row[1]) if row is not None else None


#: A waiting promise made on a call (in it, by its after-call reading, or after a hand-over
#: that reached nobody) to this person in this agent's name. Never one a person in the account
#: scheduled or a Follow-up's: the caller did not ask for those.
_PROMISED_ON_A_CALL: Final = (
    "status = 'scheduled' AND phone_e164 = :phone AND agent_id = :aid "
    "AND source_call_id IS NOT NULL"
)


#: The call a promise was made on, against the call `:call`. By when the calls were, not when
#: they were booked: an old call read again must not undo what was asked on a newer one.
_CALL_OF = "(SELECT COALESCE(k.started_at, k.created_at) FROM calls k WHERE k.id = {id})"
_AGAINST_THIS_CALL: Final = (
    f"{_CALL_OF.format(id='source_call_id')} {{order}} {_CALL_OF.format(id=':call')}"
)


@dataclass(frozen=True, slots=True)
class PromisedTo:
    """Whom a call back is promised to, in whose name, and the call it is asked for on."""

    call_id: UUID
    agent_id: UUID
    phone_e164: str


async def promise_on_another_call(
    session: AsyncSession, of: PromisedTo, *, later: bool
) -> tuple[datetime, str] | None:
    """The soonest call back this person was promised on a later call than this one, or on an
    earlier one, that is still to come: when, and what booked it."""
    row = (
        await session.execute(
            text(
                "SELECT requested_at, source_execution_id FROM scheduled_callbacks "
                f"WHERE {_PROMISED_ON_A_CALL} "
                f"AND {_AGAINST_THIS_CALL.format(order='>' if later else '<')} "
                "ORDER BY requested_at, id LIMIT 1"
            ),
            {"phone": of.phone_e164, "aid": of.agent_id, "call": of.call_id},
        )
    ).first()
    return None if row is None else (row[0], str(row[1]))


async def replace_earlier_promises(
    session: AsyncSession, of: PromisedTo, *, callback_id: UUID
) -> int:
    """This call back was asked for on a later call: those promised before it are called off, as
    a second booking inside one conversation moves the first (`_UPSERT`). One promise per
    conversation is the key, so without this each of them rang the person. Returns how many."""
    result = await session.execute(
        text(
            "UPDATE scheduled_callbacks SET status = 'cancelled', settled_at = now(), "
            "  last_refusal_reason = :reason, updated_at = now() "
            f"WHERE {_PROMISED_ON_A_CALL} AND id <> :id "
            f"AND {_AGAINST_THIS_CALL.format(order='<')} RETURNING id"
        ),
        {
            "phone": of.phone_e164,
            "aid": of.agent_id,
            "id": callback_id,
            "call": of.call_id,
            "reason": REPLACED_BY_CALLER_REASON,
        },
    )
    replaced = result.scalars().all()
    await on_call.restate(session, replaced)
    return len(replaced)


async def expire_stale(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Settle every promise that has gone past saving. Returns how many.

    **THE ANTI-LIVELOCK, AND IT RUNS BEFORE THE CLAIM.** It does not consult the refusal
    classification at all, which is the point: the three livelocks
    `tests/dispatch_refusal_settlement_test.py` records were all rules nobody had thought
    about, and a bound that only catches the rules somebody remembered would have caught
    none of them. Two hours after the promised time a callback ends, and the client is
    told the last thing the gate said — or, if nothing ever refused it, that it simply did
    not go out.

    A `dialing` row is deliberately NOT expired here: it is either ringing or already rang,
    and `settle_dialled` is what ends it. Nor is one its campaign's pause holds (D-914):
    its two hours start when the campaign resumes (`release_resumed`), from `grace_from`.
    """
    result = await session.execute(
        text(
            "UPDATE scheduled_callbacks s SET status = 'missed', settled_at = now(), "
            "  last_refusal_reason = coalesce(s.last_refusal_reason, :fallback), "
            "  updated_at = now() "
            "WHERE s.status = 'scheduled' "
            "  AND greatest(s.requested_at, coalesce(s.grace_from, s.requested_at)) "
            f"    < CAST(:now AS timestamptz) - {_GRACE_SQL} "
            "  AND s.last_refusal_rule IS DISTINCT FROM :held"
        ),
        {
            "now": now or datetime.now(UTC),
            "default_grace_minutes": int(GRACE.total_seconds() // 60),
            "fallback": UNATTEMPTED_REASON,
            "held": CAMPAIGN_PAUSED_RULE,
        },
    )
    return rowcount_of(result)


async def hold_for_paused_campaigns(session: AsyncSession) -> int:
    """Mark every waiting call-back of a paused campaign as held (D-914). Returns how many
    were newly marked.

    The mark is the refusal pair the screen already explains a waiting row with, so a held
    call-back reads "On hold while its campaign is paused" with no new screen state, and it
    is what `release_resumed` finds once the campaign runs again. Written once per row, not
    per tick (`IS DISTINCT FROM`). Runs before `expire_stale` in the same transaction, so a
    call-back whose campaign paused cannot run out of time behind the pause.
    """
    result = await session.execute(
        text(
            "UPDATE scheduled_callbacks s SET last_refusal_rule = :rule, "
            "  last_refusal_reason = :reason, updated_at = now() "
            "FROM calls k JOIN campaigns c ON c.id = k.campaign_id "
            "WHERE k.id = s.source_call_id AND s.status = 'scheduled' AND c.status = 'paused' "
            "  AND s.last_refusal_rule IS DISTINCT FROM :rule"
        ),
        {"rule": CAMPAIGN_PAUSED_RULE, "reason": CAMPAIGN_PAUSED_REASON},
    )
    return rowcount_of(result)


async def release_resumed(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Put the held call-backs of a campaign that is no longer paused back in line (D-914).
    Returns how many.

    Each is due at the first moment at or after the later of now and its promised time that
    the campaign's calling hours (inside the platform's 09:00-21:00 IST) allow, and its
    `GRACE` counts from there. A call-back whose campaign or source call is gone (erased by
    retention) is released on the platform window rather than held for ever.
    """
    # Imported here: `campaigns.scheduling` imports `compliance.service`, which imports
    # this module.
    from apps.api.campaigns.scheduling import first_dial_not_before

    moment = now or datetime.now(UTC)
    rows = (
        await session.execute(
            text(
                f"SELECT s.id, s.requested_at, {effective_hours_sql('c')} "
                "FROM scheduled_callbacks s "
                "LEFT JOIN calls k ON k.id = s.source_call_id "
                "LEFT JOIN campaigns c ON c.id = k.campaign_id "
                "WHERE s.status = 'scheduled' AND s.last_refusal_rule = :rule "
                "  AND c.status IS DISTINCT FROM 'paused' "
                "FOR UPDATE OF s SKIP LOCKED"
            ),
            {"rule": CAMPAIGN_PAUSED_RULE},
        )
    ).all()
    if not rows:
        return 0
    ids = [row[0] for row in rows]
    due = [first_dial_not_before(max(moment, row[1]), row[2]) for row in rows]
    result = await session.execute(
        text(
            "UPDATE scheduled_callbacks s SET grace_from = v.at, next_attempt_at = v.at, "
            "  last_refusal_rule = NULL, last_refusal_reason = NULL, updated_at = now() "
            "FROM unnest(CAST(:ids AS uuid[]), CAST(:ats AS timestamptz[])) AS v(id, at) "
            "WHERE s.id = v.id AND s.status = 'scheduled' AND s.last_refusal_rule = :rule"
        ),
        {"ids": ids, "ats": due, "rule": CAMPAIGN_PAUSED_RULE},
    )
    return rowcount_of(result)


async def call_off_for_stopped_campaigns(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID | None = None
) -> int:
    """Call off the waiting call-backs of stopped campaigns, one campaign or every one in
    the account (D-914). Returns how many, and writes one `system` audit row per campaign
    that had any, in the caller's transaction.

    The stop control calls it for its campaign, so the screen is truthful the moment the
    campaign stops; the tick calls it for every stopped campaign, so a campaign cancelled
    by any other path cannot leave a call-back to ring. A `dialing` row is left alone for
    `cancel_for_phones`' reason: its phone may already be ringing.
    """
    params: dict[str, Any] = {"rule": CAMPAIGN_STOPPED_RULE, "reason": CAMPAIGN_STOPPED_REASON}
    only = ""
    if campaign_id is not None:
        only, params["cid"] = "AND c.id = :cid ", campaign_id
    rows = (
        await session.execute(
            text(
                "UPDATE scheduled_callbacks s SET status = 'cancelled', settled_at = now(), "
                "  last_refusal_rule = :rule, last_refusal_reason = :reason, updated_at = now() "
                "FROM calls k JOIN campaigns c ON c.id = k.campaign_id "
                "WHERE k.id = s.source_call_id AND s.status = 'scheduled' "
                f"  AND c.status = 'cancelled' {only}"
                "RETURNING c.id, s.id"
            ),
            params,
        )
    ).all()
    await on_call.restate(session, [row[1] for row in rows])
    per_campaign: dict[UUID, int] = {}
    for cid, _callback in rows:
        per_campaign[UUID(str(cid))] = per_campaign.get(UUID(str(cid)), 0) + 1
    for cid, count in sorted(per_campaign.items()):
        await write_audit(
            session,
            action="callbacks.called_off",
            tenant_id=tenant_id,
            object_type="campaign",
            object_id=str(cid),
            summary={"reason": CAMPAIGN_STOPPED_RULE, "count": count},
        )
    return len(rows)


async def settle_dialled(
    session: AsyncSession, *, now: datetime | None = None, askable: Sequence[str] = ()
) -> int:
    """End the callbacks whose dial has finished. Returns how many.

    Read off OUR `calls` row rather than hooked into the post-call pipeline, and that is a
    deliberate choice between two shapes. A hook would settle the callback a few seconds
    sooner and would put a second owner inside `pipeline.py`'s call-resolution path — the
    place a campaign contact is already resolved from — for a promise whose whole state
    machine lives in this module. Reading the call row is one indexed join in a tick that
    is already open, it cannot be forgotten by a pipeline branch that returns early, and
    it settles a callback whose call the RECONCILIATION POLLER discovered rather than the
    webhook, which a hook on the webhook path would never see (D-31).

    **RANGING IS THE PROMISE, NOT ANSWERING.** `no_answer`, `busy` and `voicemail` settle
    `completed`: we called them at the time they asked. Only `failed` — the dial the
    vendor never placed — is a `failed` callback, and the call row is on the client's
    screen either way with its own outcome on it.

    The last arm is the backstop `campaign_dispatch._reap_stuck_dialing` has: a `dialing`
    callback whose call never reached a terminal status at all, past the longest a call may
    legally last. It ends `failed` rather than going back on the ladder, for that reaper's
    reason — a dial we cannot prove did not ring must never be retried. `askable` (the
    handle patterns of the engines that can be asked about such a dial by our reference,
    `engine_delivery.askable_handles`) keeps one whose answer was lost there out of it until
    the engine has said.
    """
    from apps.api.agents.service import UNCONFIRMED_ENGINE_CALL_PREFIX
    from apps.api.compliance.models import CALLBACK_SUPPRESSED_REASON

    moment = now or datetime.now(UTC)
    # A promise whose dial rang nobody, to a number suppressed meanwhile, ends here. Its
    # suppression left it alone while it was `dialing` (`cancel_for_phones`), and a recall
    # that could not prove it stopped the dial closes nothing; the refund below would put it
    # back on the schedule for a person who asked not to be called, held only by the gate.
    suppressed = (
        (
            await session.execute(
                text(
                    "UPDATE scheduled_callbacks s SET status = 'cancelled', settled_at = now(), "
                    "  last_refusal_reason = :reason, updated_at = now() "
                    "FROM calls c "
                    "WHERE c.id = s.last_call_id AND s.status = 'dialing' "
                    "  AND c.status = 'failed' "
                    "  AND c.not_placed_reason IN ('dial_lost', 'refused', 'lines_full') "
                    "  AND EXISTS (SELECT 1 FROM dnc_list d WHERE d.phone_e164 = s.phone_e164 "
                    "    AND (d.tenant_id = s.tenant_id OR d.tenant_id IS NULL)) "
                    "RETURNING s.id"
                ),
                {"reason": CALLBACK_SUPPRESSED_REASON},
            )
        )
        .scalars()
        .all()
    )
    await on_call.restate(session, suppressed)
    # A dial whose answer was lost and that the engine then said it never placed
    # (`not_placed_reason = 'dial_lost'`, `pipeline._settle_lost_dial`): nobody was rung, so
    # the promise goes back to `scheduled` with its attempt refunded, inside its own grace.
    # So does one a platform that takes every dial first refused afterwards for our account
    # (`refused`: no balance there, a number it does not hold), as `defer` does for a refusal
    # at the dial itself, and one the carrier dropped unrung because every line was in use
    # (`lines_full`), which is due again at once and says so in the busy-lines words.
    retried = await session.execute(
        text(
            "UPDATE scheduled_callbacks s SET status = 'scheduled', "
            "  attempts = greatest(s.attempts - 1, 0), "
            "  next_attempt_at = CASE c.not_placed_reason WHEN 'refused' "
            "    THEN CAST(:next_try AS timestamptz) ELSE now() END, "
            "  last_refusal_rule = CASE c.not_placed_reason WHEN 'refused' "
            "    THEN :refused_rule WHEN 'lines_full' THEN :busy_rule ELSE :rule END, "
            "  last_refusal_reason = CASE c.not_placed_reason WHEN 'refused' "
            "    THEN :refused_reason WHEN 'lines_full' THEN :busy_reason ELSE :reason END, "
            "  updated_at = now() "
            "FROM calls c "
            "WHERE c.id = s.last_call_id AND s.status = 'dialing' "
            "  AND c.status = 'failed' "
            "  AND c.not_placed_reason IN ('dial_lost', 'refused', 'lines_full')"
        ),
        {
            "rule": ENGINE_UNREACHABLE_CODE,
            "reason": DIAL_LOST_REASON,
            "refused_rule": DIAL_REFUSED_RULE,
            "refused_reason": DIAL_REFUSED_REASON,
            "busy_rule": LINES_BUSY_CODE,
            "busy_reason": LINES_BUSY_REASON,
            "next_try": moment + RETRY_AFTER,
        },
    )
    # Claimed by a tick that died before dialling it: the claim clears the pointer and the
    # link writes it before any phone can ring, so none means nobody was rung.
    given_back = await session.execute(
        text(
            "UPDATE scheduled_callbacks SET status = 'scheduled', "
            "  attempts = greatest(attempts - 1, 0), next_attempt_at = now(), updated_at = now() "
            "WHERE status = 'dialing' AND last_call_id IS NULL AND updated_at < :cutoff"
        ),
        {"cutoff": moment - CLAIM_ABANDONED_AFTER},
    )
    settled = await session.execute(
        text(
            "UPDATE scheduled_callbacks s SET "
            "  status = CASE WHEN c.status = 'failed' THEN 'failed' ELSE 'completed' END, "
            "  settled_at = now(), updated_at = now() "
            "FROM calls c "
            "WHERE c.id = s.last_call_id AND s.status = 'dialing' "
            "  AND c.status IN ('completed', 'failed', 'no_answer', 'busy', 'voicemail')"
        )
    )
    stuck = await session.execute(
        text(
            "UPDATE scheduled_callbacks s SET status = 'failed', settled_at = now(), "
            "  updated_at = now() "
            "WHERE s.status = 'dialing' AND s.updated_at < :cutoff "
            # On an engine that will say whether it placed a dial we lost the answer to, that
            # dial waits for its answer however long the engine is silent.
            "  AND NOT EXISTS (SELECT 1 FROM calls c WHERE c.id = s.last_call_id "
            "    AND c.status = 'queued' AND c.engine_call_id LIKE :unconfirmed "
            "    AND COALESCE(c.engine_agent_ref, '') ~ ANY(CAST(:askable AS text[])))"
        ),
        {
            "cutoff": moment - STUCK_DIALING_AFTER,
            "askable": list(askable),
            "unconfirmed": f"{UNCONFIRMED_ENGINE_CALL_PREFIX}%",
        },
    )
    return len(suppressed) + sum(
        rowcount_of(done) for done in (retried, given_back, settled, stuck)
    )


async def claim_due(
    session: AsyncSession, *, now: datetime | None = None, limit: int
) -> list[DueCallback]:
    """CAS `scheduled → dialing` for up to `limit` promises whose time has come.

    `FOR UPDATE SKIP LOCKED` inside a `MATERIALIZED` CTE, `ORDER BY requested_at, id`, for
    the three reasons `campaign_dispatch`'s claim spells out at length: the materialization
    stops the planner rescanning the LIMIT subquery and handing out more rows than asked
    for, the total order makes the claim deterministic, and SKIP LOCKED is what lets two
    ticks run without double-dialling. The tiebreak matters more here than there — the
    oldest promise is the one somebody has been waiting longest for.

    THE CLAIM IS THE ONLY THING THAT MAKES A DOUBLE DIAL IMPOSSIBLE. An arq job that fires
    twice, two workers, a tick that overlaps its predecessor: all of them contend on this
    one conditional UPDATE, and the loser gets an empty list rather than a second phone
    ringing in somebody's kitchen.
    """
    rows = (
        await session.execute(
            text(
                "WITH picked AS MATERIALIZED ("
                "  SELECT id FROM scheduled_callbacks s "
                "  WHERE status = 'scheduled' AND requested_at <= :now "
                "  AND (next_attempt_at IS NULL OR next_attempt_at <= :now) "
                # Held or called off with its campaign (D-914), read here as well as
                # marked by the passes before the claim: a pause that lands between the
                # mark and this statement still stops the dial.
                "  AND last_refusal_rule IS DISTINCT FROM :held "
                f"  AND NOT {_PAUSED_OR_STOPPED} "
                "  ORDER BY requested_at, id LIMIT :n FOR UPDATE OF s SKIP LOCKED"
                ") "
                # The refusal that deferred the last attempt is cleared: it is what the
                # client's screen explains a row with, and from here the row is either
                # dialled or refused afresh (`defer`/`settle` write the new reason).
                "UPDATE scheduled_callbacks s SET status = 'dialing', "
                "  attempts = s.attempts + 1, last_call_id = NULL, last_refusal_rule = NULL, "
                "  last_refusal_reason = NULL, updated_at = now() "
                "FROM picked WHERE s.id = picked.id "
                "RETURNING s.id, s.agent_id, s.lead_id, s.phone_e164, s.requested_at, s.note, "
                "  s.source_execution_id, s.booked_at, s.source_call_id, s.grace_from, "
                f"  (SELECT {effective_hours_sql('c')} FROM calls k JOIN campaigns c "
                "   ON c.id = k.campaign_id WHERE k.id = s.source_call_id)"
            ),
            {"now": now or datetime.now(UTC), "n": limit, "held": CAMPAIGN_PAUSED_RULE},
        )
    ).all()
    return [
        DueCallback(
            id=UUID(str(row[0])),
            agent_id=UUID(str(row[1])),
            lead_id=UUID(str(row[2])) if row[2] else None,
            phone_e164=str(row[3]),
            requested_at=row[4],
            note=row[5],
            source_execution_id=row[6],
            booked_at=row[7],
            source_call_id=UUID(str(row[8])) if row[8] else None,
            grace_from=row[9],
            campaign_calling_hours=row[10] if isinstance(row[10], dict) else None,
        )
        for row in rows
    ]


async def defer(
    session: AsyncSession,
    callback_id: UUID,
    *,
    rule: str,
    reason: str | None,
    wait: timedelta = RETRY_AFTER,
) -> None:
    """A refusal that waiting can lift: back to `scheduled`, attempt refunded, reason kept.

    The refund is `_refuse_contact`'s argument, unchanged: a blocked dial never rang a
    phone, so charging it an attempt would make the count mean "we were not allowed to try"
    rather than "we tried and could not reach them".

    The reason is kept even though the row is going back on the ladder, because it is what
    `expire_stale` will show the client if the block never clears — and because a client
    watching a callback sit at "waiting" deserves to see "this account has no calling
    credit left" now rather than in two hours.
    """
    await _defer_where(session, "id = :key", callback_id, rule=rule, reason=reason, wait=wait)


async def _defer_where(
    session: AsyncSession,
    match: str,
    key: UUID,
    *,
    rule: str,
    reason: str | None,
    wait: timedelta = RETRY_AFTER,
) -> int:
    result = await session.execute(
        text(
            "UPDATE scheduled_callbacks SET status = 'scheduled', "
            "  attempts = attempts - 1, next_attempt_at = :next_try, "
            "  last_refusal_rule = :rule, last_refusal_reason = :reason, updated_at = now() "
            f"WHERE {match} AND status = 'dialing'"
        ),
        {
            "key": key,
            "rule": rule,
            "reason": reason,
            # `next_attempt_at`, NEVER `requested_at`. Moving the promise forward on each
            # refusal was the first draft, and it made `expire_stale`'s two-hour cutoff
            # recede by five minutes every five minutes: the exact livelock this module's
            # docstring is about, written into the fix for it.
            "next_try": datetime.now(UTC) + wait,
        },
    )
    return rowcount_of(result)


async def defer_to_window(
    session: AsyncSession, callback: DueCallback, *, rule: str, reason: str | None
) -> datetime | None:
    """For a call-back released from a campaign hold (D-914): when the campaign's calling
    hours (inside the platform's) are closed now, put it back to wait for their next
    opening, its grace moving with it, and return that instant. None when they are open and
    the dial may go ahead.

    Only a released call-back, because it is the only kind that may be dialled after its
    two hours: the window it was released into can close behind a busy line, and ending it
    as missed at 23:00 would break the promise the hold kept. Any other call-back keeps to
    the gate's own window and `GRACE` from its promised time, as before.
    """
    from apps.api.campaigns.scheduling import first_dial_not_before

    if callback.grace_from is None:
        return None
    moment = datetime.now(UTC)
    opens = first_dial_not_before(moment, callback.campaign_calling_hours)
    if opens <= moment:
        return None
    await session.execute(
        text(
            "UPDATE scheduled_callbacks SET status = 'scheduled', attempts = attempts - 1, "
            "  next_attempt_at = :at, grace_from = :at, last_refusal_rule = :rule, "
            "  last_refusal_reason = :reason, updated_at = now() "
            "WHERE id = :id AND status = 'dialing'"
        ),
        {"id": callback.id, "at": opens, "rule": rule, "reason": reason},
    )
    return opens


async def hold_if_campaign_paused(session: AsyncSession, callback_id: UUID) -> bool:
    """Put a claimed call-back back to wait when its campaign paused or stopped after the
    claim, and say whether it did (D-914).

    `claim_due` skips such call-backs, but the tick dials its batch one at a time, so a
    pause landing behind the claim would still ring the rest. Read per call-back at the
    moment of dialling, as `campaign_dispatch` re-reads its campaign per contact. Deferred
    under the hold's own rule, so the next tick's `hold_for_paused_campaigns`,
    `release_resumed` and `call_off_for_stopped_campaigns` treat it like any waiting row.
    """
    result = await session.execute(
        text(
            "UPDATE scheduled_callbacks s SET status = 'scheduled', attempts = s.attempts - 1, "
            "  next_attempt_at = now(), last_refusal_rule = :rule, "
            "  last_refusal_reason = :reason, updated_at = now() "
            f"WHERE s.id = :id AND s.status = 'dialing' AND {_PAUSED_OR_STOPPED}"
        ),
        {"id": callback_id, "rule": CAMPAIGN_PAUSED_RULE, "reason": CAMPAIGN_PAUSED_REASON},
    )
    return rowcount_of(result) > 0


async def defer_recalled(
    session: AsyncSession, *, call_id: UUID, rule: str, reason: str | None
) -> int:
    """`defer` for the call-back whose dial a recall stopped before it rang (D-812).

    The halt's recall closes that dial `failed`, which `settle_dialled` would read as a
    call-back that failed; no phone rang, so it goes back to waiting exactly as if the gate
    had refused it at fire time. Keyed on the dial and on `dialing`, which is the CAS
    against `settle_dialled` having ended it first. Returns how many.
    """
    return await _defer_where(session, "last_call_id = :key", call_id, rule=rule, reason=reason)


async def cancel_recalled(session: AsyncSession, *, call_id: UUID, reason: str) -> int:
    """Call off the call-back whose dial a person-level recall stopped before it rang.

    The suppression's own `cancel_for_phones` leaves a `dialing` row alone because its
    phone may be ringing; once the platform confirms it stopped the dial unrung, the
    promise ends the way that door ends every other one, with the same sentence, rather
    than as `failed` through `settle_dialled`. Returns how many.
    """
    result = await session.execute(
        text(
            "UPDATE scheduled_callbacks SET status = 'cancelled', settled_at = now(), "
            "  last_refusal_reason = :reason, updated_at = now() "
            "WHERE last_call_id = :call AND status = 'dialing' RETURNING id"
        ),
        {"call": call_id, "reason": reason},
    )
    cancelled = result.scalars().all()
    await on_call.restate(session, cancelled)
    return len(cancelled)


async def settle(
    session: AsyncSession,
    callback_id: UUID,
    *,
    status: str,
    rule: str | None = None,
    reason: str | None = None,
    call_id: UUID | None = None,
) -> None:
    """End a callback, terminally, with the words a client will read.

    `status` is checked against `TERMINAL_STATUSES` here as well as by the database's own
    CHECK, because the DB's refusal names a constraint and this one names the mistake.
    """
    if status not in TERMINAL_STATUSES:
        raise ValueError(f"{status} is not an ending a callback can have")
    await session.execute(
        text(
            "UPDATE scheduled_callbacks SET status = :status, settled_at = now(), "
            "  last_refusal_rule = coalesce(:rule, last_refusal_rule), "
            "  last_refusal_reason = coalesce(:reason, last_refusal_reason), "
            "  last_call_id = coalesce(:call_id, last_call_id), updated_at = now() "
            "WHERE id = :id AND settled_at IS NULL"
        ),
        {"id": callback_id, "status": status, "rule": rule, "reason": reason, "call_id": call_id},
    )
    if status in ("cancelled", "refused"):
        await on_call.restate(session, [callback_id])


class CallbackNoLongerClaimedError(Exception):
    """The call-back was settled by another writer between its claim and its dial."""


def link_callback_to_call(
    callback_id: UUID, *, phone_e164: str, campaign_id: UUID | None = None
) -> Callable[[AsyncSession, UUID], Awaitable[None]]:
    """`dispatch_call`'s `on_reserved` hook: point the promise at the call it became.

    Runs INSIDE the transaction that inserts the `calls` row and commits with it — the FK
    needs the row to exist, and the whole value of the pointer is that it is durable before
    the vendor can seize a line. Without it, a response lost on the way back from the engine
    would leave a `dialing` callback with nothing to settle against, and `settle_dialled`'s
    stuck arm would end it `failed` when the phone may well have rung.

    `campaign_id` is the campaign of the call it was promised on (D-905): stamped on the new
    call so the campaign's results, spend and complaint-spike check count it, written here
    for `campaign_dispatch._link_contact_to_call`'s reason (nothing later writes the column).
    The contact's own `last_call_id` is left on the campaign's call: its outcome is what the
    campaign achieved, and the call-back joins its row by number like an opt-out does.

    The UPDATE is the CAS that stops a dial from a stale claim. The tick dials from the
    copy `claim_due` returned; a DPDP erasure committed since cancels the row and
    anonymises its number but writes nothing the gate reads, so only this row still knows.
    Matching `status = 'dialing'` AND the claimed number, and raising when nothing matched,
    rolls the intent row back before the engine is called (the same guard as
    `campaign_dispatch._link_contact_to_call`).
    """

    async def link(session: AsyncSession, call_id: UUID) -> None:
        linked = (
            await session.execute(
                text(
                    "UPDATE scheduled_callbacks SET last_call_id = :call, updated_at = now() "
                    "WHERE id = :id AND status = 'dialing' AND phone_e164 = :phone "
                    "RETURNING id"
                ),
                {"call": call_id, "id": callback_id, "phone": phone_e164},
            )
        ).first()
        if linked is None:
            raise CallbackNoLongerClaimedError(callback_id)
        if campaign_id is not None:
            await session.execute(
                text("UPDATE calls SET campaign_id = :cid WHERE id = :call"),
                {"cid": campaign_id, "call": call_id},
            )

    return link


async def cancel_for_phones(
    session: AsyncSession,
    *,
    phones: Sequence[str],
    reason: str,
    runs_end_as: str = "do_not_call",
) -> int:
    """Call off every live promise to any of these numbers. Returns how many.

    Both fast doors land here — the in-call "actually, do not call me" tool and a
    suppression the client just added — so there is ONE statement that stops a callback
    early, rather than one per caller with its own idea of which statuses are still
    stoppable.

    **A LIST AND NOT A NUMBER**, because the second caller arrived with one: a DNC bulk
    import suppresses thousands at once (`compliance/dnc.add_numbers`), and a per-number
    round trip there would be thousands of single-row UPDATEs inside the transaction that
    writes the suppression. The in-call caller passes a list of one, which costs it
    nothing. `= ANY(:phones)` reads the partial index on
    `(tenant_id, phone_e164) WHERE status IN ('scheduled', 'dialing')`.

    `dialing` rows are deliberately NOT cancelled: that dial is in flight or has already
    rung, and rewriting its state would tell the client a call was called off when their
    lead's phone was ringing as we wrote it. The compliance gate is what covers that row —
    it runs on the dial itself, so a suppression added while a call-back was being placed
    is enforced there rather than here.

    Their Follow-up runs end too (D-940), in the same transaction and before the next tick.
    Every door but one is a person who may not be called any more; the in-call "don't ring me
    back" is not, and passes its own `runs_end_as` so the client does not read it as that.
    """
    from apps.api.follow_ups.runner import stop_for_phones

    if not phones:
        return 0
    result = await session.execute(
        text(
            "UPDATE scheduled_callbacks SET status = 'cancelled', settled_at = now(), "
            "  last_refusal_reason = :reason, updated_at = now() "
            "WHERE phone_e164 = ANY(:phones) AND status = 'scheduled' RETURNING id"
        ),
        {"phones": list(phones), "reason": reason},
    )
    cancelled = result.scalars().all()
    await on_call.restate(session, cancelled)
    await stop_for_phones(session, phones=phones, reason=runs_end_as)
    return len(cancelled)


#: Read and restore the transaction's tenant GUC around the walk below. `set_config(...,
#: true)` is the TRANSACTION-LOCAL form — the same call, with the same third argument, that
#: every SECURITY INVOKER scan function in this schema uses to move from tenant to tenant
#: (`dispatch_scan`, `queued_dial_scan`, `unbilled_setup_fees`).
_ENTRY_TENANT = text("SELECT coalesce(current_setting('app.tenant_id', true), '')")
_SET_TENANT = text("SELECT set_config('app.tenant_id', :tid, true)")


async def cancel_for_phones_fleet_wide(
    session: AsyncSession, *, tenant_ids: Sequence[UUID], phones: Sequence[str], reason: str
) -> int:
    """`cancel_for_phones`, once per tenant, for a suppression that belongs to no tenant.

    THE DEFECT THIS EXISTS FOR. `compliance/dnc.add_global_numbers` runs on a session with
    no `app.tenant_id` (ops only, `core/deps.global_db`), and `scheduled_callbacks` is
    FORCE-RLS'd under `tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid`
    (`alembic/versions/d8f31a7c2409_a_callback_promised_on_a_call.py:83-85,342-343`). So the
    one statement `cancel_for_phones` issues — which carries no `tenant_id` in its WHERE
    precisely because RLS supplies it — matches ZERO rows from there, for every tenant. The
    tenant-scoped doors got their honesty half on 19 Sep 2026 (`compliance.service.
    add_to_dnc`, `dnc.add_numbers`); the strongest suppression this platform can write, the
    one that binds every client at once, was the one still leaving "we will ring you
    Tuesday" on the screen.

    **THIS IS NOT AN RLS BYPASS AND MUST NEVER BECOME ONE** (hard rule 1). Every UPDATE
    below runs under the tenant's OWN policy with that tenant's id in the GUC: the session
    keeps its role, no policy is widened, nothing is exempted, and a tenant id absent from
    `tenant_ids` is simply not visited. It is the house pattern for "one question, asked of
    every tenant in turn", moved from PL/pgSQL into the caller.

    **THE TENANT LIST IS AN ARGUMENT AND NOT A QUERY HERE**, which is the one design
    decision worth arguing. `session` cannot enumerate tenants at all — `organizations` is
    FORCE-RLS'd and admits only a session carrying that tenant's GUC, a membership, or
    `app.admin='on'` — and that is RLS working rather than an obstacle. The directory read
    therefore happens on a session of its own, and it happens in the CALLER
    (`compliance/dnc.add_global_numbers`, through `dnc.live_tenant_ids`) rather than in
    here, because this module must keep taking the session it is handed: everything else
    in it runs inside the caller's transaction, and a function that quietly opened a
    second connection of its own would be the one exception nobody expects. The parameter
    has no default for the same reason — a caller that cannot supply the list has not
    thought about which accounts it means to reach.

    REJECTED, each for a reason rather than a preference:

    * **Walking `engine_agent_routes` instead** — the fleet-wide source
      `dispatch_scan()` and `queued_dial_scan()` use, and the one table an untenanted
      session may read (`engine_agent_routes_global_read`, `c4b70e928a1f:104,121`). It
      needs no admin session and it under-reaches: it lists tenants with a PUBLISHED
      agent, so an account whose agent was unpublished after a caller was promised a
      ring-back would keep advertising that promise. "The dialler cannot reach it either"
      is true and is not the question this door answers — this door is about what the
      client is SHOWN.
    * **A new SECURITY INVOKER plpgsql function.** The house shape, and right if a
      migration were needed here for anything else — but the loop it would hold is the
      four lines below, the statement it would run is `cancel_for_phones`' statement
      (which would then exist twice, in two languages, for `TERMINAL_STATUSES`' reason),
      and a schema object is a thing to keep in step for ever. If the per-tenant round
      trip ever costs more than it saves, that is the migration to write and this function
      becomes its caller.
    * **`SECURITY DEFINER` owned by a role with `BYPASSRLS`.** Refused before this, twice,
      in writing (`a8d4f21c9b06`, `b8e2d47f0c19`): it answers the same question by taking
      the guarantee off the table instead of asking each tenant.
    * **Doing it in the recall WORKER** (`apps/workers/dnc_recall.py`), which already runs
      fleet-wide for a global suppression. It would work and it would lose the property
      the tenant doors were built for: the cancellation shares the suppression's
      transaction, so a suppression that rolls back cannot leave a client's call-back
      cancelled for something that never happened. That argument is `dnc.add_numbers`' own
      and it does not weaken at a larger scope.

    One indexed UPDATE per tenant (the partial index on `(tenant_id, phone_e164) WHERE
    status IN ('scheduled', 'dialing')`), on a route that is ops-only and step-up
    confirmed. The entry GUC is restored in a `finally`: an exception mid-walk must not
    leave the caller's remaining statements — the audit row, on this same session —
    running as whichever tenant we had reached.
    """
    if not phones or not tenant_ids:
        return 0
    entry = str((await session.execute(_ENTRY_TENANT)).scalar_one())
    cancelled = 0
    try:
        for tenant_id in tenant_ids:
            await session.execute(_SET_TENANT, {"tid": str(tenant_id)})
            cancelled += await cancel_for_phones(session, phones=phones, reason=reason)
    finally:
        await session.execute(_SET_TENANT, {"tid": entry})
    return cancelled


async def cancel_one(session: AsyncSession, callback_id: UUID, *, reason: str) -> bool:
    """The client's own cancel button. False when there was nothing left to stop."""
    result = await session.execute(
        text(
            "UPDATE scheduled_callbacks SET status = 'cancelled', settled_at = now(), "
            "  last_refusal_reason = :reason, updated_at = now() "
            "WHERE id = :id AND status = 'scheduled'"
        ),
        {"id": callback_id, "reason": reason},
    )
    if rowcount_of(result) == 0:
        return False
    await on_call.restate(session, [callback_id])
    return True


#: What the client's list and detail read of a call-back aliased `s`, with the Follow-up whose
#: call step booked it (`follow_ups.runner.CALLBACK_PREFIX`, D-940) when one did. The run id is
#: cast only once the key has a Follow-up's shape, so the join uses the run's primary key and
#: no other source's key is ever cast.
_CLIENT_COLUMNS: Final = (
    "s.id, s.agent_id, s.phone_e164, s.requested_at, s.status, s.attempts, "
    "s.last_refusal_rule, s.last_refusal_reason, s.last_call_id, s.lead_id, s.note, "
    f"s.settled_at, {_HELD} AS held, f.id AS follow_up_id, f.name AS follow_up_name"
)
_CLIENT_FROM: Final = (
    "scheduled_callbacks s LEFT JOIN follow_up_runs r ON r.id = CASE WHEN "
    "s.source_execution_id ~ '^follow-up:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-"
    "[0-9a-f]{12}:' THEN split_part(s.source_execution_id, ':', 2)::uuid END "
    "LEFT JOIN follow_ups f ON f.id = r.follow_up_id"
)


async def list_callbacks(
    session: AsyncSession, *, limit: int, open_only: bool = False, booked_by_person: bool = False
) -> list[dict[str, Any]]:
    """The client's list. Bounded by `limit` at the route, which is what keeps it off the
    BOUNDED_LISTS registry.

    Every promise: `requested_at` DESC, so the furthest-out promise and then the most
    recent activity sit at the top. Only the open ones: soonest FIRST, because the limit
    cuts from the end and the promises due next are the ones somebody has to act on; the
    other way round, a client with more open promises than the page lost today's.

    `booked_by_person` keeps the calls a person booked for a time (Make a call, a lead's
    "Call later"), which is what the Make a call screen lists as waiting.
    """
    clauses = (["s.status = 'scheduled'"] if open_only else []) + (
        ["s.source_execution_id LIKE :person"] if booked_by_person else []
    )
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    order = "ASC" if open_only else "DESC"
    rows = (
        await session.execute(
            text(
                f"SELECT {_CLIENT_COLUMNS} FROM {_CLIENT_FROM}{where} "
                f"ORDER BY s.requested_at {order}, s.id LIMIT :n"
            ),
            {"n": limit, "person": f"{CLIENT_SCHEDULE_PREFIX}%"},
        )
    ).mappings()
    return [dict(row) for row in rows]


async def get_callback(session: AsyncSession, callback_id: UUID) -> dict[str, Any] | None:
    row = (
        await session.execute(
            text(f"SELECT {_CLIENT_COLUMNS} FROM {_CLIENT_FROM} WHERE s.id = :id"),
            {"id": callback_id},
        )
    ).mappings()
    found = row.first()
    return dict(found) if found is not None else None


__all__ = [
    "AFTER_CALL_DEFAULT_PREFIX",
    "AFTER_CALL_PREFIX",
    "CAMPAIGN_PAUSED_REASON",
    "CAMPAIGN_PAUSED_RULE",
    "CAMPAIGN_STOPPED_REASON",
    "CAMPAIGN_STOPPED_RULE",
    "CLIENT_SCHEDULE_PREFIX",
    "GRACE",
    "LINES_BUSY_REASON",
    "LIVE_STATUSES",
    "MAX_NOTE",
    "REPLACED_BY_CALLER_REASON",
    "RETRY_AFTER",
    "STUCK_DIALING_AFTER",
    "TERMINAL_STATUSES",
    "UNATTEMPTED_REASON",
    "CallbackBookedBy",
    "CallbackNoLongerClaimedError",
    "DueCallback",
    "PromisedTo",
    "book",
    "booked_by",
    "call_off_for_stopped_campaigns",
    "cancel_for_phones",
    "cancel_for_phones_fleet_wide",
    "cancel_one",
    "cancel_recalled",
    "claim_due",
    "context_note",
    "defer",
    "defer_recalled",
    "defer_to_window",
    "expire_stale",
    "get_callback",
    "hold_for_paused_campaigns",
    "hold_if_campaign_paused",
    "link_callback_to_call",
    "list_callbacks",
    "promise_on_another_call",
    "release_resumed",
    "replace_earlier_promises",
    "settle",
    "settle_dialled",
    "time_from",
]
