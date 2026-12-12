"""The phone swipe's actions and the desktop ⋯ menu's (D-869, founder decision f7d9f716 §7).

What already existed and is used as it is:

* **Call back now** — `POST /v1/leads/{id}/call` (`crm/lead_dial.place_lead_call`) and
  `POST /v1/calls/{id}/callback`: compliance-gated, `Idempotency-Key` required, audited.
* **Lead status** (won / lost / follow-up) — `PATCH /v1/leads/{id}`. Its undo is the same
  PATCH with the previous status and `expected_status` set to the one being undone, which
  makes it a compare-and-swap: a colleague's later change is not overwritten.
* **Cancel a call-back** — `DELETE /v1/callbacks/{id}`, the undo of "Call back later".

What this module adds:

* `set_call_follow_up` — mark a call `resolved` or `needs_you`, or clear the mark, with an
  optional expected current state (the undo).
* `schedule_lead_callback` — "Call back later" at a chosen time between 09:00 and 21:00
  IST, written into `scheduled_callbacks` so the existing tick dials it through the one
  outbound entry point and the compliance gate at its time.
* `whatsapp_options` / `send_whatsapp_follow_up` — an approved template from the account's
  own connected WhatsApp, only when the dispatch gate allows the number and the person's
  messaging consent is on record (`actions/whatsapp.assert_recipient_may_be_messaged`, the
  same two questions every WhatsApp send asks, in the same order).
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import Any, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.actions import whatsapp as wa
from apps.api.actions.schema import WhatsAppConfig
from apps.api.billing.plans import IST
from apps.api.callbacks import on_call
from apps.api.callbacks import service as callbacks
from apps.api.compliance.service import (
    PERSON_LEVEL_REFUSALS,
    DispatchDecision,
    check_dispatch,
    person_level_refusal,
)
from apps.api.compliance.trial_access import TRIAL_DIAL_REFUSALS
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.schemas import Instant
from apps.api.crm.models import CallFollowUpState
from apps.api.crm.service import lead_phone
from apps.api.db.base import uuid7
from apps.api.db.result import rowcount_of
from apps.api.whatsapp import accounts, templates
from apps.api.whatsapp.webhooks import message_ref

log = get_logger(__name__)

# --- call follow-up mark ------------------------------------------------------------


class CallFollowUpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The mark to set; null clears it.
    state: CallFollowUpState | None
    #: For an undo: the mark you expect the call to hold now. When sent (null included), the
    #: change is refused with 409 if the call holds something else. Leave it out to set the
    #: mark whatever it is.
    expected_state: CallFollowUpState | None = None


class CallFollowUpOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    call_id: UUID
    state: CallFollowUpState | None
    #: What it held before this request — what an Undo sends back as `state`.
    previous_state: CallFollowUpState | None
    set_at: datetime | None
    #: Who set the mark (a `users.id`); null when cleared, or set by an operator viewing the
    #: account.
    set_by: UUID | None
    #: False when the call already held this mark (nothing changed, nothing audited).
    changed: bool


async def set_call_follow_up(
    session: AsyncSession,
    call_id: UUID,
    *,
    state: CallFollowUpState | None,
    expected: tuple[bool, CallFollowUpState | None],
    user_id: UUID | None,
) -> CallFollowUpOut:
    """Compare-and-swap on `follow_up_state`. `expected` is (was it sent, its value)."""
    current = (
        await session.execute(
            text(
                "SELECT follow_up_state, follow_up_set_at, follow_up_set_by FROM calls "
                "WHERE id = :id"
            ),
            {"id": call_id},
        )
    ).first()
    if current is None:
        raise ProblemError.not_found("Call")
    before: CallFollowUpState | None = current.follow_up_state
    check_expected, expected_value = expected
    if check_expected and before != expected_value:
        raise ProblemError.conflict(
            "call_follow_up_changed",
            "Someone else changed this call's mark since you last saw it.",
            remediation="Reload the call to see its mark now.",
        )
    if before == state:
        return CallFollowUpOut(
            call_id=call_id,
            state=state,
            previous_state=before,
            set_at=current.follow_up_set_at,
            set_by=current.follow_up_set_by,
            changed=False,
        )
    row = (
        await session.execute(
            text(
                "UPDATE calls SET follow_up_state = :state, "
                "follow_up_set_at = CASE WHEN CAST(:state AS text) IS NULL THEN NULL "
                "ELSE now() END, "
                "follow_up_set_by = CASE WHEN CAST(:state AS text) IS NULL THEN NULL "
                "ELSE CAST(:by AS uuid) END, updated_at = now() "
                "WHERE id = :id AND follow_up_state IS NOT DISTINCT FROM :before "
                "RETURNING follow_up_set_at, follow_up_set_by"
            ),
            {"id": call_id, "state": state, "by": user_id, "before": before},
        )
    ).first()
    if row is None:
        raise ProblemError.conflict(
            "call_follow_up_changed",
            "Someone else changed this call's mark at the same moment.",
            remediation="Reload the call to see its mark now.",
        )
    return CallFollowUpOut(
        call_id=call_id,
        state=state,
        previous_state=before,
        set_at=row[0],
        set_by=row[1],
        changed=True,
    )


# --- call back later ------------------------------------------------------------------

#: The window a scheduled call-back may be put in, IST. The same hours outbound calling
#: keeps (`calevate_shared.calling_window`), checked here so a person picking 21:30 is told
#: at once rather than finding the call refused at fire time.
WINDOW_OPENS: Final = time(9, 0)
WINDOW_CLOSES: Final = time(21, 0)
MIN_LEAD_TIME: Final = timedelta(minutes=2)
MAX_AHEAD: Final = timedelta(days=30)


class ScheduleCallbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: When to ring, with its offset (IST: +05:30). Between 09:00 and 21:00 IST, at least two
    #: minutes from now and at most 30 days ahead.
    at: Instant
    #: What the call is about, told to the agent. Optional; at most 200 characters.
    note: str | None = Field(default=None, max_length=callbacks.MAX_NOTE)
    #: The agent that places the call. Left out: the lead's own agent when it can place
    #: calls, else the account's first live agent that can (`contact_agent`).
    agent_id: UUID | None = None


class ScheduleCallbackOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["scheduled", "blocked"]
    #: The call-back row (`GET /v1/callbacks/{id}`); `DELETE` it to undo.
    callback_id: UUID | None = None
    requested_at: datetime | None = None
    #: True when an earlier "call back later" for this lead was moved rather than a new one made.
    rescheduled: bool = False
    blocked_reason: str | None = None
    blocked_rule: str | None = None


def check_schedule_time(at: datetime, *, now: datetime) -> None:
    if at.tzinfo is None:
        raise _bad_time("Send the time with its offset, for example 2026-10-25T16:00:00+05:30.")
    local = at.astimezone(IST)
    if not (WINDOW_OPENS <= local.time() < WINDOW_CLOSES):
        raise _bad_time("Pick a time between 9am and 9pm India time.")
    if at < now + MIN_LEAD_TIME:
        raise _bad_time("Pick a time at least two minutes from now.")
    if at > now + MAX_AHEAD:
        raise _bad_time("Pick a time within the next 30 days.")


def _bad_time(detail: str) -> ProblemError:
    return ProblemError(
        kind="validation",
        code="callback_time_not_allowed",
        title="That time cannot be used",
        detail=detail,
        remediation="Choose a time between 9am and 9pm India time, within the next 30 days.",
    )


#: Gate refusals that waiting until the chosen time cannot lift: about the person, about a
#: trial account, or about the agent itself (one that only answers calls never places one).
#: Refused at once rather than booked to fail. Hours, credit and the halt can change by then
#: and stay the gate's to apply at fire time.
STANDING_REFUSALS: Final = (
    PERSON_LEVEL_REFUSALS
    | TRIAL_DIAL_REFUSALS
    | frozenset({"agent_inbound_only", "agent_missing", "disclosure_missing"})
)

_FIND_CLIENT_SCHEDULED: Final = (
    "SELECT id FROM scheduled_callbacks WHERE lead_id = :lid AND status = 'scheduled' "
    "AND source_execution_id LIKE :prefix ORDER BY created_at DESC LIMIT 1"
)
#: A moved call-back waits for its new time, so the refusal the tick last deferred it on no
#: longer explains it (the screen and `expire_stale` both read it). A campaign's hold mark
#: stays: the pause still holds it, and `release_resumed` finds it by that mark.
_CLEAR_REFUSAL: Final = (
    "last_refusal_rule = CASE WHEN last_refusal_rule = :held THEN last_refusal_rule END, "
    "last_refusal_reason = CASE WHEN last_refusal_rule = :held THEN last_refusal_reason END"
)
_MOVE: Final = (
    "UPDATE scheduled_callbacks SET requested_at = :at, booked_at = now(), note = :note, "
    f"agent_id = :aid, next_attempt_at = NULL, {_CLEAR_REFUSAL}, updated_at = now() "
    "WHERE id = :id AND status = 'scheduled' RETURNING requested_at"
)
#: The account's first live agent that places calls — the fallback when the lead's own
#: agent only answers them, which is the usual case for a lead an inbound line captured.
_OUTBOUND_AGENT: Final = (
    "SELECT id FROM agents WHERE deleted_at IS NULL AND status = 'live' "
    "AND direction IN ('outbound', 'both') ORDER BY created_at, id LIMIT 1"
)


async def contact_agent(session: AsyncSession, lead_id: UUID, requested: UUID | None) -> UUID:
    """Which agent contacts this lead: the one asked for; else the lead's own agent when it
    places calls; else the account's first live agent that does; else the lead's own (and
    the gate then says why it cannot)."""
    if requested is not None:
        found = (
            await session.execute(
                text("SELECT id FROM agents WHERE id = :id AND deleted_at IS NULL"),
                {"id": requested},
            )
        ).scalar_one_or_none()
        if found is None:
            raise ProblemError.not_found("Agent")
        return requested
    own = (
        await session.execute(
            text(
                "SELECT l.agent_id, a.direction FROM leads l JOIN agents a ON a.id = l.agent_id "
                "WHERE l.id = :lid AND l.deleted_at IS NULL"
            ),
            {"lid": lead_id},
        )
    ).first()
    if own is None:
        raise ProblemError.not_found("Lead")
    if own.direction != "inbound":
        return UUID(str(own.agent_id))
    other = (await session.execute(text(_OUTBOUND_AGENT))).scalar_one_or_none()
    return UUID(str(other)) if other is not None else UUID(str(own.agent_id))


async def standing_refusal(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, phone: str
) -> DispatchDecision | None:
    """The dispatch gate's refusal that waiting until a booked time cannot lift
    (`STANDING_REFUSALS`), or None. The person first, on its own: in `check_dispatch` the
    hours and the account come before the do-not-call list, so a booking made at night
    would otherwise never learn the number is on it. Asked by the call-back route and by
    Pip's call-back actions before they book or move one. An agent that only answers is not
    refused while a live line in its voice can place the call (D-1019); which assignment the
    call goes through is decided when it is placed, so `unassigned` is not asked here."""
    from apps.api.agents.dial_through import dial_through

    through = await dial_through(session, agent_id=agent_id)
    decision = await person_level_refusal(
        session, tenant_id=tenant_id, phone_e164=phone
    ) or await check_dispatch(
        session, tenant_id=tenant_id, agent_id=agent_id, phone_e164=phone, line=through.line
    )
    if not decision.allowed and decision.rule in STANDING_REFUSALS:
        return decision
    return None


async def schedule_lead_callback(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    lead_id: UUID,
    at: datetime,
    note: str | None,
    agent_id: UUID | None = None,
    now: datetime | None = None,
) -> ScheduleCallbackOut:
    """Book (or move) this lead's client-scheduled call-back.

    The dispatch gate is asked NOW for the refusals that will still hold at the chosen time
    (`STANDING_REFUSALS`), so the person is told at once. Every other rule (hours, credit, the
    halt) is the gate's to apply at fire time, as for every call-back.
    """
    check_schedule_time(at, now=now or datetime.now(UTC))
    phone, _name = await lead_phone(session, lead_id)
    # The lead's row is the lock: two bookings at once (the screen and Pip, two people)
    # would each find no client call-back below and each book one, ringing the person twice.
    await session.execute(text("SELECT 1 FROM leads WHERE id = :lid FOR UPDATE"), {"lid": lead_id})
    agent_id = await contact_agent(session, lead_id, agent_id)
    refused = await standing_refusal(session, tenant_id=tenant_id, agent_id=agent_id, phone=phone)
    if refused is not None:
        return ScheduleCallbackOut(
            status="blocked", blocked_reason=refused.reason, blocked_rule=refused.rule
        )
    clean_note = (note or "").strip() or None
    existing = (
        await session.execute(
            text(_FIND_CLIENT_SCHEDULED),
            {"lid": lead_id, "prefix": f"{callbacks.CLIENT_SCHEDULE_PREFIX}%"},
        )
    ).scalar_one_or_none()
    if existing is not None:
        moved = (
            await session.execute(
                text(_MOVE),
                {
                    "id": existing,
                    "at": at,
                    "note": clean_note,
                    "aid": agent_id,
                    "held": callbacks.CAMPAIGN_PAUSED_RULE,
                },
            )
        ).first()
        if moved is not None:
            return ScheduleCallbackOut(
                status="scheduled", callback_id=existing, requested_at=moved[0], rescheduled=True
            )
    callback_id = uuid7()
    booked = await callbacks.book(
        session,
        callback_id=callback_id,
        tenant_id=tenant_id,
        agent_id=agent_id,
        source_call_id=None,
        source_execution_id=f"{callbacks.CLIENT_SCHEDULE_PREFIX}{callback_id}",
        lead_id=lead_id,
        phone_e164=phone,
        requested_at=at,
        booked_at=datetime.now(UTC),
        note=clean_note,
        language=None,
    )
    assert booked is not None, "a fresh execution id cannot lose the booking race"
    return ScheduleCallbackOut(status="scheduled", callback_id=booked[0], requested_at=booked[1])


# --- move or call off a waiting call-back -----------------------------------------------

CallbackChange = Literal["cancel", "move"]

#: What the row records when a client called a promise off themselves. Their own words are
#: not asked for: a free-text reason would be shown back to whoever reads the screen next.
CANCELLED_BY_CLIENT: Final = "You cancelled this."

_NOT_WAITING: Final = "It is no longer waiting: it is being placed now or has already ended."


class CallbackChangeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    callback_id: UUID
    #: `blocked`: a calling rule that waiting cannot lift refuses the new time (`reason`).
    #: `not_waiting`: it is being placed or has ended, so it was left as it is.
    status: Literal["cancelled", "moved", "blocked", "not_waiting", "not_found"]
    #: When it is booked for now; set on `moved`.
    requested_at: datetime | None = None
    reason: str | None = None


_WAITING_ROW: Final = (
    "SELECT status, agent_id, phone_e164 FROM scheduled_callbacks WHERE id = :id FOR UPDATE"
)
_MOVE_WAITING: Final = (
    "UPDATE scheduled_callbacks SET requested_at = :at, booked_at = now(), "
    f"next_attempt_at = NULL, grace_from = NULL, {_CLEAR_REFUSAL}, updated_at = now() "
    "WHERE id = :id AND status = 'scheduled' RETURNING requested_at"
)


async def change_callback(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    callback_id: UUID,
    change: CallbackChange,
    at: datetime | None = None,
) -> CallbackChangeOut:
    """Move one waiting call-back to `at`, or call it off: the Call-backs screen's row
    buttons, its bulk bar and Pip all come here.

    The row is locked first, so a tick claiming it at the same moment either sees the new
    time or wins and leaves this `not_waiting`. A move asks the dispatch gate's standing
    refusals with the row's own agent and number, as booking does; hours, credit and the
    halt stay the gate's to apply when it rings. `at` must already have passed
    `check_schedule_time`: a bulk change checks it once for every row."""
    row = (await session.execute(text(_WAITING_ROW), {"id": callback_id})).first()
    if row is None:
        return CallbackChangeOut(callback_id=callback_id, status="not_found")
    if row.status != "scheduled":
        return CallbackChangeOut(callback_id=callback_id, status="not_waiting", reason=_NOT_WAITING)
    if change == "cancel":
        await callbacks.cancel_one(session, callback_id, reason=CANCELLED_BY_CLIENT)
        return CallbackChangeOut(callback_id=callback_id, status="cancelled")
    if at is None:
        raise _bad_time("Say when to move it to.")
    refused = await standing_refusal(
        session, tenant_id=tenant_id, agent_id=UUID(str(row.agent_id)), phone=str(row.phone_e164)
    )
    if refused is not None:
        return CallbackChangeOut(
            callback_id=callback_id,
            status="blocked",
            reason=refused.reason or "The calling rules do not allow this call-back.",
        )
    moved = (
        await session.execute(
            text(_MOVE_WAITING),
            {"id": callback_id, "at": at, "held": callbacks.CAMPAIGN_PAUSED_RULE},
        )
    ).first()
    assert moved is not None  # the row is locked and was waiting
    await on_call.restate(session, [callback_id])
    return CallbackChangeOut(callback_id=callback_id, status="moved", requested_at=moved[0])


# --- WhatsApp follow-up ---------------------------------------------------------------


class WhatsAppTemplateChoiceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    language: str
    category: str
    #: The business's own template text with `{{1}}`-style blanks.
    body: str
    #: One `{label, example}` per blank, in order — what the screen asks the person to fill.
    variables: list[dict[str, str]]


class WhatsAppOptionsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: True when a message can be sent to this lead now.
    available: bool
    #: Why not, in a sentence; null when available.
    reason: str | None
    #: The machine word: `whatsapp_not_connected`, `whatsapp_no_approved_template`,
    #: `whatsapp_recipient_not_opted_in`, `whatsapp_blocked_<rule>`.
    rule: str | None
    templates: list[WhatsAppTemplateChoiceOut]


class WhatsAppSendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: UUID
    #: One value per blank, in order. Plain text the business writes; never sent anywhere
    #: but into this one message.
    values: list[str] = Field(default_factory=list, max_length=templates.MAX_VARIABLES)
    #: The agent the gate asks as; left out, the same choice as a scheduled call-back
    #: (`contact_agent`).
    agent_id: UUID | None = None


class WhatsAppSendOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["sent", "blocked", "failed"]
    reason: str | None = None
    rule: str | None = None


async def connected_account(session: AsyncSession) -> accounts.Account | None:
    for account in await accounts.list_accounts(session):
        if (
            account.status == "connected"
            and account.phone_number_id
            and account.credential_id is not None
        ):
            return account
    return None


_APPROVED_SQL: Final = (
    "SELECT id, name, language, category, body, variables FROM whatsapp_templates "
    "WHERE account_id = :aid AND status = 'approved' ORDER BY name, language LIMIT :n"
)


async def _approved(session: AsyncSession, account_id: UUID) -> list[WhatsAppTemplateChoiceOut]:
    rows = (
        await session.execute(
            text(_APPROVED_SQL), {"aid": account_id, "n": templates.MAX_TEMPLATES_PER_ACCOUNT}
        )
    ).all()
    return [
        WhatsAppTemplateChoiceOut(
            id=r.id,
            name=r.name,
            language=r.language,
            category=r.category,
            body=r.body,
            variables=[{str(k): str(v) for k, v in item.items()} for item in (r.variables or [])],
        )
        for r in rows
    ]


_NOT_CONNECTED: Final = (
    "whatsapp_not_connected",
    "Connect your WhatsApp in Settings to send messages to leads.",
)
_NO_TEMPLATE: Final = (
    "whatsapp_no_approved_template",
    "None of your WhatsApp messages is approved yet. Add one on the Integrations screen and wait "
    "for approval.",
)


_NOT_OPTED_IN_REASON: Final = (
    "This person has not agreed to receive WhatsApp messages. Record their consent first."
)


async def _gate(
    session: AsyncSession, *, tenant_id: UUID, lead_id: UUID, agent_id: UUID | None
) -> tuple[str, str] | str:
    """The normalized number when the lead may be messaged, else (rule, reason). The gate is
    asked as the agent that contacts this lead (`contact_agent`), as for a call."""
    phone, _name = await lead_phone(session, lead_id)
    sender = await contact_agent(session, lead_id, agent_id)
    try:
        return await wa.assert_recipient_may_be_messaged(
            session, tenant_id=tenant_id, agent_id=sender, recipient_e164=phone
        )
    except wa.WhatsAppNotOptedInError as refused:
        return (refused.code, _NOT_OPTED_IN_REASON)
    except wa.WhatsAppBlockedError as refused:
        return (refused.code, refused.reason or "This number may not be contacted right now.")


async def whatsapp_options(
    session: AsyncSession, *, tenant_id: UUID, lead_id: UUID, agent_id: UUID | None = None
) -> WhatsAppOptionsOut:
    account = await connected_account(session)
    if account is None:
        await lead_phone(session, lead_id)
        return WhatsAppOptionsOut(
            available=False, rule=_NOT_CONNECTED[0], reason=_NOT_CONNECTED[1], templates=[]
        )
    choices = await _approved(session, account.id)
    gate = await _gate(session, tenant_id=tenant_id, lead_id=lead_id, agent_id=agent_id)
    if isinstance(gate, tuple):
        return WhatsAppOptionsOut(available=False, rule=gate[0], reason=gate[1], templates=choices)
    if not choices:
        return WhatsAppOptionsOut(
            available=False, rule=_NO_TEMPLATE[0], reason=_NO_TEMPLATE[1], templates=[]
        )
    return WhatsAppOptionsOut(available=True, rule=None, reason=None, templates=choices)


#: The answer when the request got no reply. It may still have been delivered (a read
#: timeout follows a request Meta can have acted on), so the owner is told to look before
#: sending again rather than to retry.
UNANSWERED_RULE: Final = "whatsapp_unanswered"
_UNANSWERED_REASON: Final = "WhatsApp did not answer. Check the chat before sending it again."


#: The longest message id we keep. Meta's ids are `wamid.` plus base64, well under this.
_MESSAGE_ID_MAX: Final = 256


def _message_id(response: Any) -> str | None:
    """Meta's id for the accepted message, `messages[0].id`
    (developers.facebook.com/docs/whatsapp/cloud-api/reference/messages, read 9 Nov 2026).
    A failed-delivery webhook names the message by the same id ("Use `statuses.id` to
    correlate the failure with the original send request", .../webhooks/payload-examples,
    same date), which is how a failure reported after the 2xx reaches the lead's timeline."""
    try:
        body = response.json()
    except ValueError:
        return None
    messages = body.get("messages") if isinstance(body, dict) else None
    first = messages[0] if isinstance(messages, list) and messages else None
    found = first.get("id") if isinstance(first, dict) else None
    if isinstance(found, str) and 0 < len(found) <= _MESSAGE_ID_MAX and found.isprintable():
        return found
    return None


