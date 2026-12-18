"""Pip's D-938 coverage actions: the screen buttons that had no Pip action yet.

Each calls the service function its own button's route calls, under the same permission:

* `account_model_tier_set` — AI model screen, `PUT /v1/organization/llm-defaults`.
* `agent_team_alert_set` — whether an agent may message the team during a call,
  `PUT /v1/agents/{id}/team-alert`; `job_team_alert_set` — which calls of a campaign or line
  tell the owner and the team after they end, `PUT /v1/campaigns/{id}/team-alert` and
  `PUT /v1/inbound-lines/{id}/team-alert` (D-1040).
* `team_alert_contact` — the team addresses, `/v1/team-alerts/contacts/**` (email only: a
  WhatsApp address needs the account's own template set up on the screen).
* `knowledge_refresh` — approve a waiting upload, or read a PDF or page again,
  `POST /v1/kb/uploads/{id}/confirm` and `/read`.
* `connection_disconnect` — `DELETE /v1/integrations/credentials/{id}`.
* `account_switch_set` — six owner switches: staff may curate knowledge
  (`PUT /v1/kb/staff-curation`), opt-in required before dialling
  (`PUT /v1/compliance/call-consent/policy`), the save-our-number WhatsApp
  (`PUT /v1/forwarding/save-number`, which demands its emailed code here as on the screen),
  the owner's daily summary (`PUT /v1/notifications/daily-summary`, D-944), and the AI
  and recording notices every call opens with (`PATCH /v1/organization/call-notices`,
  D-1021).

Every one is `confirm`: a model tier changes what each minute costs; a team alert sends a
caller's details outside the dashboard; a team address and a disconnect change who receives
what; an approval or a re-read changes what live agents say; and each switch moves who may
write knowledge, who may be called, or whether callers are messaged.

NEVER HERE: entering an emailed verification code for a team address (the person types it on
the Alerts screen), connecting an account (their own sign-in), and the person's own consent
records.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, TypeAdapter, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.copilot.actions import (
    PROPOSES_ONLY,
    ActionTool,
    Executed,
    Plan,
    ToolActor,
    WriteRefusedError,
    action_schema,
    agent_name,
    parse_args,
)
from apps.api.copilot.actions import principal_of as _principal_of
from apps.api.copilot.help import HELP_LOOKUP
from apps.api.copilot.sanitize import strip_invisible
from apps.api.copilot.tools import ReadTool, ToolContext
from apps.api.core.errors import ProblemError
from apps.api.kb.proposals import CURATE_PERMISSION
from apps.workers.redaction import redact


def _masked(value: str) -> str:
    return redact(value).text


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


# =========================================================================================
# THE ACCOUNT'S AI MODEL TIER
# =========================================================================================

Tier = Literal["standard", "plus", "pro", "default"]


class _TierArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tier: Tier


def _tier_words(model: str | None) -> str:
    from apps.api.agents.llm_tiers import LLM_TIER_LABELS, tier_of_model

    if model is None:
        return "WHYB Voice's default"
    tier = tier_of_model(model)
    return LLM_TIER_LABELS[tier] if tier else "a model chosen for you"


async def _org_model(session: AsyncSession) -> str | None:
    row = (
        await session.execute(
            text("SELECT default_llm_model FROM organizations WHERE deleted_at IS NULL")
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Business")
    return None if row[0] is None else str(row[0])


async def _plan_tier(session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]) -> Plan:
    from apps.api.agents.llm_tiers import LLM_TIER_LABELS, resolve_tier_choice

    del actor
    parsed = parse_args(_TierArgs, args)
    current = await _org_model(session)
    chosen = None if parsed.tier == "default" else parsed.tier
    # The route's own refusal (a tier not switched on, or tiers not chosen here), at plan time.
    resolve_tier_choice(chosen, current_model=current, field="tier")
    proposed = "WHYB Voice's default" if chosen is None else LLM_TIER_LABELS[chosen]
    return Plan(
        object_id="",
        title="Change the AI model your agents use",
        summary=(
            f"Agents that do not name their own model will use {proposed}. Live agents "
            "move to it after any call in progress."
        ),
        current=_tier_words(current),
        proposed=proposed,
        cost="The per-minute price follows the tier; the AI model screen shows each one.",
        reversal="Choose another tier at any time on the AI model screen.",
        args={"tier": parsed.tier},
    )


async def _execute_tier(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    from apps.api.agents.llm_routes import _locked_org_default, _write_default
    from apps.api.agents.llm_tiers import resolve_tier_choice

    parsed = parse_args(_TierArgs, args)
    current = await _locked_org_default(session)
    chosen = None if parsed.tier == "default" else parsed.tier
    model = resolve_tier_choice(chosen, current_model=current, field="tier")
    changed = await _write_default(session, tenant_id=actor.tenant_id, model=model)
    return Executed(
        applied=changed,
        detail="Done. Live agents follow after any call in progress."
        if changed
        else "The account already uses that, so nothing changed.",
        audit_summary={"default_llm_tier": chosen, "default_llm_model": model, "changed": changed},
    )


ACCOUNT_MODEL_TIER_SET: Final = ActionTool(
    name="account_model_tier_set",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="organization",
    audit_action="organization.llm_default_set",
    where="on the AI model screen",
    schema=action_schema(
        "account_model_tier_set",
        "The AI model tier every agent without its own uses; one agent: agent_settings_set."
        + PROPOSES_ONLY,
        {"tier": {"type": "string", "enum": ["standard", "plus", "pro", "default"]}},
    ),
    plan=_plan_tier,
    execute=_execute_tier,
)


# =========================================================================================
# TELL MY TEAM: AN AGENT'S IN-CALL SWITCH, A CAMPAIGN'S OR LINE'S AFTER-CALL RULE (D-1040)
# =========================================================================================


class _AgentAlertArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID
    in_call: bool


def _in_call_words(on: bool) -> str:
    return "messages your team while the caller is on the line" if on else "does not"


async def _plan_agent_alert(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    from apps.api.team_alerts.service import read_agent_alerts

    del actor
    parsed = parse_args(_AgentAlertArgs, args)
    name = await agent_name(session, parsed.agent_id)
    view = await read_agent_alerts(session, agent_id=parsed.agent_id)
    return Plan(
        object_id=str(parsed.agent_id),
        title="Let an agent message your team during a call",
        summary=(
            f"“{name}” {_in_call_words(parsed.in_call)}"
            + ("." if parsed.in_call else " message your team during calls.")
        ),
        current=_in_call_words(view.in_call),
        proposed=_in_call_words(parsed.in_call),
        cost=None,
        reversal="Switch it back at any time on the agent's Settings tab.",
        args={"agent_id": str(parsed.agent_id), "in_call": parsed.in_call},
    )


async def _execute_agent_alert(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    from apps.api.team_alerts.service import save_in_call

    parsed = parse_args(_AgentAlertArgs, args)
    await agent_name(session, parsed.agent_id)
    view = await save_in_call(
        session, tenant_id=actor.tenant_id, agent_id=parsed.agent_id, in_call=parsed.in_call
    )
    return Executed(
        applied=True,
        detail="Saved."
        + (
            " The agent tells the team during calls once a team address is confirmed on the "
            "Alerts screen."
            if parsed.in_call and not view.in_call_live
            else ""
        ),
        audit_summary={"agent_id": str(parsed.agent_id), "in_call": str(parsed.in_call)},
    )


AGENT_TEAM_ALERT_SET: Final = ActionTool(
    name="agent_team_alert_set",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="agent",
    audit_action="agent.team_alert_set",
    where="on the agent's Settings tab",
    schema=action_schema(
        "agent_team_alert_set",
        "Whether one agent may message the business's team while a caller is on the line. "
        "Which calls alert after they end is each campaign's or line's own: "
        "job_team_alert_set." + PROPOSES_ONLY,
        {"agent_id": {"type": "string"}, "in_call": {"type": "boolean"}},
    ),
    plan=_plan_agent_alert,
    execute=_execute_agent_alert,
)


class _JobAlertArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job: Literal["campaign", "line"]
    job_id: UUID
    on_outcomes: Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=50)]
    #: `key=value`, one per watched answer; a flat list costs the shared area schema less
    #: than the screen's `{key, values}` objects and is grouped back into them here.
    on_answers: Annotated[list[Annotated[str, Field(max_length=250)]], Field(max_length=100)]


def _triggers(answers: list[str]) -> tuple[Any, ...]:
    from apps.api.team_alerts.service import MAX_FIELD_TRIGGERS, FieldTrigger

    grouped: dict[str, list[str]] = {}
    for answer in answers:
        key, sep, value = answer.partition("=")
        if not sep or not key.strip() or not value.strip():
            raise WriteRefusedError("each of `on_answers` is `key=value`")
        grouped.setdefault(key.strip(), []).append(value.strip())
    if len(grouped) > MAX_FIELD_TRIGGERS:
        raise WriteRefusedError(f"watch at most {MAX_FIELD_TRIGGERS} details")
    return tuple(FieldTrigger(key, tuple(dict.fromkeys(v))) for key, v in grouped.items())


def job_rule_words(rule: Any, outcomes: Mapping[str, str], fields: Mapping[str, str]) -> str:
    """A job's after-call rule in a sentence; `agent_settings` handover reads it too."""
    parts = [f"after a call ending {outcomes.get(k, k)}" for k in rule.on_outcomes]
    parts += [f"when {fields.get(t.key, t.key)} is {' or '.join(t.values)}" for t in rule.on_fields]
    return "; ".join(parts) or "no call"


