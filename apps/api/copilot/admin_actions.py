"""The ADMIN assistant's own actions (D-694): what an operator may ask it to do.

The client action tools (`write_tools.WRITE_TOOLS`) act inside ONE account under that
account's RLS session, as a `users.id`. An operator is an `admin_users.id` acting on
platform state, so the admin realm gets its own small registry with its own actor type, and
the same two rules as the client one:

* every action states its tier, and only `confirm` exists here today — the first admin
  action is a stop button for the whole platform;
* an action whose button on the console asks for step-up asks for it here too. The
  proposal carries the confirmation string the button would send (`confirm_action`), and
  `POST /v1/admin/copilot/confirm` demands both halves of step-up — that header and a
  fresh second factor — exactly as `POST /v1/ops/platform` does.

THE PROPOSAL TOKEN IS THE CLIENT ONE'S SHAPE UNDER A DIFFERENT AUDIENCE. `sub` is the fixed
string `platform` rather than a tenant, `act.sub` is the operator, and the audience is
`calevate:admin-copilot-proposal`, so a client token cannot be confirmed here and an admin
token cannot be confirmed on the client door. The `jti` burn is the same Redis marker.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal
from uuid import UUID

import jwt
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.copilot import action_log, id_kinds
from apps.api.copilot.actions import (
    PROPOSES_ONLY,
    ActionTier,
    AuditEntry,
    Executed,
    Plan,
    WriteRefusedError,
    action_schema,
    parse_args,
)
from apps.api.copilot.identity import ASSISTANT_NAME
from apps.api.copilot.sanitize import strip_invisible
from apps.api.copilot.schemas import CopilotConfirmOut, CopilotProposalEvent
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.loadshed import set_platform_status
from apps.api.core.logging import get_logger
from apps.api.core.rbac import Permission, role_has
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.ops.halt import queue_dial_recall
from apps.api.ops.routes import platform_confirmation
from apps.api.ops.service import read_halt_state

log = get_logger(__name__)

#: The admin proposal's audience. Distinct from `write_tools.PROPOSAL_AUDIENCE`, so neither
#: realm's door accepts the other's token.
ADMIN_PROPOSAL_AUDIENCE: Final = "calevate:admin-copilot-proposal"

#: `sub` on every admin token: the platform, not a tenant.
PLATFORM_SUBJECT: Final = "platform"


@dataclass(frozen=True, slots=True)
class AdminActor:
    """Who an admin action runs for. Ids only (hard rule 6)."""

    admin_user_id: UUID
    role: str
    viewing_tenant_id: UUID | None


def admin_actor_for(principal: Principal, *, viewing_tenant_id: UUID | None) -> AdminActor | None:
    """The admin actor behind this principal, or None.

    An IMPERSONATING operator is refused here: inside a view-as session the operator is
    acting as the client's console, and platform actions do not belong to that session.
    """
    if (
        principal.realm != "admin"
        or principal.impersonating
        or principal.user_id is None
        or principal.role is None
    ):
        return None
    return AdminActor(
        admin_user_id=principal.user_id,
        role=principal.role,
        viewing_tenant_id=viewing_tenant_id,
    )


AdminPlanner = Callable[[AsyncSession, AdminActor, Mapping[str, Any]], Awaitable[Plan]]
AdminExecutor = Callable[[AsyncSession, AdminActor, Mapping[str, Any]], Awaitable[Executed]]


@dataclass(frozen=True, slots=True)
class AdminActionTool:
    """One action the admin assistant can take. `tier` has no default (D-694)."""

    name: str
    tier: ActionTier
    permission: Permission
    object_type: str
    audit_action: str
    schema: Mapping[str, Any]
    plan: AdminPlanner
    execute: AdminExecutor
    where: str
    #: The `X-Confirm-Action` value the equivalent BUTTON demands, computed from the
    #: canonical arguments, or None when the button asks for no step-up.
    confirm_action: Callable[[Mapping[str, Any], UUID | None], str] | None
    #: WHICH SESSION the plan, the execution and the audit row run in (D-698). `platform`
    #: is an untenanted session for platform state. `tenant` is the account whose page the
    #: operator has open (`viewing_tenant_id`), entered with its own `tenant_session` — the
    #: way the console's per-client admin routes do it, so RLS isolates the work rather
    #: than a WHERE clause — and refused when no account is open.
    scope: Literal["platform", "tenant"] = "platform"

    def __post_init__(self) -> None:
        if self.tier != "confirm":
            raise ValueError(
                f"{self.name}: the admin realm has no Undo framework for its own actions yet, "
                "so every admin action is `confirm`"
            )


# --- platform_halt_outbound -------------------------------------------------------------


class _HaltArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=300)


async def _plan_halt(session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]) -> Plan:
    """READ ONLY: the switch's current position, so the card says whether this changes it."""
    del actor
    parsed = parse_args(_HaltArgs, args)
    reason = strip_invisible(parsed.reason.strip())
    if not reason:
        raise WriteRefusedError("a halt needs a short reason, so ask the operator for one")
    state = await read_halt_state(session)
    current = "Halted" if state.outbound_halted else "Dialling normally"
    return Plan(
        object_id="1",
        title="Stop all outbound calling",
        summary=(
            "Halt outbound dialling for every client on the platform, and pull back calls "
            f"already queued. Outbound is {current.lower()} right now. Inbound answering "
            "is not affected."
        ),
        current=current,
        proposed="Halted",
        cost=None,
        reversal=(
            "Releasing the halt is a separate step on the Operations screen. Queued calls "
            "that were pulled back are not put back."
        ),
        args={"reason": reason},
    )