async def _send(request: Any) -> tuple[int, str | None] | None:
    """Put the Graph request on the wire through the egress guard; the HTTP status and
    Meta's message id, or None when no answer came back (connect failure, timeout, the send
    deadline). Answered rather than raised: a raise here was a 500 on the leads screen with
    nothing on the timeline, and a Follow-up step that failed its idempotency claim and
    could send twice on retry."""
    import httpx

    from apps.api.actions.execution import send_prepared
    from apps.api.integrations.egress_guard import egress_client

    try:
        async with egress_client(timeout=10.0) as http:
            response = await send_prepared(request, client=http)
    except (httpx.HTTPError, TimeoutError) as exc:
        log.warning("lead_whatsapp_follow_up_unanswered", extra={"error": type(exc).__name__})
        return None
    ok = 200 <= response.status_code < 300
    return response.status_code, _message_id(response) if ok else None


async def send_whatsapp_follow_up(
    session: AsyncSession, *, tenant_id: UUID, lead_id: UUID, payload: WhatsAppSendIn
) -> tuple[WhatsAppSendOut, str | None, str | None]:
    """The gate, the consent, then one template message. Returns the answer, the
    template's name (for the audit row and the lead's timeline) and Meta's id for a message
    it accepted (kept on the timeline row, so a later failed-delivery report finds it)."""
    account = await connected_account(session)
    if account is None:
        await lead_phone(session, lead_id)
        return (
            WhatsAppSendOut(status="blocked", rule=_NOT_CONNECTED[0], reason=_NOT_CONNECTED[1]),
            None,
            None,
        )
    chosen = next(
        (t for t in await _approved(session, account.id) if t.id == payload.template_id), None
    )
    if chosen is None:
        return (
            WhatsAppSendOut(
                status="blocked",
                rule="whatsapp_template_not_approved",
                reason="That message is not approved for sending. Pick an approved one.",
            ),
            None,
            None,
        )
    wanted = len(set(templates.blanks(chosen.body)))
    values = [v.strip() for v in payload.values]
    if len(values) != wanted or any(not v for v in values):
        raise ProblemError(
            kind="validation",
            code="whatsapp_values_mismatch",
            title="Fill in every blank",
            detail=f"This message has {wanted} blank(s) and {len(values)} value(s) were sent.",
            remediation="Send one value for each blank, in order.",
        )
    gate = await _gate(session, tenant_id=tenant_id, lead_id=lead_id, agent_id=payload.agent_id)
    if isinstance(gate, tuple):
        return WhatsAppSendOut(status="blocked", rule=gate[0], reason=gate[1]), chosen.name, None
    token = await accounts.account_token(session, tenant_id=tenant_id, account=account)
    request = wa.build_meta_cloud(
        WhatsAppConfig(
            recipient_param="phone",
            template=chosen.name,
            language=chosen.language,
            phone_number_id=account.phone_number_id,
        ),
        access_token=token,
        recipient_e164=gate,
        header_value=None,
        body_values=values,
    )
    answer = await _send(request)
    if answer is None:
        return (
            WhatsAppSendOut(status="failed", rule=UNANSWERED_RULE, reason=_UNANSWERED_REASON),
            chosen.name,
            None,
        )
    status_code, message_id = answer
    if 200 <= status_code < 300:
        return WhatsAppSendOut(status="sent"), chosen.name, message_id
    log.warning(
        "lead_whatsapp_follow_up_failed",
        extra={"tenant_id": str(tenant_id), "lead_id": str(lead_id), "status_code": status_code},
    )
    return (
        WhatsAppSendOut(
            status="failed",
            rule=f"whatsapp_http_{status_code}",
            reason="WhatsApp did not accept the message. Try again in a minute.",
        ),
        chosen.name,
        None,
    )