def _job_ref(parsed: _JobAlertArgs) -> Any:
    from apps.api.team_alerts.service import HolderRef

    return HolderRef(parsed.job, parsed.job_id)


async def _plan_job_alert(session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]) -> Plan:
    from apps.api.team_alerts.service import Rule, read_job_rule

    del actor
    parsed = parse_args(_JobAlertArgs, args)
    view = await read_job_rule(session, _job_ref(parsed))
    outcomes = {o.key: o.label for o in view.outcomes}
    fields = {f.key: f.label for f in view.fields}
    allowed = {f.key: set(f.values) for f in view.fields}
    if any(k not in outcomes for k in parsed.on_outcomes):
        raise WriteRefusedError(
            "an outcome is not one of this job's agent's; take the keys from agent_settings "
            "handover"
        )
    on_fields = _triggers(parsed.on_answers)
    for trigger in on_fields:
        if trigger.key not in allowed or not set(trigger.values) <= allowed[trigger.key]:
            raise WriteRefusedError(
                "an answer is not one this campaign's or line's calls note; take them from "
                "agent_settings handover"
            )
    wanted = Rule(on_outcomes=tuple(parsed.on_outcomes), on_fields=on_fields)
    noun = "Campaign" if parsed.job == "campaign" else "Inbound line"
    return Plan(
        object_id=str(parsed.job_id),
        title="Choose which calls of a campaign or line alert you",
        summary=(
            f"{noun} “{view.name}” will tell you and your team: "
            f"{job_rule_words(wanted, outcomes, fields)}."
        ),
        current=job_rule_words(view.rule, outcomes, fields),
        proposed=job_rule_words(wanted, outcomes, fields),
        cost=None,
        reversal=f"Change or clear it at any time in the {noun.lower()}'s Alerts.",
        args={
            "job": parsed.job,
            "job_id": str(parsed.job_id),
            "on_outcomes": list(dict.fromkeys(parsed.on_outcomes)),
            "on_answers": [f"{t.key}={v}" for t in on_fields for v in t.values],
        },
    )


