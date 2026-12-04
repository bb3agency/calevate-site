"""The client assistant's console actions (D-698): the buttons on the Leads, Campaigns,
Agents, Calls, Call-backs, Knowledge base and Phone numbers screens, as tools.

Every tool here follows `docs/COPILOT-CONTRACT.md`. Read §1 for the tiers before adding
one; what follows is only what is particular to this module.

═══ THE TIER OF EACH, IN ONE PLACE ═══

`immediate` (runs, leaves an Undo): assigning a lead, creating or cloning a DRAFT campaign,
editing an agent that is not live, and changing the fields an agent captures. None reaches
a caller or spends anything, and each inverse is exact.

`confirm` (a preview, then a click): anything that dials (`call_place`), books or moves an
automatic call-back, adds people to a campaign's dial list, schedules or resumes dialling,
puts an agent's change in front of callers (`agent_edit_live`, `agent_changes_apply`,
business hours), takes an agent off the phone or deletes it, removes a do-not-call entry,
renames or bulk-changes leads, adds or removes knowledge (it goes live at once), and buys
or releases a number.

Two of those are confirm for a reason that is not obvious. `lead_rename`: its inverse would
need the lead's OLD NAME stored in `copilot_actions.prior_state`, and that column holds ids,
statuses and our own object names only (the contract §2, and the published erasure
statement for the table in `scripts/check_erasure_coverage.py`) — a caller's name there is
one a per-subject erasure cannot find. `leads_bulk_update`: the founder asked for a count
preview before a bulk change, and a preview is the confirm card.

═══ WHAT IS DELIBERATELY NOT HERE ═══

The no-cold-calls pledge, legal acceptance and KYC uploads: no tool may exist (D-694). A
test call to the owner's own phone: no route exists to call (the trial lane, D-697). Writing
the script directly: the assistant prepares a suggestion the owner reviews on the Script page
(`script_actions.agent_script_suggest`, D-820), and applies or discards what was saved there
(`agent_changes_apply`), rather than being a second editor.

═══ SERVICES THAT OPEN THEIR OWN TRANSACTION ═══

`set_account_notices`, `apply_to_live` and `purchase_engine_number`
each open their own session (they push to the voice platform inside it). They are called
BEFORE anything in the action's own transaction touches the agent row, and the inverse
compares without `FOR UPDATE`, because a row lock held by the outer transaction would
deadlock the inner one. The compare-and-swap is then the service's own lock.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Final, Literal
from uuid import UUID, uuid4

from calevate_shared.call_script import opening_line_of, outbound_opening_of
from calevate_shared.spoken_guard import textbook_problem
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import lifecycle
from apps.api.agents.languages import BUILT_LANGUAGES, LANGUAGE_LABELS, OfferedLanguage
from apps.api.billing.display import display_inr
from apps.api.billing.plans import IST
from apps.api.callbacks.service import MAX_NOTE as CALLBACK_NOTE_MAX
from apps.api.campaigns import controls as campaign_controls
from apps.api.campaigns import service as campaigns_service
from apps.api.campaigns.engine_agent import check_before_schedule
from apps.api.copilot.actions import (
    DOES_IT,
    LANGUAGE_CHOICE_NOTE,
    PROPOSES_ONLY,
    ActionTool,
    Executed,
    Plan,
    ToolActor,
    Undo,
    UndoRecord,
    UndoRefusedError,
    WriteRefusedError,
    account_code,
    action_schema,
    language_refusal_in,
    parse_args,
)
from apps.api.copilot.actions import (
    principal_of as _principal_of,
)
from apps.api.copilot.campaign_actions import (
    BRIEF_SCHEMA,
    brief_line,
    refuse_archived_campaign,
)
from apps.api.copilot.knowledge_actions import KNOWLEDGE_REMOVE
from apps.api.copilot.quotes import owners_wording
from apps.api.copilot.sanitize import strip_invisible
from apps.api.copilot.set_actions import CAMPAIGN_ADD_LEADS, LEADS_BULK_UPDATE
from apps.api.core.errors import ProblemError
from apps.api.crm import service as crm_service
from apps.api.db.ownership import assert_visible

#: What every voice minute costs, said the same way as `agent_actions._BILLED_PER_MINUTE`
#: and for its reason: the rate is the plan's, never a figure typed into a prompt module.
_BILLED_PER_MINUTE: Final = (
    "Calls are billed per minute at your plan's rate — see Credits & billing for the amount."
)

#: The most leads one bulk or campaign action may name. `POST /v1/leads/bulk` takes 500;
#: a list longer than this is a screen's job, where a person can see what they selected.
_MAX_NAME: Final = 120


def _ist_instant(raw: str, *, field: str) -> datetime:
    """`YYYY-MM-DDTHH:MM` read as India time, refused unless it is in the future."""
    try:
        local = datetime.fromisoformat(raw.strip())
    except ValueError as exc:
        raise WriteRefusedError(f"`{field}` must look like 2026-10-12T10:30 (India time)") from exc
    instant = (local if local.tzinfo else local.replace(tzinfo=IST)).astimezone(UTC)
    if instant <= datetime.now(UTC) + timedelta(minutes=1):
        raise WriteRefusedError(f"`{field}` is in the past, so ask the person for a later time")
    return instant


def _ist_words(instant: datetime) -> str:
    return instant.astimezone(IST).strftime("%a %d %b %Y, %H:%M IST")


async def _agent_name_status(session: AsyncSession, agent_id: UUID) -> tuple[str, str]:
    await assert_visible(session, "agent", agent_id)
    row = (
        await session.execute(
            text("SELECT name, status FROM agents WHERE id = :aid AND deleted_at IS NULL"),
            {"aid": agent_id},
        )
    ).first()
    if row is None:  # pragma: no cover - `assert_visible` has already 404'd an absent row
        raise ProblemError.not_found("Agent")
    return strip_invisible(str(row[0])), str(row[1])


async def _campaign_name_status(session: AsyncSession, campaign_id: UUID) -> tuple[str, str]:
    row = (
        await session.execute(
            text("SELECT name, status FROM campaigns WHERE id = :cid"), {"cid": campaign_id}
        )
    ).first()
    if row is None:
        # RLS makes a neighbour's campaign the same answer, deliberately.
        raise ProblemError.not_found("Campaign")
    return strip_invisible(str(row[0])), str(row[1])


def _clean_name(raw: str, *, what: str) -> str:
    name = strip_invisible(raw.strip())
    if len(name) < 2:
        raise WriteRefusedError(f"the {what} name was blank, so ask the person what to call it")
    if len(name) > _MAX_NAME:
        raise WriteRefusedError(f"the {what} name is longer than {_MAX_NAME} characters")
    return name


# =========================================================================================
# LEADS
# =========================================================================================


class _LeadAssignArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lead_id: UUID
    #: None takes the lead away from whoever owns it.
    user_id: UUID | None


async def _member_name(session: AsyncSession, user_id: UUID | None) -> str:
    """A colleague's display name under RLS on `memberships`, or a refusal for a stranger."""
    if user_id is None:
        return "nobody"
    row = (
        await session.execute(
            text(
                "SELECT u.name FROM memberships m JOIN users u ON u.id = m.user_id "
                "WHERE m.user_id = :uid AND u.deactivated_at IS NULL"
            ),
            {"uid": user_id},
        )
    ).first()
    if row is None:
        raise WriteRefusedError(
            "that person is not on this account's team, so look them up with `team_members`"
        )
    return strip_invisible(str(row[0] or "a team member"))