async def record_whatsapp_on_timeline(
    session: AsyncSession,
    *,
    lead_id: UUID,
    template: str | None,
    out: WhatsAppSendOut,
    actor: str,
    message_id: str | None = None,
) -> None:
    """One `notification` row on the lead's timeline, delivered or not: "we never followed
    up" is a fact the client is entitled to see (the hot-lead and escalation legs do the
    same). Template NAME, the rule and `message_ref` of Meta's message id only — never
    the values typed into it, and never the id itself, which carries the number."""
    result = await session.execute(
        text(
            "INSERT INTO lead_events (id, tenant_id, lead_id, type, payload, actor, created_at, "
            "updated_at) SELECT :id, tenant_id, id, 'notification', jsonb_strip_nulls("
            "jsonb_build_object('channel', 'whatsapp', 'kind', 'client_follow_up', "
            "'status', CAST(:status AS text), 'template', CAST(:template AS text), "
            "'rule', CAST(:rule AS text), 'message_ref', CAST(:mref AS text))), :actor, now(), "
            "now() FROM leads WHERE id = :lid"
        ),
        {
            "id": uuid7(),
            "lid": lead_id,
            "status": out.status,
            "template": template,
            "rule": out.rule,
            "mref": None if message_id is None else message_ref(message_id),
            "actor": actor,
        },
    )
    if rowcount_of(result) == 0:
        raise ProblemError.not_found("Lead")