async def _execute_job_alert(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    from apps.api.team_alerts.service import Rule, save_job_rule

    del actor
    parsed = parse_args(_JobAlertArgs, args)
    rule = Rule(on_outcomes=tuple(parsed.on_outcomes), on_fields=_triggers(parsed.on_answers))
    await save_job_rule(session, _job_ref(parsed), rule)
    return Executed(
        applied=True,
        detail="Saved.",
        audit_summary={
            "job": parsed.job,
            "job_id": str(parsed.job_id),
            "outcomes": str(len(rule.on_outcomes)),
            "fields": str(len(rule.on_fields)),
        },
    )


JOB_TEAM_ALERT_SET: Final = ActionTool(
    name="job_team_alert_set",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="campaign",
    audit_action="team_alert.job_set",
    where="in the campaign's or line's Alerts",
    schema=action_schema(
        "job_team_alert_set",
        "Which calls of one campaign or one inbound line tell everyone on the hot-lead list, "
        "after the call ends: the WHOLE rule, outcomes and answers (`key=value`). Job ids, "
        "keys and answers from agent_settings `handover`." + PROPOSES_ONLY,
        {
            "job": {"type": "string", "enum": ["campaign", "line"]},
            "job_id": {"type": "string"},
            "on_outcomes": {"type": "array", "items": {"type": "string"}},
            "on_answers": {"type": "array", "items": {"type": "string"}},
        },
    ),
    plan=_plan_job_alert,
    execute=_execute_job_alert,
)


# =========================================================================================
# TEAM ADDRESSES
# =========================================================================================

ContactAct = Literal["add", "remove", "resend_code"]


class _ContactArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    act: ContactAct
    team_contact_id: UUID | None
    address: Annotated[str, Field(min_length=3, max_length=254)] | None


#: The audit action each act's own route writes (`team_alerts/routes.py`).
_CONTACT_AUDIT: Final[dict[str, str]] = {
    "remove": "team_alert.contact_removed",
    "resend_code": "team_alert.code_sent",
}

_CONTACT_TITLES: Final[dict[str, str]] = {
    "add": "Add a team address",
    "remove": "Stop telling a team address",
    "resend_code": "Send a new code to a team address",
}


_EMAIL: Final[TypeAdapter[EmailStr]] = TypeAdapter(EmailStr)


def _team_email(raw: str | None) -> str:
    """One email address, checked as the Alerts screen's form checks it
    (`team_alerts/routes.TeamContactIn`), lower-cased as the service stores it."""
    try:
        return str(_EMAIL.validate_python((raw or "").strip())).lower()
    except ValidationError as exc:
        raise WriteRefusedError(
            "`address` must be one email address; a WhatsApp number is added on the Alerts screen",
            plain="That is not one email address.",
        ) from exc


async def _listed(session: AsyncSession, address: str) -> bool:
    """Is this email already a live team address? `add_contact` returns such a contact
    unchanged and sends no code."""
    return (
        await session.execute(
            text(
                "SELECT 1 FROM team_alert_contacts WHERE address = :address "
                "AND channel = 'email' AND removed_at IS NULL"
            ),
            {"address": address},
        )
    ).first() is not None


async def _plan_contact(session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]) -> Plan:
    from apps.api.team_alerts.service import _live_contact

    del actor
    parsed = parse_args(_ContactArgs, args)
    if parsed.act == "add":
        address = _team_email(parsed.address)
        if await _listed(session, address):
            raise WriteRefusedError(
                "that address is already on the team list, so nothing would change",
                plain="That address is already on your team list.",
            )
        return Plan(
            object_id="",
            title=_CONTACT_TITLES["add"],
            summary=(
                f"{_masked(address)} is added and sent a six-digit code. Nothing is sent "
                "to it until the code is typed on the Alerts screen."
            ),
            current=None,
            proposed=_masked(address),
            cost=None,
            reversal="Remove it on the Alerts screen at any time.",
            args={"act": "add", "team_contact_id": None, "address": address},
        )
    if parsed.team_contact_id is None:
        raise WriteRefusedError("`team_contact_id` is needed; take it from agent_settings handover")
    contact = await _live_contact(session, parsed.team_contact_id)
    shown = _masked(contact.address)
    if parsed.act == "resend_code" and contact.verified:
        raise WriteRefusedError(
            "that address is already confirmed, so no code is needed",
            plain="That address is already confirmed. No code is needed.",
        )
    summaries = {
        "remove": f"{shown} stops getting lead alerts.",
        "resend_code": f"A new code is sent to {shown}.",
    }
    return Plan(
        object_id=str(parsed.team_contact_id),
        title=_CONTACT_TITLES[parsed.act],
        summary=summaries[parsed.act],
        current=shown + ("" if contact.verified else " (not confirmed yet)"),
        proposed=shown,
        cost=None,
        reversal="Add it again on the Alerts screen; it needs a new code."
        if parsed.act == "remove"
        else "Change it on the Alerts screen at any time.",
        args={"act": parsed.act, "team_contact_id": str(parsed.team_contact_id), "address": None},
    )