async def _execute_halt(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Executed:
    """`set_platform_status` and the recall — what `POST /v1/ops/platform` does for a halt."""
    parsed = parse_args(_HaltArgs, args)
    before = await read_halt_state(session)
    await set_platform_status(
        outbound_halted=True, halt_reason=parsed.reason, actor_id=str(actor.admin_user_id)
    )
    await queue_dial_recall()
    return Executed(
        applied=not before.outbound_halted,
        detail=(
            "Outbound dialling is halted for every client, and queued calls are being pulled back."
            if not before.outbound_halted
            else "Outbound dialling was already halted. Queued calls are being pulled back again."
        ),
        audit_summary={"outbound_halted": True, "reason": parsed.reason},
    )


PLATFORM_HALT_OUTBOUND: Final = AdminActionTool(
    name="platform_halt_outbound",
    tier="confirm",
    # `POST /v1/ops/platform`'s permission, which only a superadmin holds.
    permission="ops:manage",
    object_type="platform_state",
    # The button's own audit action, so one query finds every halt however it was thrown.
    audit_action="ops.halt_outbound",
    where="on the Operations screen",
    schema=action_schema(
        "platform_halt_outbound",
        "Propose halting ALL outbound calling on the platform (the big red switch), for "
        "example during an incident. It needs the operator's second factor when they "
        "confirm. Releasing a halt is not something you can do." + PROPOSES_ONLY,
        {
            "reason": {
                "type": "string",
                "description": "Why, in the operator's own words — shown on the ops screen.",
            }
        },
    ),
    plan=_plan_halt,
    execute=_execute_halt,
    confirm_action=lambda _args, _tenant: platform_confirmation(
        outbound_halted=True, load_shed_mode=None
    ),
)

# --- D-698: the per-client actions an operator takes from a client's page ----------------
#
# Each is `scope="tenant"`: it acts on the account whose page is open and runs in that
# account's own session, exactly as its console route does, and demands the confirmation
# that route demands, computed from the open account — otherwise the assistant would be a
# way around the console's step-up (`copilot/admin_routes.py::confirm_admin_copilot_proposal`).


async def _client_name(session: AsyncSession, tenant_id: UUID) -> str:
    from sqlalchemy import text

    row = (
        await session.execute(
            text("SELECT name FROM organizations WHERE id = :t"), {"t": tenant_id}
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Client")
    return strip_invisible(str(row[0]))


def _viewing(actor: AdminActor) -> UUID:
    assert actor.viewing_tenant_id is not None  # `scope="tenant"` refuses without one
    return actor.viewing_tenant_id


def _client_of(tenant: UUID | None) -> UUID:
    assert tenant is not None  # `scope="tenant"` refuses before a confirmation is computed
    return tenant


def _kyc_review_confirmation(args: Mapping[str, Any], tenant: UUID | None) -> str:
    from apps.api.compliance.kyc_admin_routes import kyc_review_confirmation

    return kyc_review_confirmation(_client_of(tenant), str(args["decision"]))


def _number_release_confirmation(args: Mapping[str, Any], tenant: UUID | None) -> str:
    from apps.api.admin.engine_workspace_routes import release_number_confirmation

    return release_number_confirmation(_client_of(tenant), UUID(str(args["number_id"])))


class _KycReviewArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    document_ref: str | None = Field(default=None, max_length=64)
    reason: str | None = Field(default=None, max_length=500)
    pan_checked: bool


async def _plan_kyc_review(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Plan:
    from apps.api.compliance.kyc_review import assert_awaiting_review

    parsed = parse_args(_KycReviewArgs, args)
    tenant_id = _viewing(actor)
    record = await assert_awaiting_review(session, tenant_id=tenant_id)
    name = await _client_name(session, tenant_id)
    reason = None if parsed.reason is None else (strip_invisible(parsed.reason.strip()) or None)
    if parsed.decision == "reject" and not reason:
        raise WriteRefusedError("a rejection needs the reason the client will be shown")
    if parsed.decision == "approve" and record.kyc_path == "manual" and not parsed.pan_checked:
        raise WriteRefusedError(
            "approving a document review needs the operator to have matched the PAN, name and "
            "date of birth at the Income Tax 'Verify Your PAN' service — ask them, and only "
            "pass `pan_checked: true` if they say it matched"
        )
    return Plan(
        object_id=str(tenant_id),
        title="Approve this client's verification"
        if parsed.decision == "approve"
        else "Reject this client's verification",
        summary=(
            f"Mark {name}'s business verification as verified"
            + (", recording that you matched the PAN at Income Tax" if parsed.pan_checked else "")
            + ". Outbound calling then depends only on the pledge and the other checks."
            if parsed.decision == "approve"
            else f"Reject {name}'s verification and show them: “{reason}”."
        )
        + " The owner's ID file is deleted either way.",
        current=str(record.status),
        proposed="verified" if parsed.decision == "approve" else "rejected",
        cost=None,
        reversal="A decision is not reopened here; the client resubmits to be reviewed again.",
        args={
            "decision": parsed.decision,
            "document_ref": parsed.document_ref,
            "reason": reason,
            "pan_checked": parsed.pan_checked,
        },
    )


async def _execute_kyc_review(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Executed:
    """`kyc_review.decide_kyc_review` — the review screen's own decision. The owner-ID file
    whose deletion it requests is removed by `workers/kyc_owner_id_purge` on its next tick
    (the screen also asks a background task to do it at once)."""
    from apps.api.compliance.kyc_review import decide_kyc_review, review_audit_summary

    parsed = parse_args(_KycReviewArgs, args)
    outcome = await decide_kyc_review(
        session,
        tenant_id=_viewing(actor),
        decision=parsed.decision,
        document_ref=parsed.document_ref,
        reason=parsed.reason,
        pan_checked=parsed.pan_checked,
        admin_id=actor.admin_user_id,
    )
    return Executed(
        applied=True,
        detail=(
            "The verification is approved."
            if parsed.decision == "approve"
            else "The verification is rejected; the client sees the reason."
        ),
        audit_summary=dict(review_audit_summary(outcome, decision=parsed.decision)),
    )


ADMIN_KYC_REVIEW: Final = AdminActionTool(
    name="admin_kyc_review",
    tier="confirm",
    permission="admin:tenants",
    object_type="kyc_record",
    audit_action="kyc.reviewed",
    where="on the client's Identity review page",
    schema=action_schema(
        "admin_kyc_review",
        "Propose approving or rejecting the open client's business verification. Approving "
        "a document review needs the operator to say they matched the PAN at Income Tax; "
        "rejecting needs the reason the client will read." + PROPOSES_ONLY,
        {
            "decision": {"type": "string", "enum": ["approve", "reject"]},
            "document_ref": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": (
                    "The registry number checked (CIN, LLPIN, Udyam), or null for the "
                    "GSTIN on file."
                ),
            },
            "reason": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "For a rejection, what was wrong, in words the client can act on.",
            },
            "pan_checked": {
                "type": "boolean",
                "description": (
                    "True only if the operator said the PAN details matched at Income Tax."
                ),
            },
        },
    ),
    plan=_plan_kyc_review,
    execute=_execute_kyc_review,
    confirm_action=_kyc_review_confirmation,
    scope="tenant",
)





# --- admin_call_lines_raise / admin_call_lines_decline (A7-19) ---------------------------
# The client's numbers page answers a request for more calls at once with two buttons: set
# the lines (which closes the request when it raises them), or decline with a reason the
# client reads. Same functions, same confirmation, same audit action as those routes.


def _call_lines_confirmation(_args: Mapping[str, Any], tenant: UUID | None) -> str:
    from apps.api.tenancy.call_lines_routes import call_lines_confirmation

    return call_lines_confirmation(_client_of(tenant))


class _RaiseLinesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    call_lines: int


async def _plan_call_lines_raise(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Plan:
    from apps.api.tenancy import call_line_requests as requests_
    from apps.api.tenancy.call_lines import read_call_lines, refuse_call_lines_out_of_range

    parsed = parse_args(_RaiseLinesArgs, args)
    refuse_call_lines_out_of_range(parsed.call_lines)
    tenant_id = _viewing(actor)
    name = await _client_name(session, tenant_id)
    state = await read_call_lines(session, tenant_id=tenant_id)
    if parsed.call_lines <= state.lines:
        raise WriteRefusedError(
            f"{name} already has {state.lines} calls at once; raising means a larger number"
        )
    asked = await requests_.open_request_for(session, tenant_id=tenant_id)
    return Plan(
        object_id=str(tenant_id),
        title="Raise this client's calls at once",
        summary=(
            f"Let {name} have {parsed.call_lines} calls at once (now {state.lines})."
            + (
                f" This answers their request for {requests_.wanted_phrase(asked)}."
                if asked is not None
                else ""
            )
        ),
        current=str(state.lines),
        proposed=str(parsed.call_lines),
        cost="More calls at the same moment are billed at the same moment.",
        reversal="It can be lowered again on the client's page.",
        args={"call_lines": parsed.call_lines},
    )


async def _execute_call_lines_raise(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Executed:
    """`tenancy.call_lines.set_call_lines` — the Calls at once panel's own write."""
    from apps.api.tenancy.call_lines import set_call_lines

    parsed = parse_args(_RaiseLinesArgs, args)
    state, moved, closed = await set_call_lines(
        session,
        tenant_id=_viewing(actor),
        lines=parsed.call_lines,
        admin_id=actor.admin_user_id,
    )
    return Executed(
        applied=moved,
        detail=(
            f"The client now has {state.lines} calls at once"
            + ("; their request is answered." if closed is not None else ".")
            if state.engine_state == "ours"
            else "The new number is being sent to the voice platform; the request closes when "
            "it is confirmed."
        ),
        audit_summary={
            "call_lines": parsed.call_lines,
            "in_force": state.lines,
            "moved": moved,
            "request_closed": None if closed is None else str(closed.id),
        },
        # The Calls at once panel's second row: the client's request is answered.
        also_audit=()
        if closed is None
        else (AuditEntry("call_lines_request.done", "call_line_request", str(closed.id)),),
    )


ADMIN_CALL_LINES_RAISE: Final = AdminActionTool(
    name="admin_call_lines_raise",
    tier="confirm",
    permission="admin:tenants",
    object_type="organization",
    audit_action="admin.call_lines_set",
    where="on the client's page, under Calls at once",
    schema=action_schema(
        "admin_call_lines_raise",
        "Propose raising how many calls the open client may have at once, which also answers "
        "its open request for more." + PROPOSES_ONLY,
        {"call_lines": {"type": "integer", "description": "The new number of calls at once."}},
    ),
    plan=_plan_call_lines_raise,
    execute=_execute_call_lines_raise,
    confirm_action=_call_lines_confirmation,
    scope="tenant",
)


class _DeclineLinesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)


class _DeclineLinesPlanned(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    reason: str


async def _plan_call_lines_decline(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Plan:
    from apps.api.tenancy import call_line_requests as requests_
    from apps.api.tenancy.models import CALL_LINE_REQUEST_TEXT_MAX

    parsed = parse_args(_DeclineLinesArgs, args)
    reason = requests_.clean_text(strip_invisible(parsed.reason))
    if reason is None or len(reason) > CALL_LINE_REQUEST_TEXT_MAX:
        raise WriteRefusedError(
            f"the reason is what the client reads: one short sentence, at most "
            f"{CALL_LINE_REQUEST_TEXT_MAX} characters"
        )
    tenant_id = _viewing(actor)
    name = await _client_name(session, tenant_id)
    asked = await requests_.open_request_for(session, tenant_id=tenant_id)
    if asked is None:
        raise WriteRefusedError(f"{name} has no open request for more calls at once")
    return Plan(
        object_id=str(asked.id),
        title="Decline this client's request for more calls at once",
        summary=(
            f"Decline {name}'s request for {requests_.wanted_phrase(asked)} calls at once "
            f"and show them: “{reason}”."
        ),
        current="open",
        proposed="declined",
        cost=None,
        reversal="A decline is not reopened; the client can ask again after a day.",
        args={"request_id": str(asked.id), "reason": reason},
    )


async def _execute_call_lines_decline(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Executed:
    """`tenancy.call_line_requests.decline` — the Decline button's own write, on the request
    the card showed (a request answered since is refused, never a newer one declined)."""
    from apps.api.tenancy import call_line_requests as requests_

    parsed = parse_args(_DeclineLinesPlanned, args)
    declined = await requests_.decline(
        session,
        tenant_id=_viewing(actor),
        request_id=parsed.request_id,
        admin_id=actor.admin_user_id,
        reason=parsed.reason,
    )
    return Executed(
        applied=True,
        detail="The request is declined; the client sees the reason on its bell.",
        audit_summary={"lines_at_request": declined.lines_at_request},
    )


ADMIN_CALL_LINES_DECLINE: Final = AdminActionTool(
    name="admin_call_lines_decline",
    tier="confirm",
    permission="admin:tenants",
    object_type="call_line_request",
    audit_action="call_lines_request.declined",
    where="on the client's page, under Calls at once",
    schema=action_schema(
        "admin_call_lines_decline",
        "Propose declining the open client's request for more calls at once, with the reason "
        "the client will read." + PROPOSES_ONLY,
        {
            "reason": {
                "type": "string",
                "description": "Why, in one short sentence written to the client.",
            }
        },
    ),
    plan=_plan_call_lines_decline,
    execute=_execute_call_lines_decline,
    # The Decline button asks for no step-up (`admin_decline_call_lines_request`).
    confirm_action=None,
    scope="tenant",
)


class _AdminNumberArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number_id: UUID


async def _plan_admin_number_release(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Plan:
    from sqlalchemy import text

    from apps.api.campaigns.last_number import refuse_last_number
    from apps.workers.redaction import redact

    parsed = parse_args(_AdminNumberArgs, args)
    name = await _client_name(session, _viewing(actor))
    row = (
        await session.execute(
            text("SELECT e164 FROM phone_numbers WHERE id = :nid AND released_at IS NULL"),
            {"nid": parsed.number_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Phone number")
    await refuse_last_number(
        session, tenant_id=_viewing(actor), number_id=parsed.number_id, knowingly=False
    )
    masked = redact(str(row[0])).text
    return Plan(
        object_id=str(parsed.number_id),
        title="Release this client's number",
        summary=f"Give up {masked} for {name}. Calls to it stop reaching their agents.",
        current=masked,
        proposed="Released",
        cost="The month already paid is not refunded.",
        reversal="A released number cannot be recovered.",
        args={"number_id": str(parsed.number_id)},
    )


async def _execute_admin_number_release(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Executed:
    """`release_engine_number(by_admin=True)` — the admin numbers panel's Release."""
    from apps.api.campaigns.engine_number_purchase import release_engine_number

    parsed = parse_args(_AdminNumberArgs, args)
    released = await release_engine_number(
        session, tenant_id=_viewing(actor), number_id=parsed.number_id, by_admin=True
    )
    return Executed(
        applied=released,
        detail="The number is released." if released else "It was already released.",
        audit_summary={"refunded": False},
    )


ADMIN_NUMBER_RELEASE: Final = AdminActionTool(
    name="admin_number_release",
    tier="confirm",
    permission="admin:tenants",
    object_type="phone_number",
    audit_action="number.released",
    where="on the client's page, under Numbers",
    schema=action_schema(
        "admin_number_release",
        "Propose releasing one of the open client's phone numbers for good (take the id from "
        "`numbers_list`)." + PROPOSES_ONLY,
        {"number_id": {"type": "string", "description": "From `numbers_list`."}},
    ),
    plan=_plan_admin_number_release,
    execute=_execute_admin_number_release,
    confirm_action=_number_release_confirmation,
    scope="tenant",
)


class _VoiceCurationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    voice_id: str = Field(min_length=1, max_length=200)
    state: Literal["enabled", "disabled", "archived"]


async def _plan_voice_curation(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Plan:
    from apps.api.agents.hosted_voices import read_hosted_voice
    from apps.api.agents.voice_curation import NOT_IN_USE, count_agents_by_engine_voice

    del actor
    parsed = parse_args(_VoiceCurationArgs, args)
    try:
        row = await read_hosted_voice(session, parsed.voice_id)
    except ProblemError:
        raise WriteRefusedError(
            "no voice in the catalogue has that id; look it up with `admin_voices`"
        ) from None
    using = (await count_agents_by_engine_voice()).get(parsed.voice_id, NOT_IN_USE).total
    if parsed.state == "archived" and row.state != "archived" and using:
        # `set_hosted_curation` refuses it (D-880); said before a confirm card is drawn.
        raise WriteRefusedError(
            f"{using} agent(s) use this voice, and a voice in use cannot be archived; move "
            "them to another voice first, or propose `disabled` to stop new choices"
        )
    label = strip_invisible(row.label)
    return Plan(
        object_id=parsed.voice_id,
        title="Change whether clients may choose this voice",
        summary=(
            f"Set “{label}” to {parsed.state} for every client. {using} agent(s) "
            "use it now and keep it; only the picker changes."
        ),
        current=row.state,
        proposed=parsed.state,
        cost=None,
        reversal="Set it back the same way on the Voices screen.",
        args={"voice_id": parsed.voice_id, "state": parsed.state},
    )


async def _execute_voice_curation(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Executed:
    """`hosted_voices.set_hosted_curation` — `PATCH /v1/ops/voices/hosted`'s call."""
    from apps.api.agents.hosted_voices import set_hosted_curation
    from apps.api.agents.voice_curation import NOT_IN_USE, count_agents_by_engine_voice

    del actor
    parsed = parse_args(_VoiceCurationArgs, args)
    row = await set_hosted_curation(session, voice_id=parsed.voice_id, state=parsed.state)
    using = (await count_agents_by_engine_voice()).get(parsed.voice_id, NOT_IN_USE).total
    return Executed(
        applied=True,
        detail=f"The voice is now {row.state}.",
        audit_summary={
            "voice_id": parsed.voice_id,
            "state": parsed.state,
            "agents_using": using,
        },
    )


ADMIN_VOICE_SET: Final = AdminActionTool(
    name="admin_voice_set",
    tier="confirm",
    permission="ops:manage",
    object_type="platform_voice_catalog",
    audit_action="ops.hosted_voice_curation_set",
    where="on the Voices screen",
    schema=action_schema(
        "admin_voice_set",
        "Propose enabling, disabling or archiving one voice for every client's picker. Agents "
        "already using it are not changed, and a voice any agent uses cannot be archived."
        + PROPOSES_ONLY,
        {
            "voice_id": {"type": "string", "description": "From `admin_voices`."},
            "state": {"type": "string", "enum": ["enabled", "disabled", "archived"]},
        },
    ),
    plan=_plan_voice_curation,
    execute=_execute_voice_curation,
    confirm_action=None,
)


# --- D-776: Pip works the auto-healer's problems -----------------------------------------
#
# Retry and resolve call `healer/decisions`, the functions behind the healer screen's two
# buttons, with each button's permission, step-up and audit action.


async def _open_incident(session: AsyncSession, ref: str) -> Any:
    from apps.api.healer import incidents

    incident = await incidents.find(session, ref)
    if incident is None:
        raise WriteRefusedError(
            "no healer problem has that reference; take the ref from `healer_incidents`"
        )
    if incident.resolved_at is not None:
        raise WriteRefusedError("that problem is already closed, so there is nothing to do")
    return incident


def _incident_words(incident: Any) -> str:
    from apps.api.healer import wording

    return wording.incident_kind(incident.trigger_code).title


class _IncidentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident: str = Field(min_length=8, max_length=36)


async def _plan_healer_retry(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Plan:
    from apps.api.healer import decisions, wording
    from apps.api.healer.playbooks import PLAYBOOK_BY_KEY

    del actor
    parsed = parse_args(_IncidentArgs, args)
    incident = await _open_incident(session, parsed.incident)
    refusal = decisions.retry_refusal(incident)
    if refusal is not None:
        raise WriteRefusedError(refusal)
    playbook = PLAYBOOK_BY_KEY[incident.playbook]
    return Plan(
        object_id=str(incident.id),
        title="Run this repair's next step now",
        summary=(
            f"“{_incident_words(incident)}”: run {playbook.title.lower()}'s next step on the "
            f"healer's next minute instead of waiting. {playbook.action} It then checks: "
            f"{playbook.verify}"
        ),
        current=wording.progress(
            playbook=incident.playbook,
            automatic=playbook.automatic,
            state=incident.state,
            attempts=incident.attempts,
            last_outcome=incident.last_outcome,
            escalated=incident.escalated_at is not None,
        ),
        proposed="Next step due now",
        cost=None,
        reversal=f"Undo: {playbook.undo}",
        args={"incident": str(incident.id)},
    )


async def _execute_healer_retry(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Executed:
    """`decisions.retry` — the healer screen's Check again now."""
    from apps.api.healer import decisions, incidents

    del actor
    parsed = parse_args(_IncidentArgs, args)
    incident = await incidents.find(session, parsed.incident)
    if incident is None:
        raise ProblemError.not_found("Incident")
    await decisions.retry(session, incident)
    return Executed(
        applied=True,
        detail="The healer runs its next step within a minute.",
        audit_summary={"playbook": incident.playbook},
        audit_tenant_id=incident.tenant_id,
    )


HEALER_RETRY: Final = AdminActionTool(
    name="healer_retry",
    tier="confirm",
    # `POST /v1/ops/healer/incidents/{id}/retry`'s permission; that button asks no step-up.
    permission="ops:manage",
    object_type="heal_incident",
    audit_action="healer.incident_retried",
    where="on the Auto-healer screen",
    schema=action_schema(
        "healer_retry",
        "Propose running one healer problem's next repair step now instead of waiting for "
        "its next check (take the ref from `healer_incidents`). Refused for a problem the "
        "healer never acts on (money, a status post) and for a switched-off repair."
        + PROPOSES_ONLY,
        {"incident": {"type": "string", "description": "The problem's ref from the list."}},
    ),
    plan=_plan_healer_retry,
    execute=_execute_healer_retry,
    confirm_action=None,
)


class _ResolveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident: str = Field(min_length=8, max_length=36)
    reason: str = Field(min_length=3, max_length=300)


async def _plan_healer_resolve(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Plan:
    from apps.api.healer import decisions

    del actor
    parsed = parse_args(_ResolveArgs, args)
    reason = strip_invisible(parsed.reason.strip())
    if len(reason) < 3:
        raise WriteRefusedError("closing a problem needs the operator's reason, in their words")
    incident = await _open_incident(session, parsed.incident)
    if incident.playbook in decisions.LINE_HOLDING:
        effect = (
            "Any client line it is holding is given back and any campaign it paused is "
            "resumed, so do this only once the cause is fixed."
        )
    else:
        effect = "The healer stops checking it."
    return Plan(
        object_id=str(incident.id),
        title="Mark this problem as handled",
        summary=f"Close “{_incident_words(incident)}”, recording: “{reason}”. {effect}",
        current=incident.state,
        proposed="resolved",
        cost=None,
        reversal="A closed problem is not reopened; the healer opens a new one if the alarm "
        "comes back.",
        args={"incident": str(incident.id), "reason": reason},
    )


async def _execute_healer_resolve(
    session: AsyncSession, actor: AdminActor, args: Mapping[str, Any]
) -> Executed:
    """`decisions.resolve` — the healer screen's Mark as handled."""
    from apps.api.healer import decisions, incidents

    parsed = parse_args(_ResolveArgs, args)
    incident = await incidents.find(session, parsed.incident)
    if incident is None:
        raise ProblemError.not_found("Incident")
    closed = await decisions.resolve(
        session,
        incident,
        actor_type="admin",
        actor_id=actor.admin_user_id,
        reason=parsed.reason,
    )
    return Executed(
        applied=closed,
        detail="Marked as handled." if closed else "It was already closed.",
        audit_summary={
            "playbook": incident.playbook,
            "was": incident.state,
            "reason": parsed.reason,
        },
        audit_tenant_id=incident.tenant_id,
    )


def _resolve_confirmation(args: Mapping[str, Any], _tenant: UUID | None) -> str:
    from apps.api.healer.routes import resolve_confirmation

    return resolve_confirmation(UUID(str(args["incident"])))


HEALER_RESOLVE: Final = AdminActionTool(
    name="healer_resolve",
    tier="confirm",
    permission="ops:manage",
    object_type="heal_incident",
    audit_action="healer.incident_resolved",
    where="on the Auto-healer screen",
    schema=action_schema(
        "healer_resolve",
        "Propose closing one healer problem as handled, with the operator's reason. A "
        "problem holding a client's line gives the line back. It needs the operator's "
        "second factor, as the screen's button does." + PROPOSES_ONLY,
        {
            "incident": {"type": "string", "description": "The problem's ref from the list."},
            "reason": {
                "type": "string",
                "description": "Why it is handled, in the operator's own words.",
            },
        },
    ),
    plan=_plan_healer_resolve,
    execute=_execute_healer_resolve,
    confirm_action=_resolve_confirmation,
)


#: Registration order is wire order. New actions APPEND.
ADMIN_ACTIONS: Final[tuple[AdminActionTool, ...]] = (
    PLATFORM_HALT_OUTBOUND,
    ADMIN_KYC_REVIEW,
    ADMIN_NUMBER_RELEASE,
    ADMIN_VOICE_SET,
    HEALER_RETRY,
    HEALER_RESOLVE,
    ADMIN_CALL_LINES_RAISE,
    ADMIN_CALL_LINES_DECLINE,
)

_BY_NAME: Final[dict[str, AdminActionTool]] = {tool.name: tool for tool in ADMIN_ACTIONS}


def admin_action_schemas() -> list[dict[str, Any]]:
    return [dict(tool.schema) for tool in ADMIN_ACTIONS]


def admin_tool_named(name: str) -> AdminActionTool | None:
    return _BY_NAME.get(name)


def is_admin_action(name: str) -> bool:
    return name in _BY_NAME


async def _may(actor: AdminActor, permission: Permission) -> bool:
    return role_has(actor.role, permission)


async def plan_admin_action(
    name: str, raw_arguments: str, *, principal: Principal | None, viewing_tenant_id: UUID | None
) -> CopilotProposalEvent:
    """One admin action call → one signed proposal. READS ONLY. Mirrors `plan_write`."""
    # Imported here: `write_tools` imports the agent actions, which import nothing of this
    # module, but sharing its key and constants at module level would be a cycle the day
    # write_tools needs an admin import.
    from apps.api.copilot import write_tools

    tool = _BY_NAME.get(name)
    if tool is None:  # pragma: no cover - the loop only routes registered names here
        raise WriteRefusedError(f"`{name}` is not a tool you have")
    actor = (
        None
        if principal is None
        else admin_actor_for(principal, viewing_tenant_id=viewing_tenant_id)
    )
    if actor is None:
        raise WriteRefusedError(
            f"`{name}` is a platform action and this session cannot take one — inside a "
            "view-as session, platform actions are not available"
        )
    if not await _may(actor, tool.permission):
        raise WriteRefusedError(
            f"this operator's role may not do what `{name}` proposes, so do not offer it"
        )
    try:
        parsed = json.loads(raw_arguments or "")
    except ValueError as exc:
        raise WriteRefusedError("the tool call was not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise WriteRefusedError("the tool call was not an object")
    if tool.scope == "tenant":
        if viewing_tenant_id is None:
            raise WriteRefusedError(
                f"`{name}` acts on one client's account and no client's page is open — tell "
                "the operator to open that client's page first"
            )
        async with tenant_session(viewing_tenant_id) as session:
            plan = await id_kinds.plan_correctably(tool.plan, session, actor, parsed)
    else:
        async with untenanted_session() as session:
            # A platform-wide session: RLS would not hide another account, so no probe.
            plan = await id_kinds.plan_correctably(tool.plan, session, actor, parsed, probe=False)
    issued_at = datetime.now(UTC)
    expires_at = (issued_at + write_tools.PROPOSAL_TTL).replace(microsecond=0)
    claims: dict[str, Any] = {
        "aud": ADMIN_PROPOSAL_AUDIENCE,
        "sub": PLATFORM_SUBJECT,
        write_tools.ACTOR_CLAIM: {"sub": str(actor.admin_user_id)},
        "jti": str(uuid7()),
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "tool": tool.name,
        "args": plan.args,
        "obj": plan.object_id,
        "viewing": None if viewing_tenant_id is None else str(viewing_tenant_id),
    }
    return CopilotProposalEvent(
        token=jwt.encode(
            claims, write_tools.signing_key(), algorithm=write_tools.PROPOSAL_ALGORITHM
        ),
        tool=tool.name,
        title=strip_invisible(plan.title),
        summary=strip_invisible(plan.summary),
        object_type=tool.object_type,
        object_id=plan.object_id,
        current=None if plan.current is None else strip_invisible(plan.current),
        proposed=strip_invisible(plan.proposed),
        cost=None if plan.cost is None else strip_invisible(plan.cost),
        reversal=strip_invisible(plan.reversal),
        expires_at=expires_at,
        confirm_action=(
            None
            if tool.confirm_action is None
            else tool.confirm_action(plan.args, viewing_tenant_id)
        ),
    )


def _refused(detail: str) -> ProblemError:
    return ProblemError(
        kind="permission",
        code="copilot_proposal_invalid",
        title="That change could not be confirmed",
        detail=detail,
        remediation=f"Ask {ASSISTANT_NAME} again — nothing has been changed.",
    )


async def _execute_and_audit(
    session: AsyncSession,
    tool: AdminActionTool,
    actor: AdminActor,
    args: Mapping[str, Any],
    *,
    principal: Principal,
    tenant_id: UUID | None,
    object_id: str | None,
    ip: str | None,
) -> Executed:
    executed = await tool.execute(session, actor, args)
    # A platform-scope act about one client (a healer incident) lands in that client's trail,
    # as its console route writes it.
    audited_tenant = tenant_id or executed.audit_tenant_id
    await write_audit(
        session,
        action=tool.audit_action,
        actor=principal,
        tenant_id=audited_tenant,
        object_type=tool.object_type,
        object_id=object_id,
        ip=ip,
        summary={"via": "copilot", "tool": tool.name, **executed.audit_summary},
    )
    for entry in executed.also_audit:
        await write_audit(
            session,
            action=entry.action,
            actor=principal,
            tenant_id=entry.tenant_id or audited_tenant,
            object_type=entry.object_type,
            object_id=entry.object_id,
            ip=ip,
            summary={"via": "copilot", "tool": tool.name},
        )
    return executed


async def confirm_admin(
    session: AsyncSession,
    token: str,
    *,
    principal: Principal,
    require_step_up: Callable[[str], None],
    ip: str | None,
) -> CopilotConfirmOut:
    """Verify, re-check, step-up, burn, execute, audit, log — `write_tools.confirm`'s order."""
    from apps.api.copilot import write_tools

    try:
        claims = jwt.decode(
            token,
            write_tools.signing_key(),
            algorithms=[write_tools.PROPOSAL_ALGORITHM],
            audience=ADMIN_PROPOSAL_AUDIENCE,
            leeway=write_tools.PROPOSAL_CLOCK_SKEW_S,
            options={"require": ["exp", "iat", "jti", "sub", "aud", "act", "tool", "args"]},
        )
    except jwt.PyJWTError as exc:
        log.info("admin_copilot_proposal_rejected", extra={"error": type(exc).__name__})
        raise _refused("This suggestion is no longer valid.") from exc
    tool = _BY_NAME.get(str(claims.get("tool")))
    act = claims.get(write_tools.ACTOR_CLAIM)
    if tool is None or claims.get("sub") != PLATFORM_SUBJECT:
        raise _refused(f"This suggestion refers to something {ASSISTANT_NAME} can no longer do.")
    viewing_raw = claims.get("viewing")
    viewing = UUID(viewing_raw) if isinstance(viewing_raw, str) else None
    actor = admin_actor_for(principal, viewing_tenant_id=viewing)
    if actor is None or not isinstance(act, dict) or act.get("sub") != str(actor.admin_user_id):
        raise _refused("This suggestion was made for someone else.")
    if not await _may(actor, tool.permission):
        raise ProblemError(
            kind="permission",
            code="forbidden",
            title="Forbidden",
            detail="Your role cannot make this change.",
            remediation="Ask a superadmin to confirm it instead.",
        )
    args = claims["args"]
    if not isinstance(args, dict):  # pragma: no cover - `require` already demands it
        raise _refused("This suggestion is no longer valid.")
    # STEP-UP BEFORE THE BURN: a refusal for a stale second factor must leave the token
    # usable once the operator has re-proved it.
    if tool.scope == "tenant" and viewing is None:
        raise _refused("This suggestion was made without a client's page open.")
    if tool.confirm_action is not None:
        require_step_up(tool.confirm_action(args, viewing))
    object_id = str(claims.get("obj") or "") or None
    await write_tools.burn_proposal(str(claims["jti"]))
    committed = False
    try:
        if tool.scope == "tenant":
            assert viewing is not None
            # The work and its audit row commit together in the client's own session; the
            # action-log row below lives in the platform table and follows them.
            async with tenant_session(viewing) as scoped:
                executed = await _execute_and_audit(
                    scoped,
                    tool,
                    actor,
                    args,
                    principal=principal,
                    tenant_id=viewing,
                    object_id=object_id,
                    ip=ip,
                )
            # Committed on leaving the block: a failure from here on cannot take the change
            # back, so the token must stay spent or the same card runs it a second time.
            committed = True
        else:
            executed = await _execute_and_audit(
                session,
                tool,
                actor,
                args,
                principal=principal,
                tenant_id=None,
                object_id=object_id,
                ip=ip,
            )
        await action_log.insert(
            session,
            action_log.NewAction(
                realm="admin",
                tool=tool.name,
                tier=tool.tier,
                status="done",
                source="interactive",
                object_type=tool.object_type,
                actor_id=actor.admin_user_id,
                tenant_id=viewing,
                object_id=str(claims.get("obj") or "") or None,
                args=args,
                summary=executed.detail,
            ),
        )
    except BaseException:
        if not committed:
            await write_tools.unburn_proposal(str(claims["jti"]))
        raise
    return CopilotConfirmOut(
        tool=tool.name,
        object_type=tool.object_type,
        object_id=str(claims.get("obj") or ""),
        applied=executed.applied,
        detail=strip_invisible(executed.detail),
    )


__all__ = [
    "ADMIN_ACTIONS",
    "ADMIN_PROPOSAL_AUDIENCE",
    "PLATFORM_HALT_OUTBOUND",
    "AdminActionTool",
    "AdminActor",
    "admin_action_schemas",
    "admin_actor_for",
    "confirm_admin",
    "is_admin_action",
    "plan_admin_action",
]