async def _plan_lead_assign(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    del actor
    parsed = parse_args(_LeadAssignArgs, args)
    lead = await crm_service.get_lead(session, parsed.lead_id)
    current = await _member_name(session, lead.assigned_to) if lead.assigned_to else "nobody"
    proposed = await _member_name(session, parsed.user_id)
    return Plan(
        object_id=str(parsed.lead_id),
        title="Change who owns this lead",
        summary=f"Give this lead to {proposed}. It belonged to {current}.",
        current=current,
        proposed=proposed,
        cost=None,
        reversal=f"Undo gives it back to {current}.",
        args={
            "lead_id": str(parsed.lead_id),
            "user_id": None if parsed.user_id is None else str(parsed.user_id),
        },
    )


async def _execute_lead_assign(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`crm_service.update_lead(assignee=...)` — `PATCH /v1/leads/{id}`'s call."""
    parsed = parse_args(_LeadAssignArgs, args)
    before = await crm_service.get_lead(session, parsed.lead_id)
    after = await crm_service.update_lead(
        session,
        parsed.lead_id,
        status=None,
        name=None,
        assignee=crm_service.AssigneeChange(user_id=parsed.user_id),
        actor=str(actor.user_id),
    )
    applied = before.assigned_to != after.assigned_to
    return Executed(
        applied=applied,
        detail="The lead's owner has changed." if applied else "It already had that owner.",
        audit_summary={
            "assigned_to": None if parsed.user_id is None else str(parsed.user_id),
            "moved": applied,
        },
    )


async def _capture_lead_assign(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> dict[str, Any]:
    del actor
    lead = await crm_service.get_lead(session, parse_args(_LeadAssignArgs, args).lead_id)
    return {"assigned_to": None if lead.assigned_to is None else str(lead.assigned_to)}


async def _invert_lead_assign(session: AsyncSession, actor: ToolActor, record: UndoRecord) -> str:
    lead_id = UUID(str(record.args["lead_id"]))
    row = (
        await session.execute(
            text("SELECT assigned_to FROM leads WHERE id = :lid AND deleted_at IS NULL FOR UPDATE"),
            {"lid": lead_id},
        )
    ).first()
    if row is None:
        raise UndoRefusedError("that lead has been deleted, so there is nothing to give back")
    now = None if row[0] is None else str(row[0])
    if now != record.result_state.get("assigned_to"):
        raise UndoRefusedError("that lead has changed hands again since, so it was left alone")
    prior = record.prior_state.get("assigned_to")
    await crm_service.update_lead(
        session,
        lead_id,
        status=None,
        name=None,
        assignee=crm_service.AssigneeChange(user_id=None if prior is None else UUID(str(prior))),
        actor=str(actor.user_id),
    )
    return "The lead is back with its previous owner."


LEAD_ASSIGN: Final = ActionTool(
    name="lead_assign",
    tier="immediate",
    undo=Undo(capture=_capture_lead_assign, invert=_invert_lead_assign),
    permission="leads:write",
    object_type="lead",
    # The PATCH route writes no audit row (the lead's own timeline records it); an act a
    # machine performed needs one naming the person who asked.
    audit_action="lead.assigned",
    where="on the lead's own screen",
    schema=action_schema(
        "lead_assign",
        "Give one lead to a team member, or take it away from its owner. Find the person's "
        "id with `team_members`." + DOES_IT,
        {
            "lead_id": {"type": "string", "description": "The lead's id, never invented."},
            "user_id": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "The team member's id from `team_members`, or null for nobody.",
            },
        },
    ),
    plan=_plan_lead_assign,
    execute=_execute_lead_assign,
)


class _LeadRenameArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lead_id: UUID
    name: str


async def _plan_lead_rename(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    """The OLD name is not quoted: it is a caller's name, and this card is also a log line."""
    del actor
    parsed = parse_args(_LeadRenameArgs, args)
    name = _clean_name(parsed.name, what="lead's")
    await crm_service.get_lead(session, parsed.lead_id)
    return Plan(
        object_id=str(parsed.lead_id),
        title="Rename this lead",
        summary=f"Change this lead's name to “{name}”.",
        current=None,
        proposed=name,
        cost=None,
        reversal="You can change the name again on the lead's screen; the old name is not kept.",
        args={"lead_id": str(parsed.lead_id), "name": name},
    )


async def _execute_lead_rename(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    parsed = parse_args(_LeadRenameArgs, args)
    before = await crm_service.get_lead(session, parsed.lead_id)
    await crm_service.update_lead(
        session, parsed.lead_id, status=None, name=parsed.name, actor=str(actor.user_id)
    )
    applied = before.name != parsed.name
    return Executed(
        applied=applied,
        detail="The lead has its new name." if applied else "It already had that name.",
        # The name is a caller's personal data and `audit_log` is append-only.
        audit_summary={"renamed": applied},
    )


LEAD_RENAME: Final = ActionTool(
    name="lead_rename",
    tier="confirm",
    undo=None,
    permission="leads:write",
    object_type="lead",
    audit_action="lead.renamed",
    where="on the lead's own screen",
    schema=action_schema(
        "lead_rename",
        "Propose changing the name on one lead, for example to correct a misheard name."
        + PROPOSES_ONLY,
        {
            "lead_id": {"type": "string", "description": "The lead's id, never invented."},
            "name": {"type": "string", "description": "The corrected name, as the person said it."},
        },
    ),
    plan=_plan_lead_rename,
    execute=_execute_lead_rename,
)


class _DncRemoveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lead_id: UUID


async def _dnc_entry_for(session: AsyncSession, actor: ToolActor, lead_id: UUID) -> UUID:
    """The do-not-call entry suppressing this lead's number — found by the server from the
    lead, so the model is never told a number — or a refusal that says which kind it is."""
    from apps.api.compliance import dnc

    phone, _name = await crm_service.lead_phone(session, lead_id)
    row = (
        await session.execute(
            text(
                "SELECT id, scope, source FROM dnc_list WHERE phone_e164 = :p "
                "AND (tenant_id = :t OR tenant_id IS NULL) "
                "ORDER BY (scope = 'global') DESC LIMIT 1"
            ),
            {"p": phone, "t": actor.tenant_id},
        )
    ).first()
    if row is None:
        raise WriteRefusedError("that lead's number is not on the do-not-call list")
    source = None if row[2] is None else str(row[2])
    if not dnc.is_removable(scope=str(row[1]), source=source):
        # THE LAW PATH (hard rule 5): a consumer's own opt-out, a regulator's entry and the
        # platform-wide list are never lifted here, and `remove_entry` would refuse them too.
        raise WriteRefusedError(
            "that number is on the list because the person asked not to be called, or by a "
            "regulator or the platform-wide list, and that cannot be undone here — tell the "
            "person so, and that support can look at a genuine mistake"
        )
    return UUID(str(row[0]))


async def _plan_dnc_remove(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    parsed = parse_args(_DncRemoveArgs, args)
    entry_id = await _dnc_entry_for(session, actor, parsed.lead_id)
    return Plan(
        object_id=str(entry_id),
        title="Allow calls to this lead again",
        summary=(
            "Take this lead's number off your do-not-call list, where it was added by hand. "
            "Campaigns and call-backs may call it again afterwards."
        ),
        current="On your do-not-call list",
        proposed="Callable",
        cost=None,
        reversal="You can add the number back to the do-not-call list at any time.",
        args={"lead_id": str(parsed.lead_id), "entry_id": str(entry_id)},
    )


class _DncRemoveSigned(_DncRemoveArgs):
    entry_id: UUID


async def _execute_dnc_remove(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`dnc.remove_entry` — `DELETE /v1/dnc/{entry_id}`'s call, which re-checks removability
    inside the DELETE so a concurrent upgrade to an opt-out is never lifted."""
    from apps.api.compliance import dnc

    parsed = parse_args(_DncRemoveSigned, args)
    removal = await dnc.remove_entry(session, tenant_id=actor.tenant_id, entry_id=parsed.entry_id)
    return Executed(
        applied=True,
        detail="That number is off your do-not-call list.",
        audit_summary={"source": removal.source, "subject_ref": removal.subject_ref},
    )


DNC_REMOVE: Final = ActionTool(
    replans_as_asked=True,
    name="dnc_remove",
    tier="confirm",
    undo=None,
    permission="leads:dispatch",
    object_type="dnc_list",
    audit_action="dnc.removed",
    where="on the Do not call screen",
    schema=action_schema(
        "dnc_remove",
        "Propose taking one lead's number off this account's do-not-call list. Only an entry "
        "added by hand can be removed; a caller's own request not to be called never can, "
        "and you must say so if refused. Name the lead by id; you are never told the "
        "number." + PROPOSES_ONLY,
        {"lead_id": {"type": "string", "description": "The lead's id, never invented."}},
    ),
    plan=_plan_dnc_remove,
    execute=_execute_dnc_remove,
)


# =========================================================================================
# CALLS AND CALL-BACKS
# =========================================================================================


class _CallPlaceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: A lead on file, or null with `phone` for somebody who is not one yet.
    lead_id: UUID | None = None
    phone: Annotated[str, Field(max_length=32)] | None = None
    name: Annotated[str, Field(max_length=120)] | None = None
    agent_id: UUID
    #: THIS CALL's reason, which carries at most 150 characters (`crm/one_call.REASON_MAX`).
    note: Annotated[str, Field(max_length=150)] | None = None


async def _plan_call_place(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    """READ ONLY, and it asks the dial gate (`check_dispatch`) so a call the platform will
    refuse — calling hours, do-not-call, KYC, the pledge, credit, the big red switch — is
    refused here with the gate's own reason rather than after a click. The gate runs again
    at the click."""
    from apps.api.compliance.service import check_dispatch
    from apps.api.crm.one_call import normalised_phone

    parsed = parse_args(_CallPlaceArgs, args)
    if (parsed.lead_id is None) == (parsed.phone is None):
        raise WriteRefusedError("name the person by lead_id or by phone, exactly one of them")
    agent_name, _status = await _agent_name_status(session, parsed.agent_id)
    if parsed.lead_id is not None:
        phone, _name = await crm_service.lead_phone(session, parsed.lead_id)
        who = "this lead"
    else:
        assert parsed.phone is not None
        try:
            phone = normalised_phone(parsed.phone)
        except ProblemError as bad:
            raise WriteRefusedError(f"{bad.detail} Ask the person for the number again") from bad
        who = (strip_invisible(parsed.name.strip()) if parsed.name else "") or "this number"
    from apps.api.agents.dial_through import dial_through

    # The assignment the call would go through (D-1019), as `lead_dial.place_lead_call` finds.
    through = await dial_through(session, agent_id=parsed.agent_id, lead_id=parsed.lead_id)
    decision = await check_dispatch(
        session,
        tenant_id=actor.tenant_id,
        agent_id=parsed.agent_id,
        phone_e164=phone,
        campaign_id=through.campaign_id,
        number_id=through.number_id,
        line=through.line,
        unassigned=through.unassigned,
    )
    if not decision.allowed:
        raise WriteRefusedError(
            "this call cannot be placed right now and nothing was proposed — "
            f"{decision.rule}: {decision.reason}. Tell the person exactly this",
            plain=decision.reason,
        )
    note = None if parsed.note is None else (strip_invisible(parsed.note.strip()) or None)
    attempt = str(uuid4())
    return Plan(
        # A person not on file yet has no lead id until the click; the attempt names the
        # proposal in the audit row instead of the number (hard rule 6).
        object_id=str(parsed.lead_id) if parsed.lead_id else f"new:{attempt}",
        title=f"Call {who} now",
        summary=f"“{agent_name}” calls {who} now. Their phone rings as soon as you confirm.",
        current=None,
        proposed="A call now",
        cost=_BILLED_PER_MINUTE,
        reversal="A call cannot be taken back once it has started ringing.",
        args={
            "lead_id": str(parsed.lead_id) if parsed.lead_id else None,
            "phone": phone if parsed.lead_id is None else None,
            "name": parsed.name,
            "agent_id": str(parsed.agent_id),
            "note": note,
            # One attempt per proposal: the dial's idempotency key, so a retried confirm
            # answers with the first result rather than ringing twice.
            "attempt": attempt,
        },
    )


class _CallPlaceSigned(_CallPlaceArgs):
    attempt: UUID


async def _execute_call_place(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`crm.one_call.place_one_call` — the body of Make a call (`POST /v1/one-calls`), which
    dials through `crm.lead_dial.place_lead_call`: the gate runs again at the click, the
    claim is the button's, and the `lead.call_dispatched` row is written by the same code."""
    from apps.api.crm.one_call import OneCallIn, place_one_call

    parsed = parse_args(_CallPlaceSigned, args)
    result = await place_one_call(
        session,
        principal=_principal_of(actor),
        request=OneCallIn(
            lead_id=parsed.lead_id,
            phone=None if parsed.lead_id else parsed.phone,
            name=parsed.name,
            agent_id=parsed.agent_id,
            reason=parsed.note,
        ),
        idempotency_key=f"copilot:{parsed.attempt}",
        audit_extra={"via": "copilot"},
    )
    if result.status == "blocked":
        return Executed(
            applied=False,
            detail=f"The call was not placed: {result.blocked_reason}",
            audit_summary={"status": "blocked", "rule": result.blocked_rule},
        )
    return Executed(
        applied=True,
        detail="The call is being placed. It appears in Call logs as it happens.",
        audit_summary={"status": "queued", "agent_id": str(parsed.agent_id)},
    )


CALL_PLACE: Final = ActionTool(
    replans_as_asked=True,
    name="call_place",
    tier="confirm",
    undo=None,
    permission="leads:dispatch",
    object_type="lead",
    # `place_lead_call` writes `lead.call_dispatched` itself; this row records that the
    # person confirmed the assistant's proposal.
    audit_action="lead.call_requested",
    where="in Call logs",
    schema=action_schema(
        "call_place",
        "Propose having one of the account's agents call one person now: a lead by id, or a "
        "number the person gave you; on a free trial use `agent_test_call`. Every calling "
        "rule is checked first (hours, do-not-call, verification, credit); relay a refusal's "
        "reason, do not retry." + PROPOSES_ONLY,
        {
            "lead_id": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "The lead's id, never invented; null when calling a number.",
            },
            "phone": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "The number exactly as the person gave it; null with lead_id.",
            },
            "name": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "Who is being called, if the person said; else null.",
            },
            "agent_id": {
                "type": "string",
                "description": "The agent that makes the call, from `agents_list`.",
            },
            "note": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "A short note for the agent about why it is calling, or null.",
            },
        },
    ),
    plan=_plan_call_place,
    execute=_execute_call_place,
)


class _CallbackBookArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lead_id: UUID
    agent_id: UUID
    at: str
    #: The call-back route's own bound (`crm/swipe`): past it the stored note is cut short,
    #: so a longer one is refused and Pip shortens it.
    note: Annotated[str, Field(max_length=CALLBACK_NOTE_MAX)] | None


def _callback_time(raw: str, *, field: str) -> datetime:
    """`raw` read as India time and held to the call-back route's own window (09:00-21:00
    IST, two minutes to 30 days ahead: `swipe.check_schedule_time`), refused in its words."""
    from apps.api.crm.swipe import check_schedule_time

    instant = _ist_instant(raw, field=field)
    try:
        check_schedule_time(instant, now=datetime.now(UTC))
    except ProblemError as problem:
        raise WriteRefusedError(f"{problem.detail} Ask the person for another time") from problem
    return instant


async def _refuse_standing(
    session: AsyncSession, actor: ToolActor, *, agent_id: UUID, phone: str
) -> None:
    """The gate's refusals that waiting cannot lift, told before a card (D-893 F4)."""
    from apps.api.crm.swipe import standing_refusal

    refused = await standing_refusal(
        session, tenant_id=actor.tenant_id, agent_id=agent_id, phone=phone
    )
    if refused is not None:
        raise WriteRefusedError(
            f"the calling rules refuse this call-back whatever the time: {refused.reason}"
        )


async def _plan_callback_book(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    parsed = parse_args(_CallbackBookArgs, args)
    when = _callback_time(parsed.at, field="at")
    agent_name, _status = await _agent_name_status(session, parsed.agent_id)
    phone, _name = await crm_service.lead_phone(session, parsed.lead_id)
    await _refuse_standing(session, actor, agent_id=parsed.agent_id, phone=phone)
    note = None if parsed.note is None else (strip_invisible(parsed.note.strip()) or None)
    # Booking moves the lead's waiting call-back rather than adding a second one
    # (`swipe.schedule_lead_callback`), and gives it this agent and note.
    raw_waiting = (await _client_scheduled(session, parsed.lead_id))["requested_at"]
    waiting = None if raw_waiting is None else _ist_words(datetime.fromisoformat(raw_waiting))
    moves = (
        f" This moves the call-back already waiting for {waiting} and gives it this agent and note."
        if waiting
        else ""
    )
    return Plan(
        object_id=str(parsed.lead_id),
        title="Move this lead's call-back" if waiting else "Book a call-back",
        summary=(
            f"“{agent_name}” calls this lead back at {_ist_words(when)}. The call is placed "
            "automatically then, inside calling hours and only if every calling rule still "
            f"allows it.{moves}"
        ),
        current=waiting,
        proposed=_ist_words(when),
        cost=_BILLED_PER_MINUTE,
        reversal="You can cancel or move it from the Call-backs screen until it is placed.",
        args={
            "lead_id": str(parsed.lead_id),
            "agent_id": str(parsed.agent_id),
            "at": when.isoformat(),
            "note": note,
        },
    )


async def _execute_callback_book(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`swipe.schedule_lead_callback` — `POST /v1/leads/{id}/callback`'s function (D-893 F4):
    the 09:00-21:00 India window and the standing refusals apply exactly as for the button,
    and a lead's waiting call-back is moved rather than doubled."""
    from apps.api.crm.swipe import schedule_lead_callback

    parsed = parse_args(_CallbackBookArgs, args)
    when = datetime.fromisoformat(parsed.at)
    booked = await schedule_lead_callback(
        session,
        tenant_id=actor.tenant_id,
        lead_id=parsed.lead_id,
        at=when,
        note=parsed.note,
        agent_id=parsed.agent_id,
    )
    if booked.status == "blocked" or booked.callback_id is None:
        raise ProblemError.business_rule(
            "callback_blocked",
            booked.blocked_reason or "The calling rules refuse this call-back.",
        )
    return Executed(
        applied=True,
        detail=(
            f"The waiting call-back is moved to {_ist_words(when)}."
            if booked.rescheduled
            else f"Call-back booked for {_ist_words(when)}."
        ),
        audit_summary={
            "callback_id": str(booked.callback_id),
            "agent_id": str(parsed.agent_id),
            "rescheduled": booked.rescheduled,
        },
        object_id=str(booked.callback_id),
    )


_CLIENT_SCHEDULED: Final = (
    "SELECT id, requested_at, note, agent_id FROM scheduled_callbacks WHERE lead_id = :lid "
    "AND status = 'scheduled' AND source_execution_id LIKE :prefix "
    "ORDER BY created_at DESC LIMIT 1"
)


async def _client_scheduled(session: AsyncSession, lead_id: UUID) -> dict[str, Any]:
    """The lead's waiting client call-back, which a booking moves: its id, time, note and
    agent, or Nones."""
    from apps.api.callbacks import service as callbacks_service

    found = (
        await session.execute(
            text(_CLIENT_SCHEDULED),
            {"lid": lead_id, "prefix": f"{callbacks_service.CLIENT_SCHEDULE_PREFIX}%"},
        )
    ).first()
    if found is None:
        return {"callback_id": None, "requested_at": None, "note": None, "agent_id": None}
    return {
        "callback_id": str(found[0]),
        "requested_at": found[1].isoformat(),
        "note": found[2],
        "agent_id": str(found[3]),
    }


async def _capture_callback_book(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> dict[str, Any]:
    """Before: the lead's waiting client call-back, if any (booking moves it). After: the
    call-back the booking left, by the id the executor produced."""
    from apps.api.callbacks import service as callbacks_service

    del actor
    if args.get("callback_id"):
        row = await callbacks_service.get_callback(session, UUID(str(args["callback_id"])))
        assert row is not None  # the executor just wrote it
        return {
            "callback_id": str(args["callback_id"]),
            "status": row["status"],
            "requested_at": row["requested_at"].isoformat(),
        }
    return await _client_scheduled(session, UUID(str(args["lead_id"])))


async def _invert_callback_book(session: AsyncSession, actor: ToolActor, record: UndoRecord) -> str:
    """Cancel the booked call-back, or move a moved one back — through the call-back
    screen's own functions, only while it is still waiting at the time the booking set."""
    from apps.api.callbacks import service as callbacks_service
    from apps.api.crm.swipe import schedule_lead_callback

    callback_id = UUID(str(record.result_state["callback_id"]))
    row = (
        await session.execute(
            text(
                "SELECT status, requested_at, lead_id, note, agent_id FROM scheduled_callbacks "
                "WHERE id = :id "
                "FOR UPDATE"
            ),
            {"id": callback_id},
        )
    ).first()
    if row is None or row[0] != "scheduled":
        raise UndoRefusedError("that call-back is no longer waiting, so it was left as it is")
    if row[1].isoformat() != record.result_state.get("requested_at"):
        raise UndoRefusedError("that call-back has been moved since, so it was left as it is")
    prior_id = record.prior_state.get("callback_id")
    prior_at = record.prior_state.get("requested_at")
    if prior_id == str(callback_id) and prior_at:
        # The note and agent it had before the booking replaced them; a record written
        # before they were captured keeps the current ones.
        prior_agent = record.prior_state.get("agent_id")
        try:
            await schedule_lead_callback(
                session,
                tenant_id=actor.tenant_id,
                lead_id=UUID(str(row[2])),
                at=datetime.fromisoformat(prior_at),
                note=record.prior_state["note"] if "note" in record.prior_state else row[3],
                agent_id=UUID(str(prior_agent or row[4])),
            )
        except ProblemError as problem:
            raise UndoRefusedError(
                "its earlier time can no longer be used, so it stays where it is"
            ) from problem
        return f"The call-back is back at {_ist_words(datetime.fromisoformat(prior_at))}."
    await callbacks_service.cancel_one(session, callback_id, reason="Undone from the assistant.")
    return "The call-back is cancelled."


CALLBACK_BOOK: Final = ActionTool(
    name="callback_book",
    tier="confirm",
    undo=Undo(capture=_capture_callback_book, invert=_invert_callback_book),
    permission="leads:dispatch",
    object_type="callback",
    audit_action="callback.booked",
    where="on the Call-backs screen",
    schema=action_schema(
        "callback_book",
        "Propose booking an automatic call-back to one lead at a time the person gives. "
        "The platform places the call itself at that time." + PROPOSES_ONLY,
        {
            "lead_id": {"type": "string", "description": "The lead's id, never invented."},
            "agent_id": {
                "type": "string",
                "description": "The agent that will call, from `agents_list`.",
            },
            "at": {
                "type": "string",
                "description": "When, in India time, like 2026-10-12T10:30. Ask if not given.",
            },
            "note": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "What the call-back is about, or null.",
            },
        },
    ),
    plan=_plan_callback_book,
    execute=_execute_callback_book,
)


class _CallbackMoveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    callback_id: UUID
    at: str


async def _waiting_callback(session: AsyncSession, callback_id: UUID) -> dict[str, Any]:
    from apps.api.callbacks import service as callbacks_service

    row = await callbacks_service.get_callback(session, callback_id)
    if row is None:
        raise ProblemError.not_found("Call-back")
    if row["status"] != "scheduled":
        raise WriteRefusedError(
            f"that call-back is {row['status']}, not waiting, so it cannot be changed; "
            "offer `callback_book` for a new one",
            plain="That call-back already happened or was called off. Book a new one instead.",
        )
    return row


async def _plan_callback_reschedule(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    parsed = parse_args(_CallbackMoveArgs, args)
    when = _callback_time(parsed.at, field="at")
    row = await _waiting_callback(session, parsed.callback_id)
    await _refuse_standing(
        session, actor, agent_id=UUID(str(row["agent_id"])), phone=str(row["phone_e164"])
    )
    current = _ist_words(row["requested_at"])
    return Plan(
        object_id=str(parsed.callback_id),
        title="Move this call-back",
        summary=f"Move the call-back from {current} to {_ist_words(when)}.",
        current=current,
        proposed=_ist_words(when),
        cost=_BILLED_PER_MINUTE,
        reversal="You can move or cancel it again until it is placed.",
        args={"callback_id": str(parsed.callback_id), "at": when.isoformat()},
    )


async def _execute_callback_reschedule(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`swipe.change_callback` — `PATCH /v1/callbacks/{id}`'s function: it moves a WAITING
    promise, asks the standing refusals again, and changes nothing already being dialled."""
    parsed = parse_args(_CallbackMoveArgs, args)
    when = datetime.fromisoformat(parsed.at)
    applied = await _move_callback(session, actor, parsed.callback_id, when)
    return Executed(
        applied=applied,
        detail=(
            f"The call-back is now at {_ist_words(when)}."
            if applied
            else "The call-back could not be moved; it may already be under way."
        ),
        audit_summary={"moved": applied},
    )


async def _move_callback(
    session: AsyncSession, actor: ToolActor, callback_id: UUID, when: datetime
) -> bool:
    from apps.api.crm.swipe import change_callback, check_schedule_time

    # `change_callback` leaves the window to its caller, as `PATCH /v1/callbacks/{id}` asks
    # it first; a card confirmed after its time passed would otherwise ring at once.
    check_schedule_time(when, now=datetime.now(UTC))
    out = await change_callback(
        session, tenant_id=actor.tenant_id, callback_id=callback_id, change="move", at=when
    )
    if out.status == "blocked":
        raise ProblemError.business_rule(
            "callback_blocked", out.reason or "The calling rules refuse this call-back."
        )
    return out.status == "moved"


async def _capture_callback_time(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> dict[str, Any]:
    from apps.api.callbacks import service as callbacks_service

    del actor
    row = await callbacks_service.get_callback(session, UUID(str(args["callback_id"])))
    if row is None:
        return {"status": None, "requested_at": None}
    return {"status": row["status"], "requested_at": row["requested_at"].isoformat()}


async def _invert_callback_reschedule(
    session: AsyncSession, actor: ToolActor, record: UndoRecord
) -> str:
    """Move it back, through the same upsert, while it still waits at the time it was moved
    to and the earlier time is still inside the call-back window."""
    from apps.api.crm.swipe import check_schedule_time

    callback_id = UUID(str(record.args["callback_id"]))
    row = (
        await session.execute(
            text("SELECT status, requested_at FROM scheduled_callbacks WHERE id = :id FOR UPDATE"),
            {"id": callback_id},
        )
    ).first()
    if row is None or row[0] != "scheduled":
        raise UndoRefusedError("that call-back is no longer waiting, so it was left as it is")
    if row[1].isoformat() != record.result_state.get("requested_at"):
        raise UndoRefusedError("that call-back has been moved since, so it was left as it is")
    prior = datetime.fromisoformat(str(record.prior_state["requested_at"]))
    try:
        check_schedule_time(prior, now=datetime.now(UTC))
    except ProblemError as problem:
        raise UndoRefusedError(
            "its earlier time can no longer be used, so it stays where it is"
        ) from problem
    await _move_callback(session, actor, callback_id, prior)
    return f"The call-back is back at {_ist_words(prior)}."


CALLBACK_RESCHEDULE: Final = ActionTool(
    name="callback_reschedule",
    tier="confirm",
    undo=Undo(capture=_capture_callback_time, invert=_invert_callback_reschedule),
    permission="leads:dispatch",
    object_type="callback",
    audit_action="callback.rescheduled",
    where="on the Call-backs screen",
    schema=action_schema(
        "callback_reschedule",
        "Propose moving a waiting call-back to another time." + PROPOSES_ONLY,
        {
            "callback_id": {"type": "string", "description": "From `callbacks_list`."},
            "at": {
                "type": "string",
                "description": "The new time in India time, like 2026-10-12T10:30.",
            },
        },
    ),
    plan=_plan_callback_reschedule,
    execute=_execute_callback_reschedule,
)


class _CallbackCancelArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    callback_id: UUID


async def _plan_callback_cancel(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    del actor
    parsed = parse_args(_CallbackCancelArgs, args)
    row = await _waiting_callback(session, parsed.callback_id)
    when = _ist_words(row["requested_at"])
    return Plan(
        object_id=str(parsed.callback_id),
        title="Cancel this call-back",
        summary=f"Cancel the call-back due {when}. The caller will not be called.",
        current=f"Due {when}",
        proposed="Cancelled",
        cost=None,
        reversal="A cancelled call-back cannot be restored; book a new one instead.",
        args={"callback_id": str(parsed.callback_id)},
    )


async def _execute_callback_cancel(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`swipe.change_callback` — `DELETE /v1/callbacks/{id}`'s function."""
    from apps.api.crm.swipe import change_callback

    parsed = parse_args(_CallbackCancelArgs, args)
    out = await change_callback(
        session, tenant_id=actor.tenant_id, callback_id=parsed.callback_id, change="cancel"
    )
    if out.status != "cancelled":
        raise ProblemError.conflict(
            "callback_not_stoppable",
            "That call-back is no longer waiting, so it was not cancelled.",
        )
    return Executed(applied=True, detail="The call-back is cancelled.", audit_summary={})


CALLBACK_CANCEL: Final = ActionTool(
    name="callback_cancel",
    tier="confirm",
    undo=None,
    permission="leads:dispatch",
    object_type="callback",
    audit_action="callback.cancelled",
    where="on the Call-backs screen",
    schema=action_schema(
        "callback_cancel",
        "Propose cancelling a waiting call-back so the caller is not called." + PROPOSES_ONLY,
        {"callback_id": {"type": "string", "description": "From `callbacks_list`."}},
    ),
    plan=_plan_callback_cancel,
    execute=_execute_callback_cancel,
)


# =========================================================================================
# CAMPAIGNS
# =========================================================================================

CampaignClassification = Literal["service", "promotional"]

_CLASSIFICATION_WORDS: Final[dict[str, str]] = {
    "service": "service calls to existing customers",
    "promotional": "promotional calls",
}


async def _refuse_a_taken_campaign_name(session: AsyncSession, name: str) -> None:
    taken = (
        await session.execute(
            text(
                "SELECT count(*) FROM campaigns WHERE lower(name) = lower(:n) "
                "AND status <> 'cancelled'"
            ),
            {"n": name},
        )
    ).scalar()
    if taken:
        raise WriteRefusedError(
            "this account already has a campaign with that name, so ask the person for a "
            "different one rather than making a second"
        )


class _CampaignCreateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    agent_id: UUID
    classification: CampaignClassification
    purpose: Annotated[str, Field(max_length=400)] | None = None
    goal: Annotated[str, Field(max_length=400)] | None = None


async def _plan_campaign_create(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    del actor
    parsed = parse_args(_CampaignCreateArgs, args)
    name = _clean_name(parsed.name, what="campaign")
    purpose = brief_line(parsed.purpose, goal=False)
    goal = brief_line(parsed.goal, goal=True)
    agent_name, _status = await _agent_name_status(session, parsed.agent_id)
    await _refuse_a_taken_campaign_name(session, name)
    aim = f" Aim: {goal}." if goal else ""
    return Plan(
        object_id="",
        title="Create a draft campaign",
        summary=(
            f"Create a draft campaign “{name}” for {_CLASSIFICATION_WORDS[parsed.classification]}, "
            f"made by “{agent_name}”.{aim} A draft calls nobody: it needs contacts and a launch."
        ),
        current=None,
        proposed=f"{name} — draft",
        cost=None,
        reversal="Undo removes the draft while it is still empty.",
        args={
            "name": name,
            "agent_id": str(parsed.agent_id),
            "classification": parsed.classification,
            "purpose": purpose,
            "goal": goal,
        },
    )


async def _execute_campaign_create(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`campaigns_service.create_campaign` — `POST /v1/campaigns`'s call, with the create
    form's own defaults (three calls at a time, the platform's calling window, no number
    or template chosen yet)."""
    parsed = parse_args(_CampaignCreateArgs, args)
    campaign_id = await campaigns_service.create_campaign(
        session,
        tenant_id=actor.tenant_id,
        agent_id=parsed.agent_id,
        name=parsed.name,
        classification=parsed.classification,
        number_id=None,
        dlt_template_id=None,
        concurrency=3,
        purpose=brief_line(parsed.purpose, goal=False),
        goal=brief_line(parsed.goal, goal=True),
    )
    return Executed(
        applied=True,
        detail=f"“{parsed.name}” exists as a draft. Add contacts to it, then launch it.",
        audit_summary={"campaign_id": str(campaign_id), "classification": parsed.classification},
        object_id=str(campaign_id),
    )


async def _capture_campaign(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> dict[str, Any]:
    """Before a create there is no row; after it, the name and status the inverse needs."""
    del actor
    raw = args.get("campaign_id_created") or args.get("campaign_id")
    if not isinstance(raw, str):
        return {"exists": False}
    row = (
        await session.execute(
            text("SELECT name, status FROM campaigns WHERE id = :cid"), {"cid": UUID(raw)}
        )
    ).first()
    if row is None:
        return {"exists": False}
    return {"exists": True, "name": str(row[0]), "status": str(row[1])}


async def _invert_campaign_create(
    session: AsyncSession, actor: ToolActor, record: UndoRecord
) -> str:
    """Cancel the draft — `set_campaign_status` from `draft`, the primitive the pause and
    resume buttons use — only while it is the untouched, empty draft the assistant made."""
    del actor
    campaign_id = UUID(record.object_id)
    row = (
        await session.execute(
            text("SELECT name, status FROM campaigns WHERE id = :cid FOR UPDATE"),
            {"cid": campaign_id},
        )
    ).first()
    if row is None or str(row[1]) == "cancelled":
        raise UndoRefusedError("that campaign has already been removed")
    contacts = (
        await session.execute(
            text("SELECT count(*) FROM campaign_contacts WHERE campaign_id = :cid"),
            {"cid": campaign_id},
        )
    ).scalar()
    if str(row[1]) != "draft" or str(row[0]) != record.result_state.get("name") or contacts:
        raise UndoRefusedError(
            "that campaign has been changed or given contacts since it was created, so it was kept"
        )
    await campaigns_service.set_campaign_status(
        session, campaign_id=campaign_id, to_status="cancelled", from_statuses=("draft",)
    )
    return "The draft campaign has been removed."


# `run_immediate` asks the capture about the object a create PRODUCED under
# `<object_type>_id`, which for a clone collides with the SOURCE campaign's own argument.
# The clone therefore names its source `source_campaign_id`, and the create path reads the
# produced id from `campaign_id`.
async def _capture_campaign_created(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> dict[str, Any]:
    return await _capture_campaign(session, actor, {"campaign_id": args.get("campaign_id")})


CAMPAIGN_CREATE: Final = ActionTool(
    name="campaign_create",
    tier="immediate",
    undo=Undo(capture=_capture_campaign_created, invert=_invert_campaign_create),
    permission="leads:dispatch",
    object_type="campaign",
    audit_action="campaign.created",
    where="on the Campaigns screen",
    schema=action_schema(
        "campaign_create",
        "Create a new outbound campaign as a DRAFT. A draft calls nobody until it has "
        "contacts and somebody launches it. Ask for a missing name, agent or kind of calls "
        "in one short question first; ask why they call and the goal too." + DOES_IT,
        {
            "name": {"type": "string", "description": "What to call the campaign."},
            **BRIEF_SCHEMA,
            "agent_id": {"type": "string", "description": "The agent that makes the calls."},
            "classification": {
                "type": "string",
                "enum": list(_CLASSIFICATION_WORDS),
                "description": (
                    "`service` for calls to existing customers about their own business, such as "
                    "confirmations and reminders; `promotional` for offers."
                ),
            },
        },
    ),
    plan=_plan_campaign_create,
    execute=_execute_campaign_create,
)


class _CampaignCloneArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_campaign_id: UUID
    name: str | None


async def _plan_campaign_clone(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    del actor
    parsed = parse_args(_CampaignCloneArgs, args)
    source_name, _status = await _campaign_name_status(session, parsed.source_campaign_id)
    name = _clean_name(parsed.name or f"Copy of {source_name}"[:_MAX_NAME], what="campaign")
    await _refuse_a_taken_campaign_name(session, name)
    return Plan(
        object_id="",
        title="Copy this campaign",
        summary=(
            f"Create a draft “{name}” with the same agent, kind of calls, number, template, "
            f"calling hours and pace as “{source_name}”. Its contacts are NOT copied."
        ),
        current=None,
        proposed=f"{name} — draft",
        cost=None,
        reversal="Undo removes the copy while it is still empty.",
        args={"source_campaign_id": str(parsed.source_campaign_id), "name": name},
    )


async def _execute_campaign_clone(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`campaigns.controls.duplicate_campaign` — the Duplicate button's call — without the
    contacts. The consent declaration is not copied: it is a statement about a LIST."""
    parsed = parse_args(_CampaignCloneArgs, args)
    assert parsed.name is not None  # the planner always names it
    campaign_id, _ = await campaign_controls.duplicate_campaign(
        session,
        tenant_id=actor.tenant_id,
        source_id=parsed.source_campaign_id,
        name=parsed.name,
        with_unreached=False,
    )
    return Executed(
        applied=True,
        detail=f"“{parsed.name}” is a draft copy. Add contacts to it, then launch it.",
        audit_summary={
            "campaign_id": str(campaign_id),
            "source_campaign_id": str(parsed.source_campaign_id),
        },
        object_id=str(campaign_id),
    )


CAMPAIGN_CLONE: Final = ActionTool(
    name="campaign_clone",
    tier="immediate",
    undo=Undo(capture=_capture_campaign_created, invert=_invert_campaign_create),
    permission="leads:dispatch",
    object_type="campaign",
    audit_action="campaign.created",
    where="on the Campaigns screen",
    schema=action_schema(
        "campaign_clone",
        "Copy an existing campaign's settings into a new DRAFT, without its contacts." + DOES_IT,
        {
            "source_campaign_id": {
                "type": "string",
                "description": "The campaign to copy, from `campaigns_list` or the SCREEN STATE.",
            },
            "name": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "A name for the copy, or null for 'Copy of …'.",
            },
        },
    ),
    plan=_plan_campaign_clone,
    execute=_execute_campaign_clone,
)


class _CampaignScheduleArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    campaign_id: UUID
    start_at: str


async def _plan_campaign_schedule(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    from apps.api.campaigns.scheduling import MAX_HORIZON

    parsed = parse_args(_CampaignScheduleArgs, args)
    when = _ist_instant(parsed.start_at, field="start_at")
    name, status = await _campaign_name_status(session, parsed.campaign_id)
    if status in ("running", "paused"):
        raise WriteRefusedError(
            f"“{name}” is {status}: it has already started, so it cannot be scheduled. "
            "Tell the person; `campaign_repeat` sets it to start again on a pattern",
            plain="That campaign has already started, so it can't be given a start time.",
        )
    if status not in ("draft", "scheduled"):
        raise WriteRefusedError(
            f"“{name}” is {status}, so it cannot be scheduled. Offer `campaign_launch` to "
            "start it again now, or `campaign_clone` to copy it into a new draft",
            plain="That campaign has finished. Start it again or copy it instead.",
        )
    await refuse_archived_campaign(session, parsed.campaign_id, name)
    # `schedule_campaign` refuses both of these after the click; asked here, the model can
    # ask the person for another time instead.
    now = datetime.now(UTC)
    if when <= now or when > now + MAX_HORIZON:
        raise WriteRefusedError(
            f"`start_at` must be in the future and at most {MAX_HORIZON.days} days ahead; "
            "ask the person for another time",
            plain=f"Pick a start time in the next {MAX_HORIZON.days} days.",
        )
    await check_before_schedule(session, tenant_id=actor.tenant_id, campaign_id=parsed.campaign_id)
    blockers = await campaigns_service.launch_blockers(
        session, tenant_id=actor.tenant_id, campaign_id=parsed.campaign_id
    )
    warning = (
        " Right now it could not start: "
        + "; ".join(blocker.reason for blocker in blockers)
        + ". If that is still true at the start time, it does not start."
        if blockers
        else ""
    )
    return Plan(
        object_id=str(parsed.campaign_id),
        title="Schedule this campaign",
        summary=(
            f"Start dialling “{name}” at {_ist_words(when)}, inside its calling hours. Every "
            f"launch check runs again at that time.{warning}"
        ),
        current=status,
        proposed=f"Starts {_ist_words(when)}",
        cost=_BILLED_PER_MINUTE,
        reversal=(
            "You can cancel the schedule before it starts. Calls already placed cannot be recalled."
        ),
        args={"campaign_id": str(parsed.campaign_id), "start_at": when.isoformat()},
    )


async def _execute_campaign_schedule(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`scheduling.schedule_campaign` — `POST /v1/campaigns/{id}/schedule`'s call, behind
    the same `check_before_schedule` refusal."""
    from apps.api.campaigns import scheduling

    parsed = parse_args(_CampaignScheduleArgs, args)
    await check_before_schedule(session, tenant_id=actor.tenant_id, campaign_id=parsed.campaign_id)
    result = await scheduling.schedule_campaign(
        session,
        tenant_id=actor.tenant_id,
        campaign_id=parsed.campaign_id,
        start_at=datetime.fromisoformat(parsed.start_at),
    )
    return Executed(
        applied=True,
        detail=(
            f"Scheduled. The first call goes out no earlier than "
            f"{_ist_words(result.first_dial_not_before)}."
        ),
        audit_summary={"start_at": result.start_at.isoformat()},
    )


async def _capture_campaign_schedule(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> dict[str, Any]:
    del actor
    row = (
        await session.execute(
            text("SELECT status, schedule FROM campaigns WHERE id = :id"),
            {"id": UUID(str(args["campaign_id"]))},
        )
    ).first()
    if row is None:  # pragma: no cover - the planner 404'd an absent campaign
        raise ProblemError.not_found("Campaign")
    return {"status": str(row[0]), "schedule": row[1]}


async def _invert_campaign_schedule(
    session: AsyncSession, actor: ToolActor, record: UndoRecord
) -> str:
    """Back to a draft (`unschedule_campaign`, the Cancel schedule button) or to the start it
    had before (`schedule_campaign`), while it has not started and still holds this time."""
    from apps.api.campaigns import scheduling

    campaign_id = UUID(str(record.args["campaign_id"]))
    row = (
        await session.execute(
            text("SELECT status, schedule FROM campaigns WHERE id = :id FOR UPDATE"),
            {"id": campaign_id},
        )
    ).first()
    if (
        row is None
        or str(row[0]) != record.result_state.get("status")
        or (row[1] != record.result_state.get("schedule"))
    ):
        raise UndoRefusedError(
            "that campaign has started or been changed since, so it was left as it is"
        )
    prior_schedule = record.prior_state.get("schedule")
    if record.prior_state.get("status") == "draft" or not prior_schedule:
        await scheduling.unschedule_campaign(
            session, tenant_id=actor.tenant_id, campaign_id=campaign_id
        )
        return "The scheduled start is cancelled; the campaign is a draft again."
    if prior_schedule.get("kind") != scheduling.ONE_TIME:
        raise UndoRefusedError(
            "it repeated before, and that cannot be put back from here; set it on the "
            "campaign's screen"
        )
    start = datetime.fromisoformat(str(prior_schedule["start_at"]))
    if start <= datetime.now(UTC):
        raise UndoRefusedError("its earlier start has passed, so it stays where it is")
    await scheduling.schedule_campaign(
        session, tenant_id=actor.tenant_id, campaign_id=campaign_id, start_at=start
    )
    return f"The campaign starts at {_ist_words(start)} again."


CAMPAIGN_SCHEDULE: Final = ActionTool(
    name="campaign_schedule",
    tier="confirm",
    undo=Undo(capture=_capture_campaign_schedule, invert=_invert_campaign_schedule),
    permission="leads:dispatch",
    object_type="campaign",
    audit_action="campaign.scheduled",
    where="on the campaign's own screen",
    schema=action_schema(
        "campaign_schedule",
        "Propose starting a draft campaign automatically at a later time. Every launch "
        "check runs again at that time." + PROPOSES_ONLY,
        {
            "campaign_id": {"type": "string", "description": "The campaign's id."},
            "start_at": {
                "type": "string",
                "description": "When to start, in India time, like 2026-10-12T10:30.",
            },
        },
    ),
    plan=_plan_campaign_schedule,
    execute=_execute_campaign_schedule,
)


class _CampaignIdArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    campaign_id: UUID


async def _plan_campaign_unschedule(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    del actor
    parsed = parse_args(_CampaignIdArgs, args)
    name, status = await _campaign_name_status(session, parsed.campaign_id)
    # Keyed on the schedule, as `unschedule_campaign` is: a RUNNING campaign that repeats
    # has a start to cancel too (its next one), and the campaign screen offers that stop.
    scheduled = (
        await session.execute(
            text("SELECT schedule IS NOT NULL FROM campaigns WHERE id = :cid"),
            {"cid": parsed.campaign_id},
        )
    ).scalar()
    if not scheduled:
        raise WriteRefusedError(
            f"“{name}” is {status} and has no scheduled or repeating start to cancel. "
            "Tell the person; to stop calls going out now, `campaign_pause` does that",
            plain="That campaign has no scheduled start to cancel.",
        )
    if status != "scheduled":
        return Plan(
            object_id=str(parsed.campaign_id),
            title="Stop this campaign repeating",
            summary=(
                f"“{name}” will not start again on its own. It is {status} now and that does "
                "not change: calls already going out continue."
            ),
            current=f"{status}, repeating",
            proposed=f"{status}, not repeating",
            cost=None,
            reversal="You can set it to repeat again from the campaign's screen.",
            args={"campaign_id": str(parsed.campaign_id)},
        )
    return Plan(
        object_id=str(parsed.campaign_id),
        title="Cancel this campaign's scheduled start",
        summary=f"“{name}” will not start on its own; it goes back to being a draft.",
        current="scheduled",
        proposed="draft",
        cost=None,
        reversal="You can schedule or launch it again later.",
        args={"campaign_id": str(parsed.campaign_id)},
    )


async def _execute_campaign_unschedule(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`scheduling.unschedule_campaign` — `DELETE /v1/campaigns/{id}/schedule`'s call."""
    from apps.api.campaigns import scheduling

    parsed = parse_args(_CampaignIdArgs, args)
    result = await scheduling.unschedule_campaign(
        session, tenant_id=actor.tenant_id, campaign_id=parsed.campaign_id
    )
    return Executed(
        applied=True,
        detail=(
            "The scheduled start is cancelled; the campaign is a draft again."
            if result.status == "draft"
            else f"It will not start again on its own; it is still {result.status}."
        ),
        audit_summary={"kind": result.kind},
    )


CAMPAIGN_UNSCHEDULE: Final = ActionTool(
    name="campaign_unschedule",
    tier="confirm",
    undo=None,
    permission="leads:dispatch",
    object_type="campaign",
    audit_action="campaign.schedule_cancelled",
    where="on the campaign's own screen",
    schema=action_schema(
        "campaign_unschedule",
        "Propose cancelling a campaign's scheduled start, so it stays a draft." + PROPOSES_ONLY,
        {"campaign_id": {"type": "string", "description": "The campaign's id."}},
    ),
    plan=_plan_campaign_unschedule,
    execute=_execute_campaign_unschedule,
)


async def _plan_campaign_resume(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    parsed = parse_args(_CampaignIdArgs, args)
    name, status = await _campaign_name_status(session, parsed.campaign_id)
    if status != "paused":
        start_again = status in ("draft", "scheduled", "cancelled", "completed")
        raise WriteRefusedError(
            f"“{name}” is {status}, not paused, so there is nothing to resume"
            + ("; `campaign_launch` starts it" if start_again else ""),
            plain=(
                "That campaign isn't paused, so it is started rather than resumed."
                if start_again
                else "That campaign isn't paused, so there is nothing to resume."
            ),
        )
    # The executor's two refusals, asked before the card rather than after the click: an
    # archived agent or campaign, or an automatic pause whose cause still holds. Their
    # `ProblemError`s reach the model as the platform's own refusal and remedy.
    await campaigns_service.assert_agent_still_assignable(session, campaign_id=parsed.campaign_id)
    await campaign_controls.assert_resumable(
        session, tenant_id=actor.tenant_id, campaign_id=parsed.campaign_id
    )
    pending = (
        await session.execute(
            text(
                "SELECT count(*) FROM campaign_contacts WHERE campaign_id = :cid "
                "AND status = 'pending'"
            ),
            {"cid": parsed.campaign_id},
        )
    ).scalar()
    return Plan(
        object_id=str(parsed.campaign_id),
        title="Resume calling on this campaign",
        summary=(
            f"Start dialling “{name}” again; {int(pending or 0)} contact(s) are still waiting. "
            "Every call is still checked against do-not-call, calling hours and credit."
        ),
        current="paused",
        proposed="running",
        cost=_BILLED_PER_MINUTE,
        reversal="You can pause it again. Calls already placed cannot be recalled.",
        args={"campaign_id": str(parsed.campaign_id)},
    )


async def _execute_campaign_resume(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`POST /v1/campaigns/{id}/resume`'s three calls: the archived-agent refusal, the
    automatic-pause refusal (`controls.assert_resumable`), then the CAS from `paused`."""
    parsed = parse_args(_CampaignIdArgs, args)
    await campaigns_service.assert_agent_still_assignable(session, campaign_id=parsed.campaign_id)
    await campaign_controls.assert_resumable(
        session, tenant_id=actor.tenant_id, campaign_id=parsed.campaign_id
    )
    moved = await campaigns_service.set_campaign_status(
        session, campaign_id=parsed.campaign_id, to_status="running", from_statuses=("paused",)
    )
    return Executed(
        applied=moved,
        detail="Dialling has resumed." if moved else "It was already running.",
        audit_summary={"moved": moved},
    )


CAMPAIGN_RESUME: Final = ActionTool(
    name="campaign_resume",
    tier="confirm",
    undo=None,
    permission="leads:dispatch",
    object_type="campaign",
    audit_action="campaign.resumed",
    where="on the campaign's own screen",
    schema=action_schema(
        "campaign_resume",
        "Propose resuming a paused campaign, so it starts dialling again." + PROPOSES_ONLY,
        {"campaign_id": {"type": "string", "description": "The campaign's id."}},
    ),
    plan=_plan_campaign_resume,
    execute=_execute_campaign_resume,
)


# =========================================================================================
# AGENTS
# =========================================================================================


class _AgentEditArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID
    language_primary: OfferedLanguage | None
    voice_id: Annotated[str, Field(max_length=200)] | None
    #: Read only from records written before D-1021, when the notices were an agent's; a
    #: request naming either is refused (they are the account's, `account_switch_set`).
    ai_disclosure_enabled: bool | None = None
    recording_notice_enabled: bool | None = None
    #: The script's opening line (D-854). `OpeningLineIn`'s bound; absent on older records.
    opening_line: Annotated[str, Field(max_length=1000)] | None = None
    #: A "both" agent's opening on the calls it places (D-920); absent on older records.
    outbound_opening_line: Annotated[str, Field(max_length=1000)] | None = None


_AGENT_EDIT_COLUMNS: Final = "a.status, a.language_primary, a.engine_voice_id, pv.body, a.direction"


async def _agent_settings(session: AsyncSession, agent_id: UUID) -> dict[str, Any]:
    await assert_visible(session, "agent", agent_id)
    row = (
        await session.execute(
            # The opening line is read from the version callers hear, as the roster reads it.
            text(
                f"SELECT {_AGENT_EDIT_COLUMNS} FROM agents a "
                "LEFT JOIN prompt_versions pv "
                "ON pv.id = COALESCE(a.live_prompt_id, a.system_prompt_id) "
                "WHERE a.id = :aid AND a.deleted_at IS NULL"
            ),
            {"aid": agent_id},
        )
    ).first()
    if row is None:  # pragma: no cover - `assert_visible` has already 404'd an absent row
        raise ProblemError.not_found("Agent")
    return {
        "status": str(row[0]),
        "language_primary": str(row[1]),
        "voice_id": None if row[2] is None else str(row[2]),
        "opening_line": opening_line_of(row[3]),
        "outbound_opening_line": outbound_opening_of(row[3]),
        "direction": str(row[4]),
    }


async def _voice_labels(session: AsyncSession, ids: Sequence[str]) -> dict[str, str]:
    """The display name of each catalogue voice id, from the platform catalogue (the name the
    Voices screen shows). An id with no row is left out, and the card says "another voice"
    rather than the id: a catalogue id is our own key and means nothing to the owner."""
    wanted = [voice for voice in ids if voice]
    if not wanted:
        return {}
    rows = await session.execute(
        text("SELECT voice_id, label FROM platform_voice_catalog WHERE voice_id = ANY(:ids)"),
        {"ids": wanted},
    )
    return {str(row[0]): strip_invisible(str(row[1])) for row in rows}


def _describe_edit(
    parsed: _AgentEditArgs, current: dict[str, Any], voices: Mapping[str, str]
) -> tuple[list[str], list[str]]:
    """What changes, as `(was, becomes)` phrases — only for the fields the request names.
    `voices` names catalogue voices (`_voice_labels`)."""
    was: list[str] = []
    becomes: list[str] = []
    if parsed.language_primary is not None:
        was.append(
            "speaks "
            + LANGUAGE_LABELS.get(current["language_primary"], current["language_primary"])
        )
        becomes.append(f"speaks {LANGUAGE_LABELS[parsed.language_primary]}")
    if parsed.voice_id is not None:
        before = current["voice_id"]
        if not before:
            was.append("the default voice")
        else:
            was.append(f"voice {voices[before]}" if before in voices else "its current voice")
        after = parsed.voice_id.strip()
        becomes.append(f"voice {voices[after]}" if after in voices else "a different voice")
    if parsed.opening_line is not None:
        was.append(f"opens with “{current['opening_line'] or 'nothing written yet'}”")
        becomes.append(f"opens with “{strip_invisible(parsed.opening_line.strip())}”")
    if parsed.outbound_opening_line is not None:
        placed = current["outbound_opening_line"] or "nothing written yet"
        was.append(f"opens calls it places with “{placed}”")
        line = strip_invisible(parsed.outbound_opening_line.strip())
        becomes.append(f"opens calls it places with “{line}”")
    return was, becomes


def _opening_line_problem(
    line: str,
    current: dict[str, Any],
    language: str,
    *,
    said: Sequence[str],
    field: str = "opening_line",
) -> WriteRefusedError | None:
    """Why Pip may not write this opening line, or None: blank, or a textbook word callers do
    not say (D-832's spoken-style list). A word the line already had, or one the person wrote
    in this conversation, is the owner's (`quotes.owners_wording`, as the form fill judges)."""
    if not line:
        return WriteRefusedError(
            f"the `{field}` was blank, so ask the person what the agent should say first",
            plain="The opening line was empty.",
        )
    problem = textbook_problem(field, line, language, allowed=owners_wording(current[field], said))
    if problem is None:
        return None
    return WriteRefusedError(problem, plain="The opening line used words callers do not say.")


async def _plan_agent_edit_common(
    session: AsyncSession, args: Mapping[str, Any], *, live: bool, said: Sequence[str] = ()
) -> tuple[_AgentEditArgs, Plan]:
    parsed = parse_args(_AgentEditArgs, args)
    if parsed.ai_disclosure_enabled is not None or parsed.recording_notice_enabled is not None:
        raise WriteRefusedError(
            "the AI and recording notices are one switch each for the whole account, not "
            "per agent — use `account_switch_set` (`ai_notice`, `recording_notice`)",
            plain="Notices are set for the whole account now.",
        )
    current = await _agent_settings(session, parsed.agent_id)
    if (
        parsed.outbound_opening_line is not None
        and parsed.opening_line is None
        and current["direction"] != "both"
    ):
        # An agent that only places calls (or only answers) has one opening, `opening_line`;
        # a line written "for the calls it places" is that one, not a request to refuse.
        parsed = parsed.model_copy(
            update={"opening_line": parsed.outbound_opening_line, "outbound_opening_line": None}
        )
    name, _status = await _agent_name_status(session, parsed.agent_id)
    voices = await _voice_labels(
        session, [v.strip() for v in (current["voice_id"], parsed.voice_id) if v is not None]
    )
    was, becomes = _describe_edit(parsed, current, voices)
    if not becomes:
        raise WriteRefusedError("name at least one thing to change on the agent")
    if live and current["status"] != "live":
        raise WriteRefusedError(
            "that agent is not live, so use `agent_edit`, which applies at once with an Undo"
        )
    if not live and current["status"] == "live":
        raise WriteRefusedError(
            "that agent is live, so this change would reach callers at once — use "
            "`agent_edit_live`, which the person confirms first"
        )
    opening_line = None
    if parsed.opening_line is not None:
        opening_line = strip_invisible(parsed.opening_line.strip())
        problem = _opening_line_problem(
            opening_line, current, parsed.language_primary or current["language_primary"], said=said
        )
        if problem is not None:
            raise problem
    outbound_opening_line = None
    if parsed.outbound_opening_line is not None:
        if current["direction"] != "both":
            raise WriteRefusedError(
                "only an agent that answers calls and also places them has an opening line "
                "for the calls it places; change `opening_line` instead"
            )
        outbound_opening_line = strip_invisible(parsed.outbound_opening_line.strip())
        problem = _opening_line_problem(
            outbound_opening_line,
            current,
            parsed.language_primary or current["language_primary"],
            said=said,
            field="outbound_opening_line",
        )
        if problem is not None:
            raise problem
    plan = Plan(
        object_id=str(parsed.agent_id),
        title="Change this agent" if not live else "Change this live agent",
        summary=(
            f"On “{name}”: "
            + "; ".join(becomes)
            + "."
            + (
                " Callers hear it from their next call."
                if live
                else " It is not live, so no caller hears it yet."
            )
        ),
        current="; ".join(was),
        proposed="; ".join(becomes),
        cost=None,
        reversal=(
            "Change it back the same way. Calls already taken are not affected."
            if live
            else "Undo puts every one of these back."
        ),
        args={
            "agent_id": str(parsed.agent_id),
            "language_primary": parsed.language_primary,
            "voice_id": None
            if parsed.voice_id is None
            else strip_invisible(parsed.voice_id.strip()),
            "opening_line": opening_line,
            "outbound_opening_line": outbound_opening_line,
        },
    )
    return parsed, plan


async def _apply_agent_settings(
    session: AsyncSession,
    actor: ToolActor,
    *,
    agent_id: UUID,
    language_primary: str | None,
    voice_id: str | None,
    opening_line: str | None = None,
    outbound_opening_line: str | None = None,
) -> None:
    """The console buttons, in one savepoint: `lifecycle.update_agent`, which checks the voice
    against the voice platform's catalogue, then the opening line through
    `PUT .../script/opening-line`'s own function, which refuses a line over the greeting
    budget (D-846). Each re-publishes a live agent itself."""
    async with session.begin_nested():
        await _apply_voice_and_opening(
            session,
            actor,
            agent_id=agent_id,
            language_primary=language_primary,
            voice_id=voice_id,
            opening_line=opening_line,
            outbound_opening_line=outbound_opening_line,
        )


async def _apply_voice_and_opening(
    session: AsyncSession,
    actor: ToolActor,
    *,
    agent_id: UUID,
    language_primary: str | None,
    voice_id: str | None,
    opening_line: str | None,
    outbound_opening_line: str | None = None,
) -> None:
    from apps.api.agents.script_builder import replace_opening_line

    if language_primary is not None or voice_id is not None:
        await lifecycle.update_agent(
            session,
            tenant_id=actor.tenant_id,
            agent_id=agent_id,
            language_primary=language_primary,
            engine_voice_id=voice_id,
            set_engine_voice_id=voice_id is not None,
        )
    if opening_line is not None:
        await replace_opening_line(
            session,
            tenant_id=actor.tenant_id,
            agent_id=agent_id,
            opening_line=opening_line,
            created_by=actor.user_id,
        )
    if outbound_opening_line is not None:
        await replace_opening_line(
            session,
            tenant_id=actor.tenant_id,
            agent_id=agent_id,
            opening_line=outbound_opening_line,
            created_by=actor.user_id,
            placed=True,
        )


async def _execute_agent_edit(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    parsed = parse_args(_AgentEditArgs, args)
    if parsed.ai_disclosure_enabled is not None or parsed.recording_notice_enabled is not None:
        # A card proposed before D-1021 moved the notices to the account.
        raise WriteRefusedError(
            "the notices are the account's now — propose `account_switch_set` instead",
            plain="Notices are set for the whole account now.",
        )
    before = await _agent_settings(session, parsed.agent_id)
    await _apply_agent_settings(
        session,
        actor,
        agent_id=parsed.agent_id,
        language_primary=parsed.language_primary,
        voice_id=parsed.voice_id,
        opening_line=parsed.opening_line,
        outbound_opening_line=parsed.outbound_opening_line,
    )
    after = await _agent_settings(session, parsed.agent_id)
    changed = sorted(key for key in before if key != "status" and before[key] != after[key])
    return Executed(
        applied=bool(changed),
        detail=(
            "The agent is updated: " + ", ".join(key.replace("_", " ") for key in changed) + "."
            if changed
            else "The agent already had those settings, so nothing changed."
        ),
        audit_summary={"agent_id": str(parsed.agent_id), "fields": changed},
    )


async def _plan_agent_edit(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    _parsed, plan = await _plan_agent_edit_common(session, args, live=False, said=actor.said)
    return plan


async def _plan_agent_edit_live(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    _parsed, plan = await _plan_agent_edit_common(session, args, live=True, said=actor.said)
    return plan


async def _capture_agent_edit(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> dict[str, Any]:
    del actor
    return await _agent_settings(session, parse_args(_AgentEditArgs, args).agent_id)


async def _invert_agent_edit(session: AsyncSession, actor: ToolActor, record: UndoRecord) -> str:
    """Put back the fields the edit changed, through the same three buttons — only while the
    agent still holds what the edit left and is still not live. Compared WITHOUT a row lock,
    because two of the three services lock the row in their own transaction."""
    agent_id = UUID(str(record.args["agent_id"]))
    now = await _agent_settings(session, agent_id)
    if now["status"] == "live":
        raise UndoRefusedError(
            "that agent has gone live since, so changing it back would reach callers — change "
            "it on the Agents screen instead"
        )
    # Only the keys the record captured: one written before the opening line was captured
    # (D-854) has none, and its absence is not a change.
    kept = [key for key in now if key != "status" and key in record.result_state]
    if any(now[key] != record.result_state[key] for key in kept):
        raise UndoRefusedError("that agent has been changed again since, so it was left alone")
    prior = record.prior_state
    changed = {key for key in kept if key in prior and prior[key] != now[key]}
    if "voice_id" in changed and prior.get("voice_id") is None:
        raise UndoRefusedError(
            "the agent had no voice chosen before, so there is no voice to put back — pick one "
            "on the Agents screen"
        )
    if "opening_line" in changed and not prior["opening_line"]:
        raise UndoRefusedError(
            "the agent had no opening line before, so there is none to put back — ask the "
            "person for the line they want instead"
        )
    if "outbound_opening_line" in changed and not prior["outbound_opening_line"]:
        raise UndoRefusedError(
            "the agent had no opening line of its own for the calls it places, so there is "
            "none to put back — ask the person for the line they want instead"
        )
    await _apply_agent_settings(
        session,
        actor,
        agent_id=agent_id,
        language_primary=prior["language_primary"] if "language_primary" in changed else None,
        voice_id=prior["voice_id"] if "voice_id" in changed else None,
        opening_line=prior["opening_line"] if "opening_line" in changed else None,
        outbound_opening_line=(
            prior["outbound_opening_line"] if "outbound_opening_line" in changed else None
        ),
    )
    return "The agent's settings are back as they were."


_AGENT_EDIT_PROPERTIES: Final[dict[str, Any]] = {
    "agent_id": {"type": "string", "description": "The agent's id, never invented."},
    "language_primary": {
        "anyOf": [{"type": "string", "enum": list(BUILT_LANGUAGES)}, {"type": "null"}],
        "description": "The language it should mainly speak, or null to leave it. "
        + LANGUAGE_CHOICE_NOTE,
    },
    "voice_id": {
        "anyOf": [{"type": "string"}, {"type": "null"}],
        "description": "A voice id from `voices_offered`, or null to leave it.",
    },
    "opening_line": {
        "anyOf": [{"type": "string"}, {"type": "null"}],
        "description": "The script's first line, in its language, or null to leave it.",
    },
    "outbound_opening_line": {
        "anyOf": [{"type": "string"}, {"type": "null"}],
        "description": (
            "For an agent that answers and places calls only: its first line on a call it "
            "places (who, which business, why it calls), or null to leave it."
        ),
    },
}

AGENT_EDIT: Final = ActionTool(
    name="agent_edit",
    tier="immediate",
    undo=Undo(capture=_capture_agent_edit, invert=_invert_agent_edit),
    permission="org:manage",
    object_type="agent",
    audit_action="agent.updated",
    where="under Agents in your dashboard",
    schema=action_schema(
        "agent_edit",
        "Change a DRAFT or PAUSED agent's language, voice or opening lines. The AI and "
        "recording notices are the account's, `account_switch_set`. For a LIVE agent use "
        "`agent_edit_live`." + DOES_IT,
        _AGENT_EDIT_PROPERTIES,
    ),
    plan=_plan_agent_edit,
    execute=_execute_agent_edit,
)

AGENT_EDIT_LIVE: Final = ActionTool(
    name="agent_edit_live",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="agent",
    audit_action="agent.updated",
    where="under Agents in your dashboard",
    schema=action_schema(
        "agent_edit_live",
        "Propose changing a LIVE agent's language, voice or opening lines. Callers hear "
        "the change from their next call. For a draft or paused agent use `agent_edit`."
        + PROPOSES_ONLY,
        _AGENT_EDIT_PROPERTIES,
    ),
    plan=_plan_agent_edit_live,
    execute=_execute_agent_edit,
)
#: The type names a model writes for the five a field may have.
_TYPE_SPELLINGS: Final = {
    "string": "text",
    "str": "text",
    "boolean": "bool",
    "yes/no": "bool",
    "yes_no": "bool",
    "integer": "number",
    "int": "number",
    "float": "number",
    "choice": "enum",
    "select": "enum",
    "options": "enum",
    "datetime": "date",
}


class _CaptureField(BaseModel):
    """One detail as Pip names it. Only the label is required: a model on a provider that
    does not enforce the strict schema leaves out what it considers obvious (founder, 3 Nov
    2026, "`fields` was missing or the wrong shape" four times over), so the key is made
    from the label and the rest default the way the Settings tab's form does."""

    model_config = ConfigDict(extra="forbid")

    key: str = ""
    label: str
    type: Literal["text", "number", "bool", "enum", "date"] = "text"
    enum_values: list[str] | None = None
    reason: str = ""
    required: bool = False

    @model_validator(mode="before")
    @classmethod
    def _as_written(cls, raw: Any) -> Any:
        if not isinstance(raw, dict):
            return raw
        fixed = {k: v for k, v in raw.items() if v is not None}
        kind = str(fixed.get("type", "text")).strip().lower()
        fixed["type"] = _TYPE_SPELLINGS.get(kind, kind)
        if not fixed.get("key"):
            slug = re.sub(r"[^a-z0-9]+", "_", str(fixed.get("label", "")).lower()).strip("_")
            fixed["key"] = re.sub(r"^[^a-z]+", "", slug)[:40].rstrip("_")
        return fixed


class _NotesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job: Literal["campaign", "line"]
    job_id: UUID
    fields: Annotated[list[_CaptureField], Field(max_length=40)]


def _extraction_fields(raw: list[Any]) -> list[Any]:
    """Through `ExtractionField` itself, so its validators run exactly as on the form."""
    from calevate_shared.extraction import ExtractionField
    from pydantic import ValidationError

    try:
        return [ExtractionField.model_validate(item) for item in raw]
    except ValidationError as exc:
        raise WriteRefusedError(
            "one of the fields is not valid: keys are lower-case letters, digits and "
            "underscores, and an `enum` field needs its choices"
        ) from exc


async def _plan_notes_set(session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]) -> Plan:
    """What one campaign or line notes (D-1028). A job's list is read on its next call, so the
    change is confirmed first and carries the digest of the list the card showed: a confirm
    that lands after the list changed on the screen is refused rather than replacing it."""
    del actor
    from apps.api.agents.extraction_routes import validate_fields
    from apps.api.campaigns.notes import read_notes

    parsed = parse_args(_NotesArgs, args)
    fields = _extraction_fields([field.model_dump() for field in parsed.fields])
    validate_fields(fields)
    held = await read_notes(session, parsed.job, parsed.job_id)
    name = (
        await session.execute(
            text(
                "SELECT name FROM campaigns WHERE id = :jid"
                if parsed.job == "campaign"
                else "SELECT name FROM inbound_lines WHERE id = :jid"
            ),
            {"jid": parsed.job_id},
        )
    ).scalar_one()
    noun = "campaign" if parsed.job == "campaign" else "line"
    proposed = ", ".join(field.label for field in fields) or "only the core details"
    return Plan(
        object_id=str(parsed.job_id),
        title=f"Change what this {noun} writes down",
        summary=f"“{name}” will write down: {proposed}. It applies from its next call.",
        current=", ".join(field.label for field in held.fields) or "only the core details",
        proposed=proposed,
        cost=None,
        reversal="Change the list back the same way. Calls already taken keep what they noted.",
        args={
            "job": parsed.job,
            "job_id": str(parsed.job_id),
            "fields": [field.model_dump(mode="json") for field in fields],
            "expected_digest": held.digest,
        },
    )


async def _execute_notes_set(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`campaigns/notes.save_notes`, the What it notes Save's own write, with the digest the
    card showed as its compare-and-set. A campaign holding its engine agent and a live line
    are put live again once this commits, as the Save's route does; any other job reads the
    list at its next Start, test call or Put it live."""
    from apps.api.campaigns.notes import save_notes
    from apps.api.campaigns.notes_live import queue_put_live

    job: Literal["campaign", "line"] = "campaign" if args["job"] == "campaign" else "line"
    job_id = UUID(str(args["job_id"]))
    fields = _extraction_fields(list(args["fields"]))
    changed = await save_notes(
        session, job, job_id, fields, expected_digest=args.get("expected_digest")
    )
    await queue_put_live(session, tenant_id=actor.tenant_id, jobs=[(job, job_id)])
    return Executed(
        applied=changed,
        detail=(
            f"It now writes down {len(fields)} detail(s)."
            if changed
            else "It already wrote down exactly those details."
        ),
        audit_summary={"job": job, "job_id": str(job_id), "fields": len(fields)},
    )


_CAPTURE_FIELDS_PROPERTIES: Final[dict[str, Any]] = {
    "job": {"type": "string", "enum": ["campaign", "line"]},
    "job_id": {
        "type": "string",
        "description": "The campaign's or inbound line's id from `agent_detail`, never invented.",
    },
    "fields": {
        "type": "array",
        "items": {
            "type": "object",
            # Only `label` is needed: the rest may be null and default as the What it notes tab's
            # form does (`_CaptureField`). Marked required-but-nullable because strict
            # schemas cannot say "may be absent" (`actions.action_schema`); a non-null
            # `reason` used to read as "ask the person why", which stalled the change.
            "properties": {
                "key": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "description": "lower_snake_case, e.g. budget; null makes it from the label",
                },
                "label": {"type": "string"},
                # No `enum` here: the area check would refuse "boolean" or "select" before
                # `_TYPE_SPELLINGS` could read them.
                "type": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "description": "text, number, bool, enum or date; null is text",
                },
                "enum_values": {
                    "anyOf": [
                        {"type": "array", "items": {"type": "string"}},
                        {"type": "null"},
                    ]
                },
                "reason": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "description": (
                        "What the agent listens for, written by you from the person's ask and "
                        "the agent's purpose. Never ask the person for it."
                    ),
                },
                "required": {"anyOf": [{"type": "boolean"}, {"type": "null"}]},
            },
            "required": ["key", "label", "type", "enum_values", "reason", "required"],
            "additionalProperties": False,
        },
    },
}

NOTES_SET: Final = ActionTool(
    replans_as_asked=True,
    name="notes_set",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="campaign",
    audit_action="notes.set",
    where="on the campaign's or line's What it notes",
    schema=action_schema(
        "notes_set",
        "Propose setting the WHOLE list of details one campaign's or one inbound line's calls "
        "write down (for example budget, preferred date). Send every field to keep, not only "
        "the new one: `agent_detail` lists each of the agent's campaigns and lines with what "
        "it writes down now." + PROPOSES_ONLY,
        _CAPTURE_FIELDS_PROPERTIES,
    ),
    plan=_plan_notes_set,
    execute=_execute_notes_set,
)


class _AgentIdArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID


async def _plan_agent_changes_apply(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    del actor
    parsed = parse_args(_AgentIdArgs, args)
    name, status = await _agent_name_status(session, parsed.agent_id)
    row = (
        await session.execute(
            text(
                "SELECT d.version, l.version FROM agents a "
                "LEFT JOIN prompt_versions d ON d.id = a.system_prompt_id "
                "LEFT JOIN prompt_versions l ON l.id = a.live_prompt_id WHERE a.id = :aid"
            ),
            {"aid": parsed.agent_id},
        )
    ).first()
    # Any status: `apply_to_live` moves the pointer for a paused or draft agent too (and
    # republishes a ready one without taking calls), and `agent_detail` sends the model
    # here whenever a change waits, whatever the status.
    if row is None or row[0] is None or row[0] == row[1]:
        raise WriteRefusedError(
            "that agent has no saved script change waiting to go live, so there is nothing "
            "to apply; tell the person",
            plain="That agent has no saved change waiting.",
        )
    now_hearing = (
        f"callers hear version {row[1]} now"
        if status == "live"
        else "no caller hears it until the agent is published"
    )
    return Plan(
        object_id=str(parsed.agent_id),
        title="Put the saved script live",
        summary=(
            f"“{name}” starts using script version {row[0]} ({now_hearing}). "
            "The platform is checked to hold the new script before anything changes."
        ),
        current="no version yet" if row[1] is None else f"version {row[1]}",
        proposed=f"version {row[0]}",
        cost=None,
        reversal=(
            "Calls taken on the new script cannot be undone; save and apply another "
            "version to change it."
        ),
        args={"agent_id": str(parsed.agent_id), "expected_version": int(row[0])},
    )


class _AgentApplySigned(_AgentIdArgs):
    expected_version: int


async def _execute_agent_changes_apply(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`publishing.apply_to_live` — `POST /v1/agents/{id}/script/apply`'s call, with the
    version the card showed as its CAS."""
    from apps.api.agents.publishing import apply_to_live

    del session
    parsed = parse_args(_AgentApplySigned, args)
    result = await apply_to_live(
        tenant_id=actor.tenant_id,
        agent_id=parsed.agent_id,
        expected_version=parsed.expected_version,
    )
    return Executed(
        applied=result.applied,
        detail=(
            f"Script version {result.live_version} is live."
            if result.applied
            else "Nothing was waiting to go live."
        ),
        audit_summary={"live_version": result.live_version, "engine_synced": result.engine_synced},
    )


AGENT_CHANGES_APPLY: Final = ActionTool(
    replans_as_asked=True,
    name="agent_changes_apply",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="agent",
    audit_action="agent.changes_applied",
    where="on the agent's page",
    schema=action_schema(
        "agent_changes_apply",
        "Propose putting an agent's saved-but-not-live change in front of callers. "
        "`agent_detail` says whether one is waiting." + PROPOSES_ONLY,
        {"agent_id": {"type": "string", "description": "The agent's id, never invented."}},
    ),
    plan=_plan_agent_changes_apply,
    execute=_execute_agent_changes_apply,
)


async def _plan_agent_deactivate(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    del actor
    parsed = parse_args(_AgentIdArgs, args)
    name, status = await _agent_name_status(session, parsed.agent_id)
    if status != "live":
        raise WriteRefusedError(
            f"“{name}” is {status}, not live, so it is already off the phone",
            plain="That agent is already off the phone.",
        )
    return Plan(
        object_id=str(parsed.agent_id),
        title="Take this agent off the phone",
        summary=(
            f"Pause “{name}”: it stops answering its numbers and stops placing calls. Callers "
            "to its numbers will not reach it until it is published again."
        ),
        current="live",
        proposed="paused",
        cost=None,
        reversal="You can publish it again from the Agents screen.",
        args={"agent_id": str(parsed.agent_id)},
    )


async def _execute_agent_deactivate(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`lifecycle.deactivate_agent` — `POST /v1/agents/{id}/deactivate`'s call."""
    parsed = parse_args(_AgentIdArgs, args)
    result = await lifecycle.deactivate_agent(
        session, tenant_id=actor.tenant_id, agent_id=parsed.agent_id
    )
    return Executed(
        applied=result.changed,
        detail="The agent is paused." if result.changed else "It was already paused.",
        audit_summary={"agent_id": str(parsed.agent_id), "status": result.status},
    )


AGENT_DEACTIVATE: Final = ActionTool(
    name="agent_deactivate",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="agent",
    audit_action="agent.deactivated",
    where="under Agents in your dashboard",
    schema=action_schema(
        "agent_deactivate",
        "Propose pausing a live agent so it stops answering and placing calls." + PROPOSES_ONLY,
        {"agent_id": {"type": "string", "description": "The agent's id, never invented."}},
    ),
    plan=_plan_agent_deactivate,
    execute=_execute_agent_deactivate,
)


async def _plan_agent_delete(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    del actor
    parsed = parse_args(_AgentIdArgs, args)
    name, status = await _agent_name_status(session, parsed.agent_id)
    if status == "live":
        raise WriteRefusedError(
            f"“{name}” is live; pause it first (`agent_deactivate`)",
            plain="That agent is live. Pause it before deleting it.",
        )
    # `archive_agent`'s two refusals, read-only, asked before the card rather than after
    # the click; their `ProblemError`s reach the model with the platform's own remedy.
    await lifecycle.assert_agent_retirable(session, agent_id=parsed.agent_id)
    return Plan(
        object_id=str(parsed.agent_id),
        title="Delete this agent",
        summary=(
            f"Delete “{name}”. Its numbers are released from it and it no longer uses your "
            "knowledge. Its calls and leads stay."
        ),
        current=status,
        proposed="deleted",
        cost=None,
        reversal=(
            "A deleted agent can be restored from the Agents screen; its numbers are not "
            "given back."
        ),
        args={"agent_id": str(parsed.agent_id)},
    )


async def _execute_agent_delete(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`lifecycle.archive_agent` — the console's Delete (`POST /v1/agents/{id}/archive`)."""
    parsed = parse_args(_AgentIdArgs, args)
    result = await lifecycle.archive_agent(
        session, tenant_id=actor.tenant_id, agent_id=parsed.agent_id
    )
    return Executed(
        applied=result.changed,
        detail="The agent is deleted." if result.changed else "It was already deleted.",
        audit_summary={"agent_id": str(parsed.agent_id), "status": result.status},
    )


AGENT_DELETE: Final = ActionTool(
    name="agent_delete",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="agent",
    audit_action="agent.archived",
    where="under Agents in your dashboard",
    schema=action_schema(
        "agent_delete",
        "Propose deleting an agent that is not live." + PROPOSES_ONLY,
        {"agent_id": {"type": "string", "description": "The agent's id, never invented."}},
    ),
    plan=_plan_agent_delete,
    execute=_execute_agent_delete,
)


class _HoursDay(BaseModel):
    model_config = ConfigDict(extra="forbid")

    day: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    opens: str | None
    closes: str | None
    closed: bool


class _HoursArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hours: Annotated[list[_HoursDay], Field(min_length=7, max_length=7)]


async def _plan_business_hours(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    from pydantic import ValidationError

    from apps.api.tenancy.business_profile import hours_line, load_profile
    from apps.api.tenancy.profile_service import ProfilePatch

    parsed = parse_args(_HoursArgs, args)
    try:
        patch = ProfilePatch.model_validate({"hours": [day.model_dump() for day in parsed.hours]})
    except ValidationError as exc:
        raise WriteRefusedError(
            "the hours must name all seven days once, each either closed or with opening and "
            "closing times like 09:30"
        ) from exc
    assert patch.hours is not None
    profile = await load_profile(session, tenant_id=actor.tenant_id)
    proposed: dict[str, dict[str, str] | None] = {
        day.day: None if day.closed else {"opens": str(day.opens), "closes": str(day.closes)}
        for day in patch.hours
    }
    return Plan(
        object_id=str(actor.tenant_id),
        title="Change your business hours",
        summary=(
            "Your agents will tell callers these hours and use them to decide when you are "
            f"open: {hours_line(proposed)}. Live agents are updated straight away."
        ),
        current=hours_line(profile.hours) or "not set",
        proposed=hours_line(proposed) or "",
        cost=None,
        reversal="Change them again on the Business profile screen.",
        args={"hours": [day.model_dump() for day in patch.hours]},
    )


async def _execute_business_hours(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`profile_service.save_profile` — `PATCH /v1/business-profile`'s call (D-695), which
    brings every agent up to date in the same transaction."""
    from apps.api.tenancy.profile_service import ProfilePatch, save_profile

    patch = ProfilePatch.model_validate({"hours": list(args["hours"])})
    steps, updated = await save_profile(
        session, tenant_id=actor.tenant_id, patch=patch, user_id=actor.user_id
    )
    return Executed(
        applied=True,
        detail=f"Your business hours are saved; {updated} agent(s) were updated.",
        audit_summary={"sections": sorted(steps), "agents_updated": updated},
    )


_WEEK: Final = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


async def _capture_hours(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> dict[str, Any]:
    """The business's hours as stored — opening times, never anybody's data."""
    from apps.api.tenancy.business_profile import load_profile

    del args
    profile = await load_profile(session, tenant_id=actor.tenant_id)
    return {"hours": dict(profile.hours)}


async def _invert_hours(session: AsyncSession, actor: ToolActor, record: UndoRecord) -> str:
    """The earlier hours, through `save_profile` again, while the hours are still the ones
    this change set (the profile row is locked first)."""
    from apps.api.tenancy.business_profile import hours_line, load_profile
    from apps.api.tenancy.profile_service import ProfilePatch, save_profile

    await session.execute(
        text("SELECT 1 FROM business_profiles WHERE tenant_id = :t FOR UPDATE"),
        {"t": actor.tenant_id},
    )
    profile = await load_profile(session, tenant_id=actor.tenant_id)
    if dict(profile.hours) != record.result_state.get("hours"):
        raise UndoRefusedError("the hours have been changed since, so they were left as they are")
    prior: dict[str, Any] = dict(record.prior_state.get("hours") or {})
    if set(prior) != set(_WEEK):
        raise UndoRefusedError(
            "the hours were not set for every day before, so there is nothing exact to put "
            "back; change them on the Business profile screen"
        )
    patch = ProfilePatch.model_validate(
        {
            "hours": [
                {
                    "day": day,
                    "opens": None if prior[day] is None else prior[day]["opens"],
                    "closes": None if prior[day] is None else prior[day]["closes"],
                    "closed": prior[day] is None,
                }
                for day in _WEEK
            ]
        }
    )
    await save_profile(session, tenant_id=actor.tenant_id, patch=patch, user_id=actor.user_id)
    return f"Your hours are back to {hours_line(prior)}."


BUSINESS_HOURS_SET: Final = ActionTool(
    name="business_hours_set",
    tier="confirm",
    undo=Undo(capture=_capture_hours, invert=_invert_hours),
    permission="org:manage",
    object_type="organization",
    audit_action="business_profile.updated",
    where="on the Business profile screen",
    schema=action_schema(
        "business_hours_set",
        "Propose new opening hours for the business, all seven days. Every agent uses them, "
        "and live agents are updated at once." + PROPOSES_ONLY,
        {
            "hours": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "day": {
                            "type": "string",
                            "enum": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
                        },
                        "opens": {
                            "anyOf": [{"type": "string"}, {"type": "null"}],
                            "description": "HH:MM",
                        },
                        "closes": {
                            "anyOf": [{"type": "string"}, {"type": "null"}],
                            "description": "HH:MM",
                        },
                        "closed": {"type": "boolean"},
                    },
                    "required": ["day", "opens", "closes", "closed"],
                    "additionalProperties": False,
                },
                "description": "Exactly seven entries, one per day.",
            }
        },
    ),
    plan=_plan_business_hours,
    execute=_execute_business_hours,
)


#: The profile sections `business_profile_set` may replace. Contacts are NOT among them:
#: each carries a phone number, and the model is never told one — they are edited on the
#: Business profile screen.
_PROFILE_SECTIONS: Final = (
    "branches",
    "services",
    "faqs",
    "staff",
    "booking_rules",
    "facts",
    "languages",
)


#: The word each entry of a replaced section is known by on its card.
_ENTRY_NAME: Final[dict[str, str]] = {
    "branches": "label",
    "services": "name",
    "faqs": "question",
    "staff": "name",
    "facts": "label",
}


def _profile_digest(profile: Any, sections: Iterable[str]) -> str:
    """What the named sections held, so a replacement never lands on a list that has moved."""
    held = {
        name: [entry.model_dump(mode="json") for entry in getattr(profile, name)]
        if name in _ENTRY_NAME
        else getattr(profile, name)
        for name in sorted(sections)
    }
    return hashlib.sha256(json.dumps(held, sort_keys=True, default=str).encode()).hexdigest()


def _taken_out(profile: Any, patch: Any, sections: Iterable[str]) -> list[str]:
    """The entries a replacement drops, by name: "5 items" beside "4 items" hides which."""
    gone: list[str] = []
    for section in sections:
        key = _ENTRY_NAME.get(section)
        if key is None:
            continue
        kept = {str(getattr(e, key)).strip().casefold() for e in getattr(patch, section) or ()}
        gone += [
            strip_invisible(str(getattr(e, key)))
            for e in getattr(profile, section)
            if str(getattr(e, key)).strip().casefold() not in kept
        ]
    return gone


async def _plan_business_profile(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    """READ ONLY. The sections are validated through `ProfilePatch` itself — the PATCH
    route's own model — so a price, a list length or a language the form refuses is refused
    here too, before a card is drawn."""
    from pydantic import ValidationError

    from apps.api.tenancy.business_profile import load_profile
    from apps.api.tenancy.profile_service import ProfilePatch

    # An approval's own arguments come back with what the sections held when it was staged.
    args = {key: value for key, value in args.items() if key != "was"}
    unknown = set(args) - set(_PROFILE_SECTIONS)
    if unknown:
        raise WriteRefusedError(
            "only branches, services, faqs, staff, booking_rules, facts and languages can be "
            "set here; contacts are edited on the Business profile screen"
        )
    sent = {key: value for key, value in args.items() if value is not None}
    if not sent:
        raise WriteRefusedError("name at least one section of the business profile to replace")
    try:
        patch = ProfilePatch.model_validate(sent)
    except ValidationError as exc:
        refusal = language_refusal_in(exc)
        if refusal is not None:
            raise WriteRefusedError(refusal) from exc
        fields = sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]})
        raise WriteRefusedError(
            "these sections are not valid as given: "
            + ", ".join(fields)
            + " (prices are digits only, like 1500 or 1500.50)"
        ) from exc
    profile = await load_profile(session, tenant_id=actor.tenant_id)

    def _size(section: str, value: Any) -> str:
        if section == "booking_rules":
            return "set" if value else "empty"
        return f"{len(value or [])} item(s)"

    names = sorted(sent)
    current = "; ".join(f"{name} {_size(name, getattr(profile, name))}" for name in names)
    proposed = "; ".join(f"{name} {_size(name, getattr(patch, name))}" for name in names)
    gone = _taken_out(profile, patch, names)
    dropped = ""
    if gone:
        more = f" and {len(gone) - 5} more" if len(gone) > 5 else ""
        dropped = f" This takes out: {', '.join(gone[:5])}{more}."
    return Plan(
        object_id=str(actor.tenant_id),
        title="Change your business profile",
        summary=(
            "Replace " + ", ".join(names) + " in your business profile. Every agent answers "
            "from it, and live agents are updated straight away." + dropped
        ),
        current=current,
        proposed=proposed,
        cost=None,
        reversal="Change them again on the Business profile screen; the old entries are not kept.",
        args={
            **patch.model_dump(mode="json", exclude_unset=True),
            "was": _profile_digest(profile, names),
        },
    )


async def _execute_business_profile(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`profile_service.save_profile` — `PATCH /v1/business-profile`'s call (D-695). It
    takes the knowledge lock and brings every agent's facts up to date itself; nothing here
    writes an agent's facts directly."""
    from apps.api.tenancy.business_profile import load_profile
    from apps.api.tenancy.profile_service import ProfilePatch, save_profile

    sections = {key: value for key, value in args.items() if key != "was"}
    now = await load_profile(session, tenant_id=actor.tenant_id)
    if args.get("was") != _profile_digest(now, sections):
        raise WriteRefusedError(
            "that part of the business profile changed since this was proposed",
            plain="Your business profile was changed since this was shown.",
        )
    patch = ProfilePatch.model_validate(sections)
    steps, updated = await save_profile(
        session, tenant_id=actor.tenant_id, patch=patch, user_id=actor.user_id
    )
    return Executed(
        applied=True,
        detail=f"Your business profile is saved; {updated} agent(s) were updated.",
        audit_summary={"sections": sorted(steps), "agents_updated": updated},
    )


def _nullable_list(item: dict[str, Any], description: str) -> dict[str, Any]:
    return {
        "anyOf": [{"type": "array", "items": item}, {"type": "null"}],
        "description": description + " Null leaves it as it is; a list REPLACES it whole.",
    }


def _strict_object(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_NULLABLE_TEXT: Final = {"anyOf": [{"type": "string"}, {"type": "null"}]}

BUSINESS_PROFILE_SET: Final = ActionTool(
    name="business_profile_set",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="organization",
    audit_action="business_profile.updated",
    where="on the Business profile screen",
    schema=action_schema(
        "business_profile_set",
        "Propose replacing sections of the business profile every agent answers from. Send "
        "the WHOLE section, including what should stay; read it from the Business profile "
        "screen state first. Hours have their own tool; contacts are edited on the screen."
        + PROPOSES_ONLY,
        {
            "branches": _nullable_list(
                _strict_object({"label": {"type": "string"}, "address": {"type": "string"}}),
                "Every branch with its address.",
            ),
            "services": _nullable_list(
                _strict_object(
                    {
                        "name": {"type": "string"},
                        "price_inr": {**_NULLABLE_TEXT, "description": "Digits, e.g. 1500"},
                        "notes": _NULLABLE_TEXT,
                    }
                ),
                "Everything the business offers, with a price in rupees only where it has one; "
                "never invent a price.",
            ),
            "faqs": _nullable_list(
                _strict_object({"question": {"type": "string"}, "answer": {"type": "string"}}),
                "Every frequently asked question with the answer to give.",
            ),
            "staff": _nullable_list(
                _strict_object(
                    {
                        "name": {"type": "string"},
                        "pronunciation": _NULLABLE_TEXT,
                        "role": _NULLABLE_TEXT,
                    }
                ),
                "Every staff member callers may ask for.",
            ),
            "booking_rules": {
                **_NULLABLE_TEXT,
                "description": "How callers go ahead, in the owner's words, or null.",
            },
            "facts": _nullable_list(
                _strict_object(
                    {
                        "slot": _NULLABLE_TEXT,
                        "label": {"type": "string"},
                        "value": {"type": "string"},
                    }
                ),
                "Other facts, e.g. delivery areas or an app link; slot is the form's key.",
            ),
            "languages": {
                "anyOf": [
                    {
                        "type": "array",
                        "items": {"type": "string", "enum": list(BUILT_LANGUAGES)},
                    },
                    {"type": "null"},
                ],
                "description": "The languages agents created from now on start replying "
                "in; existing agents keep their own. Or null. " + LANGUAGE_CHOICE_NOTE,
            },
        },
    ),
    plan=_plan_business_profile,
    execute=_execute_business_profile,
)


# =========================================================================================
# KNOWLEDGE
# =========================================================================================


class _KnowledgeLinkArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(max_length=200)] | None
    url: Annotated[str, Field(max_length=2048)]


async def _plan_knowledge_link(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    del session
    from urllib.parse import urlsplit

    from apps.api.copilot.actions import actor_realm
    from apps.api.kb.curation import goes_live_without_review

    parsed = parse_args(_KnowledgeLinkArgs, args)
    url = strip_invisible(parsed.url.strip())
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise WriteRefusedError("`url` must be a web address starting with https://")
    live = goes_live_without_review(realm=actor_realm(actor), impersonating=actor.impersonating)
    name = None if parsed.name is None else (strip_invisible(parsed.name.strip()) or None)
    return Plan(
        object_id="",
        title="Add a web page to your knowledge",
        summary=(
            f"Read the page at {parts.hostname} and add it to the knowledge every agent "
            "answers from. "
            + ("It goes to your agents without review" if live else "It goes to review first")
            + ", and the page is re-read when it changes."
        ),
        current=None,
        proposed=name or parts.hostname,
        cost=None,
        reversal="You can remove it from the What your agents know screen.",
        args={"name": name, "url": url},
    )


async def _execute_knowledge_link(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`kb.uploads.create_link` — `POST /v1/kb/links`'s call, with its SSRF gate."""
    from apps.api.copilot.actions import actor_realm
    from apps.api.kb.curation import goes_live_without_review
    from apps.api.kb.uploads import create_link

    parsed = parse_args(_KnowledgeLinkArgs, args)
    created = await create_link(
        session,
        tenant_id=actor.tenant_id,
        name=parsed.name,
        url=parsed.url,
        submitted_by=actor.user_id,
        auto_approve=goes_live_without_review(
            realm=actor_realm(actor), impersonating=actor.impersonating
        ),
    )
    return Executed(
        applied=True,
        detail=(
            "The link is saved and appears on the What your agents know screen. We read "
            "the page so you and Pip can open and search it."
        ),
        audit_summary={"upload_id": str(created["id"]), "source_id": str(created["source_id"])},
        object_id=str(created["source_id"]),
    )


KNOWLEDGE_LINK_ADD: Final = ActionTool(
    name="knowledge_link_add",
    tier="confirm",
    undo=None,
    # `requires_kb_curation()`'s permission, which `may_act` answers with the owner's switch.
    permission="kb:write",
    object_type="kb_source",
    audit_action="kb.link_added",
    where="on the What your agents know screen",
    schema=action_schema(
        "knowledge_link_add",
        "Add a web page the person gave you, never one you chose, to what the agents know."
        + PROPOSES_ONLY,
        {
            "name": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "A short title, or null for the page's own.",
            },
            "url": {"type": "string"},
        },
    ),
    plan=_plan_knowledge_link,
    execute=_execute_knowledge_link,
)


# =========================================================================================
# PHONE NUMBERS
# =========================================================================================


class _NumberBuyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    city: Annotated[str, Field(min_length=1, max_length=60)]
    agent_id: UUID | None
    direction: Literal["inbound", "outbound", "both"]


async def _plan_number_buy(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    """READ ONLY: the purchase gates (`purchase_readiness`) and the first number available in
    the city. The number is signed into the proposal and shown masked — the model never
    holds a full number."""
    from apps.api.campaigns import engine_numbers
    from apps.api.campaigns.engine_number_purchase import purchase_readiness
    from apps.api.tenancy.engine_workspace import engine_has_workspaces
    from apps.workers.redaction import redact

    parsed = parse_args(_NumberBuyArgs, args)
    if not engine_has_workspaces():
        raise WriteRefusedError("numbers are not bought in the app on this account's phone system")
    readiness = await purchase_readiness(session, tenant_id=actor.tenant_id)
    if readiness.step != "ready":
        raise WriteRefusedError(
            f"a number cannot be bought yet ({readiness.blocker or readiness.step}); the Your "
            "phone number screen says what is missing"
        )
    if parsed.agent_id is not None:
        await _agent_name_status(session, parsed.agent_id)
    city = strip_invisible(parsed.city.strip())
    page = await engine_numbers.search_available(
        session, actor.tenant_id, city=city, pattern=None, cursor=None
    )
    if not page.numbers:
        raise WriteRefusedError(f"no number is available in {city} right now")
    number = page.numbers[0].number
    price = readiness.client_inr_per_month
    masked = redact(number).text
    return Plan(
        object_id="",
        title="Buy a phone number",
        summary=(
            f"Rent the number {masked} in {city} in your business's name"
            + (" for the chosen agent" if parsed.agent_id else "")
            + ". The first month is charged now."
        ),
        current=None,
        proposed=masked,
        cost=(
            f"{display_inr(price)} a month, the first month charged from your credit now."
            if price is not None
            else "A monthly rental, charged from your credit."
        ),
        reversal="You can release it later; the month already paid is not refunded.",
        args={
            "city": city,
            "agent_id": None if parsed.agent_id is None else str(parsed.agent_id),
            "direction": parsed.direction,
            "number": number,
            "attempt": str(uuid4()),
            # Signed with the card, so the confirm buys at the price the card showed or is
            # refused (`number_price_changed`), as the screen's purchase is.
            "inr_per_month": None if price is None else str(price),
        },
    )


class _NumberBuySigned(_NumberBuyArgs):
    number: str
    attempt: UUID
    inr_per_month: Decimal | None = None


async def _execute_number_buy(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`purchase_engine_number` — `POST /v1/numbers/own/purchase`'s call (D-693), which runs
    every gate again, checks the wallet and charges the first month."""
    from apps.api.campaigns.engine_number_purchase import purchase_engine_number

    del session
    parsed = parse_args(_NumberBuySigned, args)
    bought = await purchase_engine_number(
        tenant_id=actor.tenant_id,
        number=parsed.number,
        agent_id=parsed.agent_id,
        direction=parsed.direction,
        idempotency_key=f"copilot:{parsed.attempt}",
        requested_by="client",
        quoted_inr_per_month=parsed.inr_per_month,
    )
    if parsed.direction != "outbound":
        from apps.api.inbound.publish import onto_first_line

        # As the Buy button does: only a line answers a number (D-997, D-1019).
        await onto_first_line(tenant_id=actor.tenant_id, number_id=bought.number_id)
    return Executed(
        applied=not bought.replayed,
        detail="The number is yours and appears on the Phone numbers screen.",
        audit_summary={
            "inr_per_month": None
            if bought.client_inr_per_month is None
            else str(bought.client_inr_per_month),
            "attachment": bought.attachment,
        },
        object_id=str(bought.number_id),
    )


NUMBER_BUY: Final = ActionTool(
    replans_as_asked=True,
    name="number_buy",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="phone_number",
    audit_action="number.bought",
    # Spends credit on a vendor (D-893 F4): the same emailed code an export or a stored key
    # asks for, so a sentence typed into Pip cannot buy a number on its own.
    action_code=account_code("buy_number"),
    where="on the Phone numbers screen",
    schema=action_schema(
        "number_buy",
        "Propose renting a new phone number in a city (see `numbers_available`). It spends "
        "credit: the first month is charged on confirm." + PROPOSES_ONLY,
        {
            "city": {"type": "string", "description": "A city from `numbers_available`."},
            "agent_id": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "The agent that should answer or call from it, or null.",
            },
            "direction": {"type": "string", "enum": ["inbound", "outbound", "both"]},
        },
    ),
    plan=_plan_number_buy,
    execute=_execute_number_buy,
)


class _NumberReleaseArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number_id: UUID


async def _plan_number_release(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    from calevate_shared.carrier import engine_holding

    from apps.api.campaigns.engine_numbers import releasable_by
    from apps.api.campaigns.last_number import refuse_last_number
    from apps.api.tenancy.engine_workspace import WORKSPACE_ENGINES, read_workspace_state
    from apps.workers.redaction import redact

    parsed = parse_args(_NumberReleaseArgs, args)

    row = (
        await session.execute(
            text(
                "SELECT e164, released_at IS NOT NULL, engine_number_ref, provider "
                "FROM phone_numbers WHERE id = :nid"
            ),
            {"nid": parsed.number_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Phone number")
    if row[1]:
        raise WriteRefusedError(
            "that number is already released; tell the person, and do not propose it again",
            plain="That number is already released.",
        )
    # `release_engine_number`'s own test, asked before the card: a number it cannot release
    # from this account answered "not found" after the person had confirmed.
    own = (await read_workspace_state(session, actor.tenant_id)).workspace_id
    if (
        not row[2]
        or engine_holding(row[3]) not in WORKSPACE_ENGINES
        or not releasable_by(str(row[2]), own_workspace=own, by_admin=False)
    ):
        raise WriteRefusedError(
            "this number is held for the account by the platform and only support can "
            "release it; tell the person to contact support, and do not propose it again",
            plain="This number is managed for you. Contact support to release it.",
        )
    await refuse_last_number(
        session, tenant_id=actor.tenant_id, number_id=parsed.number_id, knowingly=False
    )
    masked = redact(str(row[0])).text
    return Plan(
        object_id=str(parsed.number_id),
        title="Release this phone number",
        summary=(
            f"Give up {masked}. Calls to it stop reaching your agents, and it cannot be got back."
        ),
        current=masked,
        proposed="Released",
        cost="The month already paid is not refunded.",
        reversal="A released number cannot be recovered.",
        args={"number_id": str(parsed.number_id)},
    )


async def _execute_number_release(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`release_engine_number(by_admin=False)` — `POST /v1/numbers/own/{id}/release`'s call."""
    from apps.api.campaigns.engine_number_purchase import release_engine_number

    parsed = parse_args(_NumberReleaseArgs, args)
    released = await release_engine_number(
        session, tenant_id=actor.tenant_id, number_id=parsed.number_id, by_admin=False
    )
    return Executed(
        applied=released,
        detail="The number is released." if released else "It was already released.",
        audit_summary={"refunded": False},
    )


NUMBER_RELEASE: Final = ActionTool(
    name="number_release",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="phone_number",
    audit_action="number.released",
    where="on the Phone numbers screen",
    schema=action_schema(
        "number_release",
        "Propose giving up one of the account's phone numbers for good." + PROPOSES_ONLY,
        {"number_id": {"type": "string", "description": "From `numbers_list`."}},
    ),
    plan=_plan_number_release,
    execute=_execute_number_release,
)


# =========================================================================================
# TEST CALL (the free trial's, D-697)
# =========================================================================================


class _TestCallArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID
    lead_id: UUID


async def _plan_test_call(session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]) -> Plan:
    """READ ONLY. The person is named by a LEAD (the model never holds a number), and the
    trial's own gate — `check_dispatch(trial_call=True)`: the trial's minutes and daily cap,
    the pledge, calling hours, do-not-call — is asked so a refusal comes back before a card."""
    from apps.api.agents.trial_calls import NOT_READY_REASON, trial_calling_ready
    from apps.api.compliance.service import check_dispatch

    parsed = parse_args(_TestCallArgs, args)
    agent_name, _status = await _agent_name_status(session, parsed.agent_id)
    phone, _name = await crm_service.lead_phone(session, parsed.lead_id)
    if not trial_calling_ready():
        raise WriteRefusedError(f"no test call was proposed — {NOT_READY_REASON}")
    decision = await check_dispatch(
        session,
        tenant_id=actor.tenant_id,
        agent_id=parsed.agent_id,
        phone_e164=phone,
        trial_call=True,
    )
    if not decision.allowed:
        raise WriteRefusedError(
            "this test call cannot be placed and nothing was proposed — "
            f"{decision.rule}: {decision.reason}. Tell the person exactly this",
            plain=decision.reason,
        )
    return Plan(
        object_id=str(parsed.agent_id),
        title="Place a test call",
        summary=f"“{agent_name}” calls this lead now as a test call from Calevate's trial number.",
        current=None,
        proposed="A test call now",
        cost="It uses your trial's free minutes.",
        reversal="A call cannot be taken back once it has started ringing.",
        args={
            "agent_id": str(parsed.agent_id),
            "lead_id": str(parsed.lead_id),
            "attempt": str(uuid4()),
        },
    )


class _TestCallSigned(_TestCallArgs):
    attempt: UUID


async def _execute_test_call(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`agents.trial_calls.place_trial_call` — `POST /v1/trial/calls`'s function, which runs
    the gate again, holds the one trial line and writes `trial.test_call_placed`."""
    from apps.api.agents.trial_calls import place_trial_call

    parsed = parse_args(_TestCallSigned, args)
    phone, _name = await crm_service.lead_phone(session, parsed.lead_id)
    result = await place_trial_call(
        session,
        principal=_principal_of(actor),
        agent_id=parsed.agent_id,
        number=phone,
        idempotency_key=f"copilot:{parsed.attempt}",
    )
    if result.status == "blocked":
        return Executed(
            applied=False,
            detail=f"The test call was not placed: {result.blocked_reason}",
            audit_summary={"status": "blocked", "rule": result.blocked_rule},
        )
    return Executed(
        applied=True,
        detail="The test call is being placed. It appears in Call logs as it happens.",
        audit_summary={"status": "queued"},
    )


AGENT_TEST_CALL: Final = ActionTool(
    replans_as_asked=True,
    name="agent_test_call",
    tier="confirm",
    undo=None,
    # `POST /v1/trial/calls`'s permission.
    permission="leads:dispatch",
    object_type="agent",
    audit_action="trial.test_call_requested",
    where="in Call logs",
    schema=action_schema(
        "agent_test_call",
        "Propose a free-trial TEST CALL: one agent calls one lead (for example the owner "
        "saved as a lead) from Calevate's trial number. For a paying account use "
        "`call_place`." + PROPOSES_ONLY,
        {
            "agent_id": {"type": "string", "description": "The agent to test, never invented."},
            "lead_id": {"type": "string", "description": "Who it calls, by lead id."},
        },
    ),
    plan=_plan_test_call,
    execute=_execute_test_call,
)


#: Registration order is wire order (the cacheable prompt prefix). New actions APPEND.
CONSOLE_ACTIONS: Final[tuple[ActionTool, ...]] = (
    LEAD_ASSIGN,
    LEAD_RENAME,
    LEADS_BULK_UPDATE,
    DNC_REMOVE,
    CALL_PLACE,
    CALLBACK_BOOK,
    CALLBACK_RESCHEDULE,
    CALLBACK_CANCEL,
    CAMPAIGN_CREATE,
    CAMPAIGN_CLONE,
    CAMPAIGN_ADD_LEADS,
    CAMPAIGN_SCHEDULE,
    CAMPAIGN_UNSCHEDULE,
    CAMPAIGN_RESUME,
    AGENT_EDIT,
    AGENT_EDIT_LIVE,
    NOTES_SET,
    AGENT_CHANGES_APPLY,
    AGENT_DEACTIVATE,
    AGENT_DELETE,
    BUSINESS_HOURS_SET,
    KNOWLEDGE_LINK_ADD,
    KNOWLEDGE_REMOVE,
    NUMBER_BUY,
    NUMBER_RELEASE,
    AGENT_TEST_CALL,
    BUSINESS_PROFILE_SET,
)

__all__ = ["CONSOLE_ACTIONS"]