async def _execute_contact(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    from apps.api.team_alerts import service

    parsed = parse_args(_ContactArgs, args)
    if parsed.act == "add":
        address = _team_email(parsed.address)
        # `add_contact` hands back an address already listed without sending it a code.
        if await _listed(session, address):
            return Executed(
                applied=False,
                detail="That address is already on your team list, so nothing changed.",
                audit_summary={"act": "add", "changed": False},
            )
        contact = await service.add_contact(session, tenant_id=actor.tenant_id, address=address)
        return Executed(
            applied=True,
            detail="Added. A code was emailed to it; type it on the Alerts screen.",
            audit_summary={"act": "add"},
            audit_action="team_alert.contact_added",
            object_id=str(contact.id),
        )
    assert parsed.team_contact_id is not None
    if parsed.act == "remove":
        agents = await service.remove_contact(session, contact_id=parsed.team_contact_id)
        await service.resync_agents(session, agents)
        detail = "Removed."
    else:
        # `resend_code` sends nothing to an address confirmed since the card was shown.
        before = await service._live_contact(session, parsed.team_contact_id)
        if before.verified:
            return Executed(
                applied=False,
                detail="That address is already confirmed, so no code was sent.",
                audit_summary={"act": parsed.act, "changed": False},
            )
        await service.resend_code(
            session, tenant_id=actor.tenant_id, contact_id=parsed.team_contact_id
        )
        detail = "A new code was sent."
    return Executed(
        applied=True,
        detail=detail,
        audit_summary={"act": parsed.act},
        audit_action=_CONTACT_AUDIT[parsed.act],
    )


TEAM_ALERT_CONTACT: Final = ActionTool(
    name="team_alert_contact",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="team_alert_contact",
    audit_action="team_alert.contact_changed",
    where="on the Alerts screen",
    schema=action_schema(
        "team_alert_contact",
        "Add a team email to the hot-lead list, or remove one or resend its code." + PROPOSES_ONLY,
        {
            "act": {"type": "string", "enum": ["add", "remove", "resend_code"]},
            "team_contact_id": _nullable({"type": "string"}),
            "address": _nullable({"type": "string"}),
        },
    ),
    plan=_plan_contact,
    execute=_execute_contact,
)


# =========================================================================================
# KNOWLEDGE: APPROVE A WAITING UPLOAD, OR READ A FILE OR PAGE AGAIN
# =========================================================================================


class _RefreshArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: str
    act: Literal["approve", "read_again"]


async def _upload_of(session: AsyncSession, ref: str) -> dict[str, Any]:
    from apps.api.kb import store, uploads

    try:
        kind, item_id = store.parse_ref(ref)
    except ProblemError:
        raise WriteRefusedError("`item` is not a reference from `knowledge_sources`") from None
    if kind in ("fact", "pinned_fact", "note", "profile", "rule") or item_id is None:
        raise WriteRefusedError("only a file, photo or link can be approved or read again")
    return await uploads.get_upload(session, item_id)


async def _plan_refresh(session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]) -> Plan:
    from apps.api.kb.models import READ_COPY_KINDS

    del actor
    parsed = parse_args(_RefreshArgs, args)
    row = await _upload_of(session, parsed.item)
    name = strip_invisible(str(row["name"]))
    if parsed.act == "approve":
        if row["review_state"] != "pending_approval":
            raise WriteRefusedError("that item is not waiting for approval")
        title, summary = "Approve knowledge", f"“{name}” goes to every agent."
    else:
        if row["source_kind"] not in READ_COPY_KINDS:
            raise WriteRefusedError("only a PDF or a web page is read again; send a file again")
        title, summary = "Read it again", f"“{name}” is read again and agents get the new copy."
    return Plan(
        object_id=str(row["id"]),
        title=title,
        summary=summary,
        current=str(row["review_state"] if parsed.act == "approve" else row["read_state"]),
        proposed="approved" if parsed.act == "approve" else "reading",
        cost=None,
        reversal="Remove it on the What your agents know screen if it should not be there.",
        args={"item": parsed.item, "act": parsed.act},
    )