#: A WhatsApp message Meta accepted and later reported it could not deliver.
NOT_DELIVERED_RULE: Final = "whatsapp_not_delivered"

#: The second row for a failed delivery: copied from the send's own row (found by the
#: `message_ref` of Meta's message id), so it lands on the same lead under the same
#: template. A new row rather than an edit of the first, so the timeline keeps both facts:
#: it was sent, then it failed. `NOT EXISTS` makes a redelivered report a no-op.
_NOT_DELIVERED_SQL: Final = (
    "INSERT INTO lead_events (id, tenant_id, lead_id, type, payload, actor, created_at, "
    "updated_at) SELECT :id, e.tenant_id, e.lead_id, 'notification', jsonb_strip_nulls("
    "jsonb_build_object('channel', 'whatsapp', 'kind', 'client_follow_up', 'status', "
    "'failed', 'template', e.payload->>'template', 'rule', CAST(:rule AS text), "
    "'message_ref', CAST(:mref AS text), 'meta_code', CAST(:code AS text))), 'system', "
    "now(), now() FROM lead_events e WHERE e.type = 'notification' "
    "AND e.payload->>'kind' = 'client_follow_up' AND e.payload->>'status' = 'sent' "
    "AND e.payload->>'message_ref' = :mref AND NOT EXISTS (SELECT 1 FROM lead_events f "
    "WHERE f.lead_id = e.lead_id AND f.type = 'notification' "
    "AND f.payload->>'message_ref' = :mref AND f.payload->>'status' = 'failed') LIMIT 1"
)