async def _execute_refresh(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    from apps.api.kb import uploads
    from apps.api.kb.models import READ_COPY_KINDS
    from apps.api.kb.reading import queue_read

    parsed = parse_args(_RefreshArgs, args)
    row = await _upload_of(session, parsed.item)
    if parsed.act == "approve":
        await uploads.confirm_upload(
            session,
            tenant_id=actor.tenant_id,
            upload_id=row["id"],
            principal=_principal_of(actor),
        )
        detail = "Approved. Agents use it from the next call."
    else:
        if row["source_kind"] not in READ_COPY_KINDS:
            raise WriteRefusedError("only a PDF or a web page is read again")
        await queue_read(session, tenant_id=actor.tenant_id, source_id=row["source_id"], force=True)
        detail = "Reading it again; the screen shows when it is done."
    return Executed(
        applied=True,
        detail=detail,
        audit_summary={"upload_id": str(row["id"]), "act": parsed.act},
        audit_action="kb.approved" if parsed.act == "approve" else "kb.reread",
    )


KNOWLEDGE_REFRESH: Final = ActionTool(
    name="knowledge_refresh",
    tier="confirm",
    undo=None,
    permission=CURATE_PERMISSION,
    object_type="kb_upload",
    audit_action="kb.refreshed",
    where="on the What your agents know screen",
    schema=action_schema(
        "knowledge_refresh",
        "Approve a waiting file or link, or read a PDF or web page again." + PROPOSES_ONLY,
        {"item": {"type": "string"}, "act": {"type": "string", "enum": ["approve", "read_again"]}},
    ),
    plan=_plan_refresh,
    execute=_execute_refresh,
)


# =========================================================================================
# CONNECTED ACCOUNTS: DISCONNECT
# =========================================================================================


class _ConnectionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: UUID


async def _connection(session: AsyncSession, connection_id: UUID) -> Any:
    from apps.api.actions.credentials import list_credentials

    found = next((c for c in await list_credentials(session) if c.id == connection_id), None)
    if found is None:
        raise ProblemError.not_found("Connection")
    return found


async def _plan_disconnect(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Plan:
    from apps.api.actions import service as actions_service

    del actor
    parsed = parse_args(_ConnectionArgs, args)
    found = await _connection(session, parsed.connection_id)
    agents = await actions_service.agents_using_credential(
        session, credential_id=parsed.connection_id
    )
    label = strip_invisible(str(found.label))
    return Plan(
        object_id=str(parsed.connection_id),
        title="Disconnect an account",
        summary=(
            f"“{label}” is disconnected. In-call actions that use it stop on "
            f"{len(agents)} agent(s); callers are told it cannot help right now."
        ),
        current=f"{label} ({found.kind}), connected",
        proposed="disconnected",
        cost=None,
        reversal="Connect it again on the Integrations screen; you sign in again.",
        args={"connection_id": str(parsed.connection_id)},
    )


async def _execute_disconnect(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    from apps.api.actions import credentials as creds
    from apps.api.actions import service as actions_service
    from apps.api.actions.routes import resync_agents, revocable, revoke_at_vendor

    parsed = parse_args(_ConnectionArgs, args)
    agents = await actions_service.agents_using_credential(
        session, credential_id=parsed.connection_id
    )
    try:
        resolved = await creds.resolve_credential(
            session, tenant_id=actor.tenant_id, credential_id=parsed.connection_id
        )
    except creds.CredentialUnusableError:
        resolved = None
    if not await creds.delete_credential(session, credential_id=parsed.connection_id):
        raise ProblemError.not_found("Connection")
    await resync_agents(session, agents)
    await revoke_at_vendor(await revocable(session, resolved))
    return Executed(
        applied=True,
        detail="Disconnected.",
        audit_summary={"agents_resynced": len(agents)},
    )


CONNECTION_DISCONNECT: Final = ActionTool(
    name="connection_disconnect",
    tier="confirm",
    undo=None,
    permission="org:manage",
    object_type="integration_credential",
    audit_action="integration_credential.deleted",
    where="on the Integrations screen",
    schema=action_schema(
        "connection_disconnect",
        "Disconnect a connected account (ids: integrations_status)." + PROPOSES_ONLY,
        {"connection_id": {"type": "string"}},
    ),
    plan=_plan_disconnect,
    execute=_execute_disconnect,
)


# =========================================================================================
# THE OWNER'S SWITCHES
# =========================================================================================

Switch = Literal[
    "staff_knowledge",
    "opt_in_before_calling",
    "save_number_whatsapp",
    "daily_summary",
    "ai_notice",
    "recording_notice",
]

_SWITCH_WORDS: Final[dict[str, tuple[str, str, str, str]]] = {
    # (what it is, where it lives, what on means, what off means)
    "staff_knowledge": (
        "Staff may add and change knowledge",
        "on the What your agents know screen",
        "Members with the staff role can add knowledge; it reaches agents without review.",
        "Only the owner can add or change knowledge.",
    ),
    "opt_in_before_calling": (
        "Only call people who opted in",
        "on the Messaging consent screen",
        "A number with no opt-in on file is refused rather than dialled.",
        "Numbers are no longer checked for an opt-in before they are dialled.",
    ),
    "save_number_whatsapp": (
        "Ask callers who book to save your number",
        "on the Phone numbers screen",
        "Callers who book, and opted in to messages, get one WhatsApp naming your number.",
        "Callers who book are not sent the save-our-number WhatsApp.",
    ),
    "daily_summary": (
        "Daily summary for the owner",
        "on the Alerts screen",
        "Each evening the day's calls, leads, spend and waiting call-backs go to the owner.",
        "No daily summary is sent.",
    ),
    # D-1021: one pair for every call of the account, answered and placed.
    "ai_notice": (
        "Every call says it is an AI assistant",
        "on Settings, Call notices",
        "Every call says so in its opening, from the next call.",
        "Calls stop saying it, and still say so to anyone who asks.",
    ),
    "recording_notice": (
        "Every call says it is recorded",
        "on Settings, Call notices",
        "Every call says so in its opening, from the next call.",
        "Calls stop saying it. They are still recorded, so tell callers another way.",
    ),
}

#: The account's notice switches by the field `set_account_notices` names them by.
_NOTICE_FIELD: Final[dict[str, str]] = {
    "ai_notice": "ai_disclosure_enabled",
    "recording_notice": "recording_notice_enabled",
}


#: The audit action each switch's own route writes, so the log reads the same either way.
_SWITCH_AUDIT: Final[dict[str, str]] = {
    "staff_knowledge": "organization.staff_kb_curation_set",
    "opt_in_before_calling": "organization.outbound_consent_policy_set",
    "save_number_whatsapp": "forwarding.save_number_switched",
    "daily_summary": "organization.daily_summary_set",
}


class _SwitchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    switch: Switch
    on: bool


async def _read_switch(session: AsyncSession, switch: str) -> bool:
    if switch in _NOTICE_FIELD:
        from apps.api.compliance.call_notices import read_account_notices

        notices = await read_account_notices(session)
        return notices.ai if switch == "ai_notice" else notices.recording
    if switch == "staff_knowledge":
        from apps.api.kb.curation import read_switch

        return await read_switch(session)
    if switch == "opt_in_before_calling":
        from apps.api.compliance.consent_policy import read_policy

        return await read_policy(session)
    if switch == "daily_summary":
        from apps.api.notifications.daily_summary import read_switch as read_summary

        return await read_summary(session)
    from apps.api.forwarding.save_number import read_switch as read_save

    return await read_save(session)


async def _write_switch(session: AsyncSession, switch: str, on: bool) -> bool:
    if switch == "staff_knowledge":
        from apps.api.kb.curation import write_switch

        return await write_switch(session, enabled=on)
    if switch == "opt_in_before_calling":
        from apps.api.compliance.consent_policy import write_policy

        return await write_policy(session, enabled=on)
    if switch == "daily_summary":
        from apps.api.notifications.daily_summary import write_switch as write_summary

        return await write_summary(session, enabled=on)
    from apps.api.forwarding.save_number import write_switch as write_save

    return await write_save(session, enabled=on)


async def _plan_switch(session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]) -> Plan:
    del actor
    parsed = parse_args(_SwitchArgs, args)
    label, where, on_words, off_words = _SWITCH_WORDS[parsed.switch]
    current = await _read_switch(session, parsed.switch)
    return Plan(
        object_id="",
        title=f"{label}: {'on' if parsed.on else 'off'}",
        summary=on_words if parsed.on else off_words,
        current="on" if current else "off",
        proposed="on" if parsed.on else "off",
        cost=None,
        reversal=f"Switch it back {where}.",
        args={"switch": parsed.switch, "on": parsed.on},
    )


async def _execute_switch(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    parsed = parse_args(_SwitchArgs, args)
    if parsed.switch in _NOTICE_FIELD:
        return await _execute_notice(actor, parsed)
    changed = await _write_switch(session, parsed.switch, parsed.on)
    return Executed(
        applied=changed,
        detail=("Switched " + ("on." if parsed.on else "off."))
        if changed
        else f"It was already {'on' if parsed.on else 'off'}.",
        audit_summary={"switch": parsed.switch, "on": parsed.on, "changed": changed},
        audit_action=_SWITCH_AUDIT[parsed.switch],
    )


async def _execute_notice(actor: ToolActor, parsed: _SwitchArgs) -> Executed:
    """`PATCH /v1/organization/call-notices`'s writer (D-1021). It opens its own transaction
    and takes the organization row's lock, which nothing in this action's transaction holds;
    a refusal (an agent's opening with no room for the notice) is raised as the route's. The
    audit action names the switch and the direction, as the route's rows do."""
    from apps.api.agents.publishing import audit_action_for, set_account_notices

    field = _NOTICE_FIELD[parsed.switch]
    result = await set_account_notices(
        tenant_id=actor.tenant_id,
        ai_disclosure_enabled=parsed.on if field == "ai_disclosure_enabled" else None,
        recording_notice_enabled=parsed.on if field == "recording_notice_enabled" else None,
        requested_by=actor.user_id,
    )
    changed = bool(result.changed)
    return Executed(
        applied=changed,
        detail=("Switched " + ("on." if parsed.on else "off."))
        if changed
        else f"It was already {'on' if parsed.on else 'off'}.",
        audit_summary={"switch": parsed.switch, "on": parsed.on, "changed": changed},
        # The account, as the route's rows name it: `first_run._ai_notice_on_file` finds an
        # owner's "off" by this object id. A flip that moved nothing is recorded under the
        # tool's own action, so the ledger never shows a notice switched that was not.
        object_id=str(actor.tenant_id),
        audit_action=audit_action_for(field, enabled=parsed.on) if changed else None,
    )


def _save_number_code(args: Mapping[str, Any]) -> str | None:
    """`forwarding/routes.put_save_number` demands `save_number_message:<org>` from its
    button; the other two switches' routes ask for no code."""
    from apps.api.forwarding.routes import SAVE_NUMBER_ACTION

    if args.get("switch") != "save_number_whatsapp":
        return None
    return f"{SAVE_NUMBER_ACTION}:{{org}}"


ACCOUNT_SWITCH_SET: Final = ActionTool(
    name="account_switch_set",
    tier="confirm",
    undo=None,
    action_code=_save_number_code,
    permission="org:manage",
    object_type="organization",
    audit_action="organization.switch_set",
    where="on that switch's own screen",
    schema=action_schema(
        "account_switch_set",
        "Turn an owner switch on or off." + PROPOSES_ONLY,
        {
            "switch": {
                "type": "string",
                "enum": [
                    "staff_knowledge",
                    "opt_in_before_calling",
                    "save_number_whatsapp",
                    "daily_summary",
                    "ai_notice",
                    "recording_notice",
                ],
            },
            "on": {"type": "boolean"},
        },
    ),
    plan=_plan_switch,
    execute=_execute_switch,
)


#: Appended to `WRITE_TOOLS` in this order (wire order).
COVERAGE_ACTIONS: Final[tuple[ActionTool, ...]] = (
    ACCOUNT_MODEL_TIER_SET,
    AGENT_TEAM_ALERT_SET,
    TEAM_ALERT_CONTACT,
    KNOWLEDGE_REFRESH,
    CONNECTION_DISCONNECT,
    ACCOUNT_SWITCH_SET,
)

#: Appended LAST to `WRITE_TOOLS` (wire order is part of the cacheable prefix).
JOB_ALERT_ACTIONS: Final[tuple[ActionTool, ...]] = (JOB_TEAM_ALERT_SET,)


# =========================================================================================
# READS (client realm only, `service.realm_read_tools`)
# =========================================================================================


async def _connection_check(
    session: AsyncSession, context: ToolContext, args: Mapping[str, Any]
) -> str:
    """`POST /v1/integrations/credentials/{id}/test`'s own function: a proof that sends
    nothing to anyone (a payment key lists one payment, a sign-in mints a token) and writes
    nothing here, which is what lets it be a read."""
    from apps.api.actions.routes import test_credential
    from apps.api.core.context import Principal

    try:
        connection_id = UUID(str(args.get("connection_id")))
    except ValueError:
        return "`connection_id` is not an id; take it from integrations_status."
    assert context.tenant_id is not None
    principal = Principal(
        realm="client", user_id=context.user_id, tenant_id=context.tenant_id, role=context.role
    )
    try:
        result = await test_credential(connection_id, session, principal)
    except ProblemError:
        return "No connection with that id in this account."
    return ("Works: " if result.ok else "Does not work: ") + result.message


CONNECTION_CHECK: Final = ReadTool(
    name="connection_check",
    description="Check one connected account still works; sends nothing.",
    parameters={
        "type": "object",
        "properties": {"connection_id": {"type": "string"}},
        "required": ["connection_id"],
        "additionalProperties": False,
    },
    # The route's own permission: the check opens the stored secret to prove it.
    permission="org:manage",
    run=_connection_check,
)


async def _account_switches(
    session: AsyncSession, context: ToolContext, args: Mapping[str, Any]
) -> str:
    """Each owner switch `account_switch_set` changes, and whether it is on, read by the
    switch's own reader."""
    del context, args
    lines = []
    for switch, (label, where, _on, _off) in _SWITCH_WORDS.items():
        state = "on" if await _read_switch(session, switch) else "off"
        lines.append(f"{label} ({switch}): {state}, {where}.")
    return " ".join(lines)


ACCOUNT_SWITCHES: Final = ReadTool(
    name="account_switches",
    description=(
        "The owner switches (daily summary, staff knowledge, opt-in, save-our-number, "
        "AI and recording notices)."
    ),
    parameters={"type": "object", "properties": {}, "additionalProperties": False},
    permission="org:read",
    run=_account_switches,
)

#: Composed into the CLIENT realm's reads only, after the routines read.
COVERAGE_READS: Final[tuple[ReadTool, ...]] = (HELP_LOOKUP, CONNECTION_CHECK, ACCOUNT_SWITCHES)

__all__ = ["COVERAGE_ACTIONS", "COVERAGE_READS"]