async def record_whatsapp_not_delivered(
    session: AsyncSession, *, ref: str, meta_code: str | None
) -> bool:
    """Meta's failed-delivery report for a message sent to a lead, on that lead's timeline,
    found by the report's `message_ref` (`whatsapp/webhooks`). False when the message is
    not one of this tenant's lead messages (a hot-lead alert, an in-call action, a message
    sent outside Calevate) or the report was already recorded."""
    result = await session.execute(
        text(_NOT_DELIVERED_SQL),
        {
            "id": uuid7(),
            "mref": ref,
            "rule": NOT_DELIVERED_RULE,
            "code": meta_code,
        },
    )
    return rowcount_of(result) > 0


__all__ = [
    "CANCELLED_BY_CLIENT",
    "MAX_AHEAD",
    "NOT_DELIVERED_RULE",
    "CallFollowUpIn",
    "CallFollowUpOut",
    "CallbackChange",
    "CallbackChangeOut",
    "ScheduleCallbackIn",
    "ScheduleCallbackOut",
    "WhatsAppOptionsOut",
    "WhatsAppSendIn",
    "WhatsAppSendOut",
    "WhatsAppTemplateChoiceOut",
    "change_callback",
    "check_schedule_time",
    "connected_account",
    "record_whatsapp_not_delivered",
    "record_whatsapp_on_timeline",
    "schedule_lead_callback",
    "send_whatsapp_follow_up",
    "set_call_follow_up",
    "standing_refusal",
    "whatsapp_options",
]
