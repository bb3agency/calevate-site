"""The campaign workspace: main task, sources, the campaign's script and Pip's draft of it,
and the questions its calls could not answer (D-992). `campaigns/workspace.py` holds the rules.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import AsyncIterator, Iterable
from datetime import datetime
from typing import Annotated, Any, Final, Literal
from uuid import UUID

import openpyxl
from calevate_shared.call_script import CallScript
from calevate_shared.engine import VoiceEngine
from calevate_shared.extraction import ExtractionField, RefusalReason
from calevate_shared.lead_fields import core_fields
from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import give_callers_time, script_builder, script_gate, script_proposals
from apps.api.agents.extraction_routes import MAX_EXTRACTION_FIELDS
from apps.api.agents.languages import LANGUAGE_LABELS, client_language_tags
from apps.api.agents.mistake_fixes import Holder
from apps.api.agents.owner_plan_text import laid_out
from apps.api.agents.script_plan import EXAMPLE_LIMITS
from apps.api.agents.service import (
    CAMPAIGN_HOLDING_STATUSES,
    refuse_campaign_opening_over_limit,
)
from apps.api.agents.trial_calls import attest_own_number, place_trial_call
from apps.api.agents.workspace_slots import SLOTS_FULL_RESPONSES
from apps.api.billing.ai_quota import require_ai_assist
from apps.api.campaigns import (
    diagnose,
    notes_live,
    script_draft,
    script_history,
    script_merge,
    step_outcomes,
    workspace,
)
from apps.api.campaigns import notes as campaign_notes
from apps.api.campaigns import settings as campaign_settings_rules
from apps.api.campaigns.engine_agent import needs_its_own, put_campaign_live
from apps.api.campaigns.engine_numbers import platform_lines
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import assert_view_as_may, client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.rbac import permission_meta
from apps.api.db.session import tenant_session
from apps.api.engine import engine_for
from apps.api.engine.hang_up import EndsSomeCalls, HangsUpCalls, can_end
from apps.api.engine.number_shapes import digits
from apps.api.ingest.service import normalize_phone
from apps.api.kb import uploads as kb_uploads
from apps.api.kb.curation import goes_live_without_review, requires_kb_curation
from apps.api.kb.picks import MAX_PICKS
from apps.api.reliability.service import require_idempotency_key
from apps.api.teach.routes import read_bounded_upload
from apps.api.teach.struggles import list_struggles
from apps.api.tenancy.core_labels import core_labels
from apps.workers.campaign_script_ask import INSTRUCTION_MAX, Tone

log = get_logger(__name__)

router = APIRouter(prefix="/v1/campaigns", tags=["campaigns"])
Session = Annotated[AsyncSession, Depends(db)]
Reader = Annotated[Principal, Depends(requires("leads:read"))]
Dispatcher = Annotated[Principal, Depends(requires("leads:dispatch"))]
KbWriter = Annotated[Principal, Depends(requires_kb_curation())]


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CampaignLeftOutOut(_Out):
    """A part of Pip's script kept as the owner had it, a warning its repairs could not clear
    (ready), or a part it could not write (failed). `LeftOutPartOut`'s shape."""

    part: str
    label: str
    rule: str
    added: bool
    unfixed: bool


class CampaignProposalOut(_Out):
    id: UUID
    status: Literal["drafting", "ready", "failed"]
    requested_at: datetime
    #: The script it was written from (null for a campaign's first script).
    base_script: CallScript | None
    script: CallScript | None
    note: str | None
    #: Who wrote it when it was not the account's own model (D-127 G-6), shown beside it.
    disclosure: str | None
    left_out: list[CampaignLeftOutOut]
    #: Failed: why (a refusal code, `crashed` or `stale`), so the screen can say what to do.
    reason: str | None
    #: Ready: Pip's one-sentence reason for each part it wrote, by the part's key
    #: (`opening_line`, `faqs`, `stages.<id>`, ...), shown beside the part in the review.
    why: dict[str, str]
    #: A fix of a mistake on real calls the healer asked Pip for (D-1005), in the owner's
    #: words; null for a draft the owner asked for.
    fixes: str | None
    #: The one part asked for ("flow", "translate", a part's name); null for the whole script.
    focus_part: str | None = None


class WorkspaceOut(_Out):
    campaign_id: UUID
    agent_id: UUID
    status: str
    main_task: str
    script: CallScript | None
    #: The agent script version this campaign put live at its last Start.
    script_live_version: int | None
    proposal: CampaignProposalOut | None
    #: The sources from What your agents know the campaign is written from.
    source_ids: list[UUID]
    #: Pip is writing the outcome of a step that has none; the call flow shows it at work.
    step_outcomes_pending: bool = False
    #: An outcome is not one Pip wrote, so the owner may give them all back to Pip to rewrite.
    step_outcomes_by_owner: bool = False
    #: The list columns the script speaks, for the People tab's chips (W6.2).
    script_details: list[str] = Field(default_factory=list, max_length=100)
    #: Moves with every saved script; a script save sends it back as `expected_digest`.
    script_digest: str


def _proposal(p: workspace.CampaignProposal | None) -> CampaignProposalOut | None:
    if p is None:
        return None
    return CampaignProposalOut(
        id=p.id,
        status=p.status,
        requested_at=p.requested_at,
        base_script=p.base_script,
        script=p.script,
        note=p.note,
        disclosure=p.disclosure,
        reason=p.reason,
        why=p.why,
        fixes=p.fixes,
        focus_part=p.focus_part,
        left_out=[
            CampaignLeftOutOut(
                part=part.part,
                label=script_proposals.part_label(part),
                rule=part.rule,
                added=part.added,
                unfixed=part.unfixed,
            )
            for part in p.left_out
        ],
    )


async def _workspace_out(session: AsyncSession, campaign_id: UUID) -> WorkspaceOut:
    w = await workspace.read_workspace(session, campaign_id)
    return WorkspaceOut(
        campaign_id=w.campaign_id,
        agent_id=w.agent_id,
        status=w.status,
        main_task=w.main_task,
        script=w.script,
        script_live_version=w.script_live_version,
        proposal=_proposal(w.proposal),
        source_ids=list(w.sources),
        step_outcomes_pending=w.step_outcomes_pending,
        step_outcomes_by_owner=w.step_outcomes_by_owner,
        script_details=workspace.script_details(w.script),
        script_digest=w.script_digest,
    )


@router.get(
    "/{campaign_id}/workspace",
    response_model=WorkspaceOut,
    openapi_extra=permission_meta("leads:read"),
    summary="The campaign's main task, sources, script and Pip's pending draft",
)
async def read_workspace(campaign_id: UUID, session: Session, _: Reader) -> WorkspaceOut:
    return await _workspace_out(session, campaign_id)


@router.get(
    "/{campaign_id}/script/checks",
    response_model=script_gate.ScriptChecksOut,
    openapi_extra=permission_meta("leads:read"),
    summary="What the script checks find in the campaign's saved script, and whether it can start",
)
async def read_script_checks(
    campaign_id: UUID, session: Session, _: Reader
) -> script_gate.ScriptChecksOut:
    await workspace.read_workspace(session, campaign_id)
    return await script_gate.holder_checks(session, "campaign", campaign_id)


class MainTaskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    main_task: str = Field(max_length=workspace.MAIN_TASK_MAX)


@router.put(
    "/{campaign_id}/main-task",
    response_model=WorkspaceOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Save what the campaign should achieve",
)
async def save_main_task(
    campaign_id: UUID,
    payload: MainTaskIn,
    session: Session,
    _: Dispatcher,
) -> WorkspaceOut:
    await workspace.save_main_task(session, campaign_id, payload.main_task)
    return await _workspace_out(session, campaign_id)


@router.get(
    "/{campaign_id}/script/versions",
    response_model=script_history.ScriptVersionsOut,
    openapi_extra=permission_meta("leads:read"),
    summary="The campaign's saved script versions, and what putting back the flow restores",
)
async def read_script_versions(
    campaign_id: UUID, session: Session, _: Reader
) -> script_history.ScriptVersionsOut:
    w = await workspace.read_workspace(session, campaign_id)
    return await script_history.versions_out(session, "campaign", campaign_id, w.script)


async def _restore(
    session: AsyncSession,
    request: Request,
    principal: Principal,
    campaign_id: UUID,
    *,
    version_id: UUID | None,
    expected_version_id: UUID | None,
) -> WorkspaceOut:
    # Committed on its own, then put live as `save_script` does: a running or paused campaign
    # would otherwise keep the replaced script on its calls until it was stopped.
    assert principal.tenant_id is not None
    async with tenant_session(principal.tenant_id) as own:
        brought = await workspace.restore_version(
            own,
            campaign_id,
            version_id=version_id,
            expected_version_id=expected_version_id,
            made_by=principal.user_id,
        )
        await write_audit(
            own,
            action="campaign.script_version_restored",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="campaign",
            object_id=str(campaign_id),
            ip=client_request_ip(request),
            summary={"version_id": str(brought.id), "owner_made": brought.owner_made},
        )
    if await workspace.holds_engine_agent(session, campaign_id):
        await put_live_after_save(principal.tenant_id, campaign_id, script=True)
    return await _workspace_out(session, campaign_id)


@router.post(
    "/{campaign_id}/script/restore-before-pip",
    response_model=WorkspaceOut,
    responses={409: {"description": "Nothing to put back, or the script changed since"}},
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Put back the owner's own last version of the script, before Pip's changes",
)
async def restore_script_before_pip(
    campaign_id: UUID,
    payload: script_history.ScriptRestoreIn,
    session: Session,
    request: Request,
    principal: Dispatcher,
) -> WorkspaceOut:
    return await _restore(
        session,
        request,
        principal,
        campaign_id,
        version_id=None,
        expected_version_id=payload.expected_version_id,
    )


@router.post(
    "/{campaign_id}/script/versions/{script_version_id}/restore",
    response_model=WorkspaceOut,
    responses={409: {"description": "That version is the script now, or it changed since"}},
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Put back one saved version of the campaign's script",
)
async def restore_script_version(
    campaign_id: UUID,
    script_version_id: UUID,
    payload: script_history.ScriptRestoreIn,
    session: Session,
    request: Request,
    principal: Dispatcher,
) -> WorkspaceOut:
    return await _restore(
        session,
        request,
        principal,
        campaign_id,
        version_id=script_version_id,
        expected_version_id=payload.expected_version_id,
    )


#: What a script save from a stale editor answers, for the OpenAPI document.
SCRIPT_CHANGED_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    409: {"description": "The script changed since the editor opened it"}
}


class ScriptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    script: CallScript
    #: The workspace's `script_digest` the editor opened: without `edited_from`, a script
    #: saved since then refuses this save (409 `script_changed_elsewhere`).
    expected_digest: str = Field(min_length=32, max_length=32)
    #: The Pip draft this save keeps, settled in the same transaction, so a save whose
    #: put-live is refused does not leave the draft standing over the kept script.
    proposal_id: UUID | None = None
    #: The script the editor opened, the one `expected_digest` names. Anything saved since
    #: (Pip's passes, a colleague) is kept, and the save is refused (409
    #: `script_changed_elsewhere`) only where a person changed the same words
    #: (`campaigns/script_merge`).
    edited_from: CallScript | None = None


@router.post(
    "/{campaign_id}/script/step-outcomes/rewrite",
    response_model=WorkspaceOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Give every step outcome back to Pip to rewrite",
)
async def rewrite_step_outcomes(
    campaign_id: UUID, session: Session, request: Request, principal: Dispatcher
) -> WorkspaceOut:
    # Committed on its own so the pass it queues reads the record; the pass puts the
    # rewritten script live itself, as it does any outcomes it writes.
    assert principal.tenant_id is not None
    async with tenant_session(principal.tenant_id) as own:
        await step_outcomes.hand_back_to_pip(own, "campaign", campaign_id)
        await write_audit(
            own,
            action="campaign.step_outcomes_handed_to_pip",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="campaign",
            object_id=str(campaign_id),
            ip=client_request_ip(request),
            summary={},
        )
    return await _workspace_out(session, campaign_id)


async def _put_script_live(tenant_id: UUID, campaign_id: UUID) -> str | None:
    """A saved script onto the campaign's calls, refused while a `block` script check faults
    it (`script_gate.refuse_if_blocked`); the script stays saved."""
    async with tenant_session(tenant_id) as own:
        await script_gate.refuse_if_blocked(own, "campaign", campaign_id)
    return await put_campaign_live(
        tenant_id=tenant_id, campaign_id=campaign_id, require_holding=True
    )


async def put_live_after_save(tenant_id: UUID, campaign_id: UUID, *, script: bool = False) -> None:
    """Put a committed edit on the campaign's engine agent. A refusal says the edit is kept,
    so the owner saves again rather than typing it again (`inbound/routes`' same step); an
    engine that is not answering queues it instead. `script`: the edit put a script in
    place, which goes on calls only past the script checks (`_put_script_live`)."""
    await notes_live.put_live_or_queue(
        tenant_id,
        "campaign",
        campaign_id,
        publish=lambda: (
            _put_script_live(tenant_id, campaign_id)
            if script
            else put_campaign_live(
                tenant_id=tenant_id, campaign_id=campaign_id, require_holding=True
            )
        ),
    )


@router.put(
    "/{campaign_id}/script",
    response_model=WorkspaceOut,
    responses=SCRIPT_CHANGED_RESPONSES,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Save the campaign's script; a running or paused campaign's calls get it at once",
)
async def save_script(
    campaign_id: UUID,
    payload: ScriptIn,
    session: Session,
    request: Request,
    principal: Dispatcher,
) -> WorkspaceOut:
    """Stored in its own transaction, then, when the campaign holds its engine agent, put live
    on it: Resume does not republish, so a running or paused campaign would otherwise keep
    its old script until it was stopped. A draft's reaches its calls at Start."""
    return await _save_then_put_live(
        session,
        request,
        principal,
        campaign_id,
        script=payload.script,
        proposal_id=payload.proposal_id,
        expected_digest=payload.expected_digest,
        edited_from=payload.edited_from,
    )


async def _save_then_put_live(
    session: AsyncSession,
    request: Request,
    principal: Principal,
    campaign_id: UUID,
    *,
    script: CallScript | None,
    proposal_id: UUID | None,
    expected_digest: str | None = None,
    edited_from: CallScript | None = None,
) -> WorkspaceOut:
    """Save, settle the draft it came from, then put it live: the one way the page's Save and
    Keep on a streamed draft both take. `script` None keeps the draft exactly as Pip wrote
    it, read under the row lock (`script_draft.ready_script`), so a stale draft is refused.

    An edited script carries the digest it was opened at and, from the page, the script
    itself. With that script, a save that met a newer one is merged onto it under the row
    lock (`script_merge.onto_current`), which is then the check: comparing the digest as well
    would refuse every save made after one of Pip's passes. Without it the digest alone
    decides (`workspace.save_script`)."""
    assert principal.tenant_id is not None
    async with tenant_session(principal.tenant_id) as own:
        if script is None:
            assert proposal_id is not None
            script = await script_draft.ready_script(own, "campaign", campaign_id, proposal_id)
        else:
            script = await script_merge.onto_current(
                own,
                "campaign",
                campaign_id,
                script,
                edited_from=edited_from,
                saved_by=principal.user_id,
            )
        author: script_history.Author = "owner"
        if proposal_id is not None:
            copied = await workspace.offered_copy(own, campaign_id, proposal_id)
            author = "copied" if copied else "pip_draft"
        await workspace.save_script(
            own,
            campaign_id,
            script,
            author=author,
            made_by=principal.user_id,
            expected_digest=None if edited_from is not None else expected_digest,
        )
        if proposal_id is not None and not await workspace.clear_proposal(
            own, campaign_id, proposal_id
        ):
            raise ProblemError.not_found("Draft")
        await write_audit(
            own,
            action="campaign.script_saved",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="campaign",
            object_id=str(campaign_id),
            ip=client_request_ip(request),
            summary={"from_draft": proposal_id is not None},
        )
    if await workspace.holds_engine_agent(session, campaign_id):
        await put_live_after_save(principal.tenant_id, campaign_id, script=True)
    return await _workspace_out(session, campaign_id)


class CopySourceOut(_Out):
    kind: Literal["campaign", "inbound_line"]
    id: UUID
    name: str
    #: How many steps its call flow has, so the owner can tell two similar names apart.
    steps: int


class CopySourcesOut(_Out):
    sources: list[CopySourceOut] = Field(max_length=workspace.COPY_SOURCES_MAX)


class CopyScriptIn(_Out):
    kind: Literal["campaign", "inbound_line"]
    id: UUID


#: The longest pasted script read, in characters.
PASTE_MAX: Final = 200_000


class PasteScriptIn(_Out):
    #: A script as "Copy this script" gives it (JSON).
    text: str = Field(min_length=2, max_length=PASTE_MAX)


@router.get(
    "/{campaign_id}/script/copy-sources",
    response_model=CopySourcesOut,
    openapi_extra=permission_meta("leads:read"),
    summary="This account's other campaigns and inbound lines whose script can be copied",
)
async def list_copy_sources(campaign_id: UUID, session: Session, _: Reader) -> CopySourcesOut:
    found = await workspace.copy_sources(session, campaign_id)
    return CopySourcesOut(
        sources=[CopySourceOut(kind=f.kind, id=f.id, name=f.name, steps=f.steps) for f in found]
    )


async def _offer(
    session: AsyncSession,
    request: Request,
    principal: Principal,
    campaign_id: UUID,
    script: CallScript,
    *,
    origin: str,
    how: Literal["copied", "pasted"],
) -> WorkspaceOut:
    """Offer a copied or pasted script as a draft, after the length check every save runs."""
    assert principal.tenant_id is not None
    await script_builder.refuse_job_if_too_long(
        session, kind="campaign", tenant_id=principal.tenant_id, job_id=campaign_id, script=script
    )
    proposal = await workspace.offer_script(
        session, campaign_id, script, origin=origin, requested_by=principal.user_id
    )
    await write_audit(
        session,
        action="campaign.script_offered",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="campaign",
        object_id=str(campaign_id),
        ip=client_request_ip(request),
        summary={"how": how, "proposal_id": str(proposal.id)},
    )
    return await _workspace_out(session, campaign_id)


@router.post(
    "/{campaign_id}/script/copy",
    response_model=WorkspaceOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Start from another campaign's or line's script, as a draft to review",
    description=(
        "Nothing goes live: the copy is offered as a draft with Keep and Discard, like Pip's. "
        "The notices are written again for this campaign once it is kept. Refused while Pip "
        "is writing (`campaign_script_in_progress`)."
    ),
)
async def copy_script(
    campaign_id: UUID,
    payload: CopyScriptIn,
    session: Session,
    request: Request,
    principal: Dispatcher,
) -> WorkspaceOut:
    if payload.kind == "campaign" and payload.id == campaign_id:
        raise ProblemError(
            kind="validation",
            code="script_copy_self",
            title="Pick another script",
            detail="This is this campaign's own script.",
        )
    name, script = await workspace.read_copy_source(session, payload.kind, payload.id)
    return await _offer(
        session, request, principal, campaign_id, script, origin=f"Copied from {name}", how="copied"
    )


@router.post(
    "/{campaign_id}/script/paste",
    response_model=WorkspaceOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Paste a script copied from another job, as a draft to review",
    description=(
        "The text is a script as Copy this script gives it, checked like any saved script. "
        "Unreadable text is refused (`script_paste_unreadable`)."
    ),
)
async def paste_script(
    campaign_id: UUID,
    payload: PasteScriptIn,
    session: Session,
    request: Request,
    principal: Dispatcher,
) -> WorkspaceOut:
    try:
        script = CallScript.model_validate_json(payload.text)
    except ValueError:
        raise ProblemError(
            kind="validation",
            code="script_paste_unreadable",
            title="That is not a script we can read",
            detail="Paste the whole text Copy this script gave you, without changing it.",
        ) from None
    return await _offer(
        session, request, principal, campaign_id, script, origin="Pasted", how="pasted"
    )


_DRAFT_STREAM_DESCRIPTION = """\
A `text/event-stream` following the campaign's Pip draft (`campaigns/script_draft`). Events:

* `phase` · `{"phase": "reading"|"writing"|"checking"|"repairing"|"ready"|"failed"|"cancelled",
  "detail": str|null}`, whenever it moves. `detail` is the failure note.
* `line` · `{"path": "stages.2.sounds_like", "label": "Step 3 · Greeting", "text": "..."}`,
  every line of the written draft in script order, sent at `ready`.
* `diff` · `{"changes": [{"path", "label", "op": "added"|"removed"|"changed"|"same",
  "before", "after"}], "proposal_id": "<uuid>", "left_out": [{"part", "label", "rule",
  "added", "unfixed"}]}`, once, after the lines. `left_out` is the draft's warnings, the
  proposal's own `left_out`, shown before Keep.

The stream ends after `ready`, `failed` or `cancelled`. Opening it again replays the draft's
current state; with no draft it answers 404, which stops the browser reconnecting.\
"""


async def _campaign_draft_open(campaign_id: UUID, principal: Reader) -> None:
    """The stream's checks as a dependency, so another account's campaign, or one with no
    draft, is an ordinary 404 before the stream opens (`copilot/routes._job_is_yours`)."""
    assert principal.tenant_id is not None
    async with tenant_session(principal.tenant_id) as own:
        if (await script_draft.read_draft(own, "campaign", campaign_id)).proposal is None:
            raise ProblemError.not_found("Draft")


@router.get(
    "/{campaign_id}/script-draft/stream",
    response_class=EventSourceResponse,
    openapi_extra=permission_meta("leads:read"),
    summary="Follow Pip's draft of the campaign's script as it is written (server-sent events)",
    description=_DRAFT_STREAM_DESCRIPTION,
)
async def stream_script_draft(
    campaign_id: UUID, principal: Reader, _open: None = Depends(_campaign_draft_open)
) -> AsyncIterator[ServerSentEvent]:
    """NO `Depends(db)`: a stream must not hold a pooled connection while it waits."""
    assert principal.tenant_id is not None
    async for event in script_draft.draft_events(principal.tenant_id, "campaign", campaign_id):
        yield event


@router.post(
    "/{campaign_id}/script-draft/{proposal_id}/keep-live",
    response_model=WorkspaceOut,
    responses={409: {"description": "The draft is not the one ready now"}},
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Keep Pip's written draft as the campaign's script and put it live, as Save does",
)
async def keep_script_draft_live(
    campaign_id: UUID,
    proposal_id: UUID,
    session: Session,
    request: Request,
    principal: Dispatcher,
) -> WorkspaceOut:
    """The script before Pip's draft stays as the switch-back copy (`restore-before-pip`)."""
    return await _save_then_put_live(
        session, request, principal, campaign_id, script=None, proposal_id=proposal_id
    )


@router.post(
    "/{campaign_id}/script-draft/{proposal_id}/cancel",
    response_model=script_draft.DraftCancelOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Cancel Pip's draft while it is written; the campaign stays as it was",
)
async def cancel_script_draft(
    campaign_id: UUID, proposal_id: UUID, session: Session, principal: Dispatcher
) -> script_draft.DraftCancelOut:
    assert principal.tenant_id is not None
    await script_draft.read_draft(session, "campaign", campaign_id)
    cancelled = await script_draft.cancel_draft(
        session,
        tenant_id=principal.tenant_id,
        holder_kind="campaign",
        holder_id=campaign_id,
        proposal_id=proposal_id,
    )
    return script_draft.DraftCancelOut(cancelled=cancelled)


class CampaignSourcesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ids: list[UUID] = Field(max_length=MAX_PICKS)


@router.put(
    "/{campaign_id}/sources",
    response_model=WorkspaceOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Choose the sources from What your agents know that Pip writes the campaign from",
)
async def set_sources(
    campaign_id: UUID,
    payload: CampaignSourcesIn,
    session: Session,
    principal: Dispatcher,
) -> WorkspaceOut:
    assert principal.tenant_id is not None
    await workspace.set_sources(
        session,
        tenant_id=principal.tenant_id,
        campaign_id=campaign_id,
        kb_source_ids=payload.source_ids,
        created_by=principal.user_id,
    )
    return await _workspace_out(session, campaign_id)


class CampaignNoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: Optional: without one the note is named after its first words.
    title: str | None = Field(default=None, max_length=workspace.TITLE_MAX)
    note: str = Field(min_length=1, max_length=workspace.NOTE_MAX)


async def _note_added(
    session: AsyncSession,
    principal: Principal,
    request: Request,
    *,
    campaign_id: UUID,
    title: str | None,
    note: str,
    via: str,
) -> None:
    assert principal.tenant_id is not None
    source_id = await workspace.add_note(
        session,
        tenant_id=principal.tenant_id,
        campaign_id=campaign_id,
        title=title,
        note=note,
        created_by=principal.user_id,
        auto_approve=goes_live_without_review(
            realm=principal.realm, impersonating=principal.impersonating
        ),
    )
    await write_audit(
        session,
        action="kb.submitted",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="kb_source",
        object_id=str(source_id),
        ip=client_request_ip(request),
        summary={"campaign_id": str(campaign_id), "via": via},
    )


@router.post(
    "/{campaign_id}/sources/note",
    response_model=WorkspaceOut,
    status_code=201,
    openapi_extra=permission_meta("kb:write"),
    summary="Write a note into What your agents know and pick it for the campaign",
)
async def add_note(
    campaign_id: UUID,
    payload: CampaignNoteIn,
    session: Session,
    request: Request,
    principal: KbWriter,
) -> WorkspaceOut:
    await _note_added(
        session,
        principal,
        request,
        campaign_id=campaign_id,
        title=payload.title,
        note=payload.note,
        via="campaign_note",
    )
    return await _workspace_out(session, campaign_id)


class CampaignLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=2_000)
    name: str | None = Field(default=None, max_length=workspace.TITLE_MAX)


@router.post(
    "/{campaign_id}/sources/link",
    response_model=WorkspaceOut,
    status_code=201,
    openapi_extra=permission_meta("kb:write"),
    summary="Add a web page to What your agents know and pick it for the campaign",
)
async def add_link(
    campaign_id: UUID,
    payload: CampaignLinkIn,
    session: Session,
    request: Request,
    principal: KbWriter,
) -> WorkspaceOut:
    """The link goes into the client's knowledge exactly as `POST /v1/kb/links` puts it."""
    assert principal.tenant_id is not None
    source_id, upload_id = await workspace.add_link(
        session,
        tenant_id=principal.tenant_id,
        campaign_id=campaign_id,
        url=payload.url,
        name=payload.name,
        created_by=principal.user_id,
        auto_approve=goes_live_without_review(
            realm=principal.realm, impersonating=principal.impersonating
        ),
    )
    await write_audit(
        session,
        action="kb.link_added",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="kb_source",
        object_id=str(source_id),
        ip=client_request_ip(request),
        summary={"upload_id": str(upload_id), "via": "campaign_source"},
    )
    return await _workspace_out(session, campaign_id)


class ScriptAskIn(BaseModel):
    """How the owner wants Pip to write a campaign's or line's script draft (D-1004): a tone
    and what they want changed. Empty for a draft as Pip sees fit."""

    model_config = ConfigDict(extra="forbid")
    tone: Tone | None = None
    #: What the owner wants changed, in their words ("make the opening warmer").
    instruction: str | None = Field(default=None, max_length=INSTRUCTION_MAX)

    @field_validator("instruction", mode="before")
    @classmethod
    def _note_fits(cls, value: object) -> object:
        # Ahead of `max_length`, whose generic sentence would name the field "Instruction";
        # the owner typed it into "Note for Pip".
        if isinstance(value, str) and len(value) > INSTRUCTION_MAX:
            raise ValueError(f"Keep the note for Pip to {INSTRUCTION_MAX:,} characters or fewer.")
        return value

    def ask(self) -> dict[str, str]:
        """The draft record's `ask`, as the writer reads it."""
        ask: dict[str, str] = {}
        if self.tone:
            ask["tone"] = self.tone
        if self.instruction and self.instruction.strip():
            ask["instruction"] = laid_out(self.instruction)
        return ask


def asked_summary(ask: dict[str, str]) -> dict[str, str | bool]:
    """The audit row's account of `ask`: the tone, and only whether an instruction was
    typed, since it is free text."""
    asked: dict[str, str | bool] = {"tone": ask["tone"]} if "tone" in ask else {}
    if "instruction" in ask:
        asked["instructed"] = True
    return asked


class CampaignProposalIn(ScriptAskIn):
    """Empty for the whole script. With `part` and `language`: that one part, in that
    language. `tone` and `instruction` say how either is written (D-1004)."""

    #: The part's name as the script editor shows it ("Quick facts", "Opening line when it calls").
    part: str | None = Field(default=None, min_length=1, max_length=80)
    language: str | None = Field(default=None, min_length=2, max_length=16)
    #: What of the part Pip writes: "examples" writes only a step's example turns, the rest
    #: of the step kept word for word (`workers/script_writer`, `steps` mode).
    want: Literal["examples"] | None = None


def part_focus(payload: CampaignProposalIn | None) -> dict[str, str] | None:
    """The draft record's `focus` for a one-part ask, or None for the whole script. A
    campaign's and an inbound line's part asks share this contract."""
    if payload is None or not (payload.part or payload.language):
        return None
    if not (payload.part and payload.language) or payload.language not in LANGUAGE_LABELS:
        raise ProblemError(
            kind="validation",
            code="script_part_request_invalid",
            title="Choose a part and a language",
            detail="Name the part to rewrite and one of the offered languages.",
        )
    focus = {"part": payload.part, "language": payload.language}
    if payload.want is not None:
        focus["want"] = payload.want
    return focus


@router.post(
    "/{campaign_id}/script/proposal",
    response_model=CampaignProposalOut,
    status_code=202,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Ask Pip to write the campaign's script from its main task and sources",
)
async def request_proposal(
    campaign_id: UUID,
    session: Session,
    request: Request,
    principal: Dispatcher,
    payload: CampaignProposalIn | None = None,
) -> CampaignProposalOut:
    assert principal.tenant_id is not None
    await workspace.read_workspace(session, campaign_id)
    focus = part_focus(payload)
    ask = payload.ask() if payload is not None else {}
    # Writing the script spends the account's dashboard AI allowance, as the agent Script
    # page's Pip does: refused at the ceiling or under view-as, before anything is queued.
    assert_view_as_may(principal, "billing.ai_assist")
    await require_ai_assist(session, tenant_id=principal.tenant_id)
    proposal = await workspace.request_proposal(
        session,
        tenant_id=principal.tenant_id,
        campaign_id=campaign_id,
        requested_by=principal.user_id,
        focus=focus,
        ask=ask or None,
    )
    asked = asked_summary(ask)
    await write_audit(
        session,
        action="campaign.script_requested",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="campaign",
        object_id=str(campaign_id),
        ip=client_request_ip(request),
        summary={"proposal_id": str(proposal.id), **(focus or {}), **asked},
    )
    out = _proposal(proposal)
    assert out is not None
    return out


@router.delete(
    "/{campaign_id}/script/proposal/{proposal_id}",
    status_code=204,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Stop Pip's draft while it is written, or discard it once reviewed",
)
async def clear_proposal(
    campaign_id: UUID,
    proposal_id: UUID,
    session: Session,
    _: Dispatcher,
) -> None:
    await workspace.clear_proposal(session, campaign_id, proposal_id)


class CampaignQuestionOut(_Out):
    id: UUID
    kind: Literal["didnt_know", "put_off", "unanswered", "needed_you"]
    topic: str
    #: What the caller asked and what the agent said, both redacted (hard rule 6).
    question: str | None
    answer: str | None
    times: int
    calls: int
    last_call_id: UUID | None
    last_seen_at: datetime


@router.get(
    "/{campaign_id}/questions",
    response_model=list[CampaignQuestionOut],
    openapi_extra=permission_meta("leads:read"),
    summary="What the agent could not answer on this campaign's calls",
)
async def campaign_questions(
    campaign_id: UUID, session: Session, _: Reader
) -> list[CampaignQuestionOut]:
    await workspace.read_workspace(session, campaign_id)
    return [
        CampaignQuestionOut(
            id=s.id,
            kind=s.kind,
            topic=s.topic,
            question=s.question,
            answer=s.answer,
            times=s.times,
            calls=s.calls,
            last_call_id=s.last_call_id,
            last_seen_at=s.last_seen_at,
        )
        for s in await list_struggles(session, campaign_id=campaign_id)
    ]


class CampaignAnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str = Field(min_length=1, max_length=workspace.TITLE_MAX)
    answer: str = Field(min_length=1, max_length=workspace.NOTE_MAX)


@router.post(
    "/{campaign_id}/questions/answer",
    response_model=WorkspaceOut,
    status_code=201,
    openapi_extra=permission_meta("kb:write"),
    summary="Answer a question the agent could not: a note in What your agents know, picked",
)
async def answer_question(
    campaign_id: UUID,
    payload: CampaignAnswerIn,
    session: Session,
    request: Request,
    principal: KbWriter,
) -> WorkspaceOut:
    """The answer goes into What your agents know, so every agent can give it, and the
    campaign picks it, so the next script Pip writes works it in; the owner updates the
    script to put it on calls."""
    await _note_added(
        session,
        principal,
        request,
        campaign_id=campaign_id,
        title=payload.topic,
        note=payload.answer,
        via="campaign_question",
    )
    return await _workspace_out(session, campaign_id)


# --- What a campaign's calls teach it, its opening test and its test call (D-992) ----------

OPENING_B_MAX: Final = 200
_FORMATTING: Final = re.compile(r"[*#`_~|\[\]<>{}]")


class OpeningBIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: The second opening line to test, or null to stop the test.
    opening_b: str | None = Field(default=None, max_length=OPENING_B_MAX)


@router.put(
    "/{campaign_id}/opening-b",
    status_code=204,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Test a second opening line against the script's own, or stop the test",
)
async def save_opening_b(
    campaign_id: UUID, payload: OpeningBIn, session: Session, principal: Dispatcher
) -> None:
    """Half the people hear this opening, half the script's own. The agent's notices are
    said beside it whenever it does not say them itself (`agents.service.campaign_first_words`),
    and the two together must fit what a call may say first."""
    assert principal.tenant_id is not None
    await workspace.read_workspace(session, campaign_id)
    line = " ".join((payload.opening_b or "").split())
    if line and _FORMATTING.search(line):
        raise ProblemError(
            kind="validation",
            code="opening_b_formatting",
            title="Use plain words in the opening",
            detail="Write the opening as plain spoken words, without symbols.",
        )
    if line:
        await refuse_campaign_opening_over_limit(
            session, tenant_id=principal.tenant_id, campaign_id=campaign_id, opening_line=line
        )
    # A different second opening is a new test: only calls from now count toward it
    # (`learning.opening_results`), so an earlier test's calls under the same per-contact
    # labels are not counted for this one.
    await session.execute(
        text(
            "UPDATE campaigns SET opening_test_started_at = CASE "
            "WHEN CAST(:o AS text) IS NOT NULL AND opening_b IS DISTINCT FROM CAST(:o AS text) "
            "THEN now() ELSE opening_test_started_at END, "
            "opening_b = CAST(:o AS text), updated_at = now() WHERE id = :cid"
        ),
        {"o": line or None, "cid": campaign_id},
    )


# --- What goes wrong on a campaign's or line's calls (founder, 24 Nov 2026) ----------------


class DiagnosisStepOut(_Out):
    step: int
    #: The step's name from the script, never what was said on a call.
    name: str
    reached: int
    not_reached: int
    unclear: int
    #: Calls that got as far as the step before and not this one.
    lost_here: int


class DropOffOut(_Out):
    judged_calls: int
    #: Below this many judged calls the bars are not drawn.
    min_calls: int
    steps: list[DiagnosisStepOut]
    #: The step that loses the most people; null below `min_calls` or with no loss.
    worst_step: int | None


class HolderMistakeOut(_Out):
    kind: str
    label: str
    calls: int
    last_call_id: UUID
    last_seen_at: datetime
    #: `repaired` (the script was repaired of it since), `repairing` (a repair is under
    #: way), `told` (no repair reached it, so our team has it): the call page's words.
    status: diagnose.FixStatus


class EarlyHangUpsOut(_Out):
    answered: int
    early: int
    #: Null below `min_answered` answered calls.
    rate: float | None
    others_answered: int
    #: The account's other campaigns (or other lines) pooled; null below `min_answered`.
    others_rate: float | None
    min_answered: int
    early_seconds: int


class RefusalReasonOut(_Out):
    reason: RefusalReason
    calls: int


class HolderDiagnosisOut(_Out):
    window_days: int
    drop_off: DropOffOut
    mistakes: list[HolderMistakeOut]
    early_hang_ups: EarlyHangUpsOut
    refusal_reasons: list[RefusalReasonOut]


async def holder_diagnosis(session: AsyncSession, holder: Holder) -> HolderDiagnosisOut:
    """The Improve tab's four readings of one campaign's or Inbound line's calls."""
    steps = await diagnose.drop_off(session, holder)
    early = await diagnose.early_hang_ups(session, holder)
    return HolderDiagnosisOut(
        window_days=diagnose.WINDOW_DAYS,
        drop_off=DropOffOut(
            judged_calls=steps.judged_calls,
            min_calls=diagnose.MIN_JUDGED_CALLS,
            steps=[
                DiagnosisStepOut(
                    step=s.step,
                    name=s.name,
                    reached=s.reached,
                    not_reached=s.not_reached,
                    unclear=s.unclear,
                    lost_here=s.lost_here,
                )
                for s in steps.steps
            ],
            worst_step=steps.worst_step,
        ),
        mistakes=[
            HolderMistakeOut(
                kind=m.kind,
                label=m.label,
                calls=m.calls,
                last_call_id=m.last_call_id,
                last_seen_at=m.last_seen_at,
                status=m.status,
            )
            for m in await diagnose.holder_mistakes(session, holder)
        ],
        early_hang_ups=EarlyHangUpsOut(
            answered=early.answered,
            early=early.early,
            rate=None if early.rate is None else round(early.rate, 4),
            others_answered=early.others_answered,
            others_rate=None if early.others_rate is None else round(early.others_rate, 4),
            min_answered=diagnose.MIN_ANSWERED_CALLS,
            early_seconds=diagnose.EARLY_HANG_UP_S,
        ),
        refusal_reasons=[
            RefusalReasonOut(reason=r.reason, calls=r.calls)
            for r in await diagnose.refusal_reasons(session, holder)
        ],
    )


@router.get(
    "/{campaign_id}/diagnosis",
    response_model=HolderDiagnosisOut,
    openapi_extra=permission_meta("leads:read"),
    summary="Where this campaign's calls lose people, its mistakes, and why people said no",
)
async def campaign_diagnosis(campaign_id: UUID, session: Session, _: Reader) -> HolderDiagnosisOut:
    await _campaign_visible(session, campaign_id)
    return await holder_diagnosis(session, Holder("campaign", campaign_id))


class HolderGiveTimeOut(_Out):
    """ "Give callers time" on this campaign or line (`agents/give_callers_time`)."""

    #: The preset is on this holder's calls.
    on: bool
    #: The owner's own choice; null while the script decides.
    owner_choice: bool | None
    #: The script asks the caller to do things on their phone.
    script_asks: bool
    nudge_after_seconds: int
    nudge_count: int
    end_after_silence_seconds: int
    call_cap_s: int


class HolderGiveTimeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool


def holder_give_time_out(state: give_callers_time.HolderGiveTime) -> HolderGiveTimeOut:
    return HolderGiveTimeOut(
        on=state.on,
        owner_choice=state.owner_choice,
        script_asks=state.script_asks,
        nudge_after_seconds=give_callers_time.NUDGE_AFTER_S,
        nudge_count=give_callers_time.NUDGE_COUNT,
        end_after_silence_seconds=give_callers_time.END_AFTER_SILENCE_S,
        call_cap_s=give_callers_time.preset_call_cap_s(),
    )


GIVE_TIME_DESCRIPTION: Final = (
    "On, a quiet caller is asked whether they are still there after "
    f"{give_callers_time.NUDGE_AFTER_S} s, up to {give_callers_time.NUDGE_COUNT} times, and the "
    f"call ends after {give_callers_time.END_AFTER_SILENCE_S} s of silence, so a caller doing "
    "what the agent asked on their phone is not hung up on. It covers the call settings the "
    "agent and account leave at Calevate's default. Until the owner chooses, it is on when the "
    "script asks the caller to act on their phone (`script_asks`); a choice is kept."
)


@router.get(
    "/{campaign_id}/give-callers-time",
    response_model=HolderGiveTimeOut,
    openapi_extra=permission_meta("leads:read"),
    summary="Whether this campaign's calls give a quiet caller time",
    description=GIVE_TIME_DESCRIPTION,
)
async def campaign_give_time(campaign_id: UUID, session: Session, _: Reader) -> HolderGiveTimeOut:
    return holder_give_time_out(
        await give_callers_time.read_holder_give_time(session, Holder("campaign", campaign_id))
    )


@router.put(
    "/{campaign_id}/give-callers-time",
    response_model=HolderGiveTimeOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Switch giving a quiet caller time on or off for this campaign",
    description=GIVE_TIME_DESCRIPTION
    + " A running or paused campaign's calls carry the choice from the next call.",
)
async def set_campaign_give_time(
    campaign_id: UUID,
    payload: HolderGiveTimeIn,
    session: Session,
    request: Request,
    principal: Dispatcher,
) -> HolderGiveTimeOut:
    assert principal.tenant_id is not None
    holder = Holder("campaign", campaign_id)
    async with tenant_session(principal.tenant_id) as own:
        await give_callers_time.read_holder_give_time(own, holder)
        moved = await give_callers_time.set_holder_give_time(own, holder, on=payload.on)
        await write_audit(
            own,
            action="campaign.give_callers_time",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="campaign",
            object_id=str(campaign_id),
            ip=client_request_ip(request),
            summary={"on": payload.on},
        )
    if moved and await workspace.holds_engine_agent(session, campaign_id):
        await put_live_after_save(principal.tenant_id, campaign_id)
    return holder_give_time_out(await give_callers_time.read_holder_give_time(session, holder))


class CampaignTestCallIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    number: str = Field(min_length=8, max_length=20)
    number_is_mine: bool = False


class CampaignTestCallOut(_Out):
    status: Literal["queued", "blocked"]
    blocked_reason: str | None = None
    #: The rule that refused it, so a screen can tell a trial limit from a fault.
    blocked_rule: str | None = None
    call_id: UUID | None = None
    #: The account tests from its own number, but this call rang from our test number because
    #: every calling setup of its own was in use (D-1020).
    shared_fallback: bool = False


@router.post(
    "/{campaign_id}/test-call",
    response_model=CampaignTestCallOut,
    responses=SLOTS_FULL_RESPONSES,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Ring your own phone through the campaign's own engine agent to hear it",
)
async def campaign_test_call(
    campaign_id: UUID,
    payload: CampaignTestCallIn,
    request: Request,
    session: Session,
    principal: Dispatcher,
) -> CampaignTestCallOut:
    """The same gated, capped, idempotent test call as the agent's Try it (`agents/trial_calls`),
    rung through the campaign's own engine agent, published as a test holder first, so it says
    what the campaign says now in its agent's voice and never touches the agent (D-1003)."""
    assert principal.tenant_id is not None
    idem_key = require_idempotency_key(
        request.headers.get("Idempotency-Key"),
        title="A test call needs an Idempotency-Key header",
        detail="Each test call rings a real phone, so every attempt names itself.",
    )
    space = await workspace.read_workspace(session, campaign_id)
    if payload.number_is_mine:
        await attest_own_number(
            principal=principal, number=payload.number, ip=client_request_ip(request)
        )
    result = await place_trial_call(
        session,
        principal=principal,
        agent_id=space.agent_id,
        number=payload.number,
        idempotency_key=idem_key,
        ip=client_request_ip(request),
        own_number_attested=payload.number_is_mine,
        # A campaign that says only what its agent says is heard through the agent itself,
        # while that agent holds an engine agent of its own (D-1019).
        campaign_id=campaign_id if await needs_its_own(session, campaign_id) else None,
    )
    if result.call_id is not None:
        await remember_test_number(session, payload.number)
        # Listed in the Test call section with its recording; once, whatever the retries.
        await session.execute(
            text(
                "UPDATE campaigns SET test_call_ids = array_append(test_call_ids, :call) "
                "WHERE id = :c AND NOT (:call = ANY (test_call_ids))"
            ),
            {"c": campaign_id, "call": result.call_id},
        )
    return CampaignTestCallOut(
        status=result.status,
        blocked_reason=result.blocked_reason,
        blocked_rule=result.blocked_rule,
        call_id=result.call_id,
        shared_fallback=result.shared_fallback,
    )


async def remember_test_number(session: AsyncSession, number: str) -> None:
    """The number a test call rang joins the account's saved test numbers, so the next test
    on a campaign or an inbound line offers it."""
    phone = normalize_phone(number)
    if phone is None:
        return
    await session.execute(
        text(
            "UPDATE organizations SET test_numbers = array_append(test_numbers, :n), "
            "updated_at = now() WHERE NOT (:n = ANY (test_numbers)) "
            "AND cardinality(test_numbers) < :cap"
        ),
        {"n": phone, "cap": MAX_TEST_NUMBERS},
    )


async def saved_test_numbers(session: AsyncSession) -> list[str]:
    """The account's saved test numbers. RLS scopes the read to the caller's account."""
    row = (await session.execute(text("SELECT test_numbers FROM organizations"))).first()
    return list(row[0]) if row is not None else []


async def _campaign_visible(session: AsyncSession, campaign_id: UUID) -> None:
    """For reads an archived campaign still shows (its test calls, the saved numbers), where
    `read_workspace` refuses an archived one."""
    found = await session.execute(text("SELECT 1 FROM campaigns WHERE id = :c"), {"c": campaign_id})
    if found.first() is None:
        raise ProblemError.not_found("Campaign")


#: Enough for a team's phones; a longer list is a call list, which is what campaigns are for.
MAX_TEST_NUMBERS = 10


class TestNumbersIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    numbers: list[str] = Field(max_length=MAX_TEST_NUMBERS)


class TestNumbersOut(_Out):
    numbers: list[str]


@router.get(
    "/{campaign_id}/test-numbers",
    response_model=TestNumbersOut,
    openapi_extra=permission_meta("leads:read"),
    summary="The account's saved test numbers, offered under this campaign's Test call",
)
async def campaign_test_numbers(campaign_id: UUID, session: Session, _: Reader) -> TestNumbersOut:
    await _campaign_visible(session, campaign_id)
    return TestNumbersOut(numbers=await saved_test_numbers(session))


@router.put(
    "/{campaign_id}/test-numbers",
    response_model=TestNumbersOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Replace the account's saved test numbers",
)
async def save_campaign_test_numbers(
    campaign_id: UUID, payload: TestNumbersIn, session: Session, _: Dispatcher
) -> TestNumbersOut:
    await workspace.read_workspace(session, campaign_id)
    numbers: list[str] = []
    for raw in payload.numbers:
        phone = normalize_phone(raw)
        if phone is None:
            raise ProblemError(
                kind="validation",
                code="test_number_invalid",
                title="That is not a phone number we can ring",
                detail="Use a 10-digit Indian mobile, or a number starting with +.",
            )
        if phone not in numbers:
            numbers.append(phone)
    row = (
        await session.execute(
            text(
                "UPDATE organizations SET test_numbers = :n, updated_at = now() "
                "RETURNING test_numbers"
            ),
            {"n": numbers},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Business")
    return TestNumbersOut(numbers=list(row[0]))


#: Test calls listed under a campaign's or a line's Test call, newest first; older ones
#: stay in the call logs.
TEST_CALLS_SHOWN: Final = 20


class CampaignTestCallItem(_Out):
    call_id: UUID
    placed_at: datetime
    status: str
    duration_s: int | None
    #: A recording of our own exists; it is played through `/v1/calls/{id}/recording`.
    has_recording: bool
    #: Still on the line, and on an engine that lets us end it; without this the owner hangs
    #: up on their own phone.
    can_end: bool


#: A test call still on the line, by our call row's status.
_LIVE_CALL_STATUSES: Final = ("queued", "ringing", "in_progress")


#: Our side of a listed call (alias `k`): its caller id going out, the number rung coming in.
_OUR_SIDE_SQL: Final = "CASE WHEN k.direction = 'inbound' THEN k.to_e164 ELSE k.from_e164 END"

#: The two columns a test-call listing selects after the call's handle: the carrier recorded for
#: our side when it is a number of the client's on our own carrier account (one recorded as
#: brought rather than rented from the voice platform; NULL for none, and a live `e164` is one
#: row, `uq_phone_numbers_e164_live`), and our side when it is one of the platform lines
#: (`:platform_lines`, their digits), which no client records. Bind `:platform_lines` with
#: `platform_line_digits`.
OWN_LINE_SQL: Final = (
    "(SELECT n.provider FROM phone_numbers n WHERE n.released_at IS NULL AND NOT n.engine_owned "
    f"AND n.e164 = {_OUR_SIDE_SQL}), "
    f"CASE WHEN regexp_replace({_OUR_SIDE_SQL}, '[^0-9]', '', 'g') "
    f"= ANY(CAST(:platform_lines AS text[])) THEN {_OUR_SIDE_SQL} END"
)


async def platform_line_digits(session: AsyncSession) -> list[str]:
    return sorted(await platform_lines(session))


def test_call_item(row: Any) -> CampaignTestCallItem:
    """One listed test call, from (id, placed at, status, seconds, has recording, handle, the
    carrier of our own line it rang on)."""
    status = str(row[2])
    return CampaignTestCallItem(
        call_id=row[0],
        placed_at=row[1],
        status=status,
        duration_s=row[3],
        has_recording=bool(row[4]),
        can_end=can_end(
            engine_for(str(row[5])), live=status in _LIVE_CALL_STATUSES, own_line=row[6]
        ),
    )


async def test_call_items(rows: Iterable[Any]) -> list[CampaignTestCallItem]:
    """The listed test calls, from rows ending in `OWN_LINE_SQL`'s two columns.

    A call rung from the shared trial number is on our own line when the platform line is on
    our own carrier account, which only the engine holding it knows: it is asked once per
    listing, and only for a live call on an engine that ends calls on some lines alone.
    """
    on_own_account: dict[tuple[str, str], str | None] = {}
    items: list[CampaignTestCallItem] = []
    for row in rows:
        own_line: str | None = row[6]
        line = row[7]
        if own_line is None and line is not None and str(row[2]) in _LIVE_CALL_STATUSES:
            engine = engine_for(str(row[5]))
            if engine is not None and isinstance(engine, EndsSomeCalls):
                key = (engine.name, digits(str(line)))
                if key not in on_own_account:
                    on_own_account[key] = await _platform_line_carrier(engine, str(line))
                own_line = on_own_account[key]
        items.append(test_call_item((*row[:6], own_line)))
    return items


async def _platform_line_carrier(engine: VoiceEngine, e164: str) -> str | None:
    """The carrier of a platform line the engine lists as on our own carrier account. Only an
    explicit "not rented from the engine" counts: a number the engine does not describe, or a
    list it does not answer, leaves the End control off."""
    try:
        held = await engine.list_engine_numbers()
    except Exception as exc:
        log.warning("platform_line_account_unread", extra={"error": exc.__class__.__name__})
        return None
    return next(
        (
            number.provider
            for number in held
            if digits(number.e164) == digits(e164) and number.engine_owned is False
        ),
        None,
    )


@router.get(
    "/{campaign_id}/test-calls",
    response_model=list[CampaignTestCallItem],
    openapi_extra=permission_meta("leads:read"),
    summary="The test calls this campaign placed, newest first",
)
async def campaign_test_calls(
    campaign_id: UUID, session: Session, _: Reader
) -> list[CampaignTestCallItem]:
    await _campaign_visible(session, campaign_id)
    rows = await session.execute(
        text(
            "SELECT k.id, k.created_at, k.status, k.duration_s, k.recording_url IS NOT NULL, "
            f"k.engine_call_id, {OWN_LINE_SQL} "
            "FROM campaigns c JOIN calls k ON k.id = ANY (c.test_call_ids) "
            "WHERE c.id = :c ORDER BY k.created_at DESC, k.id DESC LIMIT :n"
        ),
        {
            "c": campaign_id,
            "n": TEST_CALLS_SHOWN,
            "platform_lines": await platform_line_digits(session),
        },
    )
    return await test_call_items(rows)


@router.delete(
    "/{campaign_id}/test-calls/{call_id}",
    status_code=204,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Take a test call off this campaign's list; the call stays in the call logs",
)
async def remove_campaign_test_call(
    campaign_id: UUID, call_id: UUID, session: Session, _: Dispatcher
) -> None:
    await workspace.read_workspace(session, campaign_id)
    await session.execute(
        text(
            "UPDATE campaigns SET test_call_ids = array_remove(test_call_ids, :call) WHERE id = :c"
        ),
        {"c": campaign_id, "call": call_id},
    )


@router.post(
    "/{campaign_id}/test-calls/{call_id}/end",
    status_code=204,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="End one of this campaign's test calls that is still ringing or connected",
    description=(
        "Only a call on this campaign's own test-call list, which rings the owner's phone. "
        "A call already over is a no-op. `call_not_endable` when the call's engine or line "
        "cannot end it, `call_not_endable_yet` when it cannot be ended until it connects."
    ),
)
async def end_campaign_test_call(
    campaign_id: UUID,
    call_id: UUID,
    session: Session,
    request: Request,
    principal: Dispatcher,
) -> None:
    assert principal.tenant_id is not None
    await _campaign_visible(session, campaign_id)
    row = (
        await session.execute(
            text(
                "SELECT k.engine_call_id, k.status FROM campaigns c "
                "JOIN calls k ON k.id = :call AND k.id = ANY (c.test_call_ids) WHERE c.id = :c"
            ),
            {"c": campaign_id, "call": call_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Test call")
    if str(row[1]) not in _LIVE_CALL_STATUSES:
        return
    engine = engine_for(str(row[0]))
    if engine is None or not isinstance(engine, HangsUpCalls):
        raise ProblemError.business_rule(
            "call_not_endable", "This call can't be ended from here. Hang up on your phone."
        )
    await engine.hang_up_call(str(row[0]))
    await write_audit(
        session,
        action="campaign.test_call_ended",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="call",
        object_id=str(call_id),
        ip=client_request_ip(request),
        summary={"campaign_id": str(campaign_id)},
    )


@router.post(
    "/{campaign_id}/sources/upload",
    response_model=WorkspaceOut,
    status_code=201,
    openapi_extra=permission_meta("kb:write"),
    summary="Upload a file into What your agents know and pick it; a copy there is reused",
)
async def upload_source(
    campaign_id: UUID,
    session: Session,
    request: Request,
    file: Annotated[UploadFile, File()],
    principal: KbWriter,
) -> WorkspaceOut:
    """The file goes into the client's knowledge exactly as `POST /v1/kb/uploads` puts it,
    unless these exact bytes are already live there: then that upload is attached instead of
    being refused as a duplicate, because the campaign only needs to pick it."""
    assert principal.tenant_id is not None
    await workspace.read_workspace(session, campaign_id)
    data = await read_bounded_upload(file, kb_uploads.MAX_UPLOAD_BYTES)
    upload_id = await kb_uploads.live_duplicate_of(
        session, tenant_id=principal.tenant_id, data=data
    )
    if upload_id is None:
        made = await kb_uploads.create_upload(
            session,
            tenant_id=principal.tenant_id,
            name=None,
            filename=file.filename or "document",
            content_type=file.content_type,
            data=data,
            submitted_by=principal.user_id,
            auto_approve=goes_live_without_review(
                realm=principal.realm, impersonating=principal.impersonating
            ),
        )
        upload_id = UUID(str(made["id"]))
        await write_audit(
            session,
            action="kb.uploaded",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="kb_source",
            object_id=str(made["source_id"]),
            ip=client_request_ip(request),
            summary={"upload_id": str(upload_id), "via": "campaign_source"},
        )
    source_id = (
        await session.execute(
            text("SELECT source_id FROM kb_uploads WHERE id = :u"), {"u": upload_id}
        )
    ).scalar_one()
    await workspace.pick_source(
        session,
        tenant_id=principal.tenant_id,
        campaign_id=campaign_id,
        kb_source_id=source_id,
        created_by=principal.user_id,
    )
    return await _workspace_out(session, campaign_id)


# --- The campaign's own script language over its agent's (D-994, D-1027) ---------------------


class CampaignSettingsValues(BaseModel):
    """Each value null when not set: on `defaults`, the platform's; on `overrides`, the agent's."""

    model_config = ConfigDict(extra="forbid")
    language_primary: str | None = None
    #: The other languages the agent switches to when a caller speaks one; the script is
    #: written in `language_primary` and followed in each (founder, 16 Nov 2026).
    languages_extra: list[str] | None = None


class ExampleLimitsOut(_Out):
    """How much a step's examples hold (`script_plan.EXAMPLE_LIMITS`), for the editor: at
    least `turns_min` ordinary turns per language are written, at most `turns_max` kept,
    each line at most `line_max` characters."""

    turns_min: int
    turns_max: int
    line_max: int


def example_limits_out() -> ExampleLimitsOut:
    return ExampleLimitsOut(
        turns_min=EXAMPLE_LIMITS.turns_min,
        turns_max=EXAMPLE_LIMITS.turns_max,
        line_max=EXAMPLE_LIMITS.line_max,
    )


class CampaignSettingsOut(_Out):
    agent_id: UUID
    agent_name: str
    #: The agent's own settings, as its calls get them without this campaign.
    defaults: CampaignSettingsValues
    #: What this campaign sets instead; a null key follows the agent.
    overrides: CampaignSettingsValues
    #: The campaign has its own engine agent now (running or paused), so a save
    #: reaches its calls at once; otherwise at its next Start or test call.
    applied_now: bool
    #: The languages this account may choose, in picker order.
    offered_languages: list[str]
    #: How much a step's examples hold, for the script editor.
    example_limits: ExampleLimitsOut


async def _settings_out(session: AsyncSession, campaign_id: UUID) -> CampaignSettingsOut:
    space = await workspace.read_workspace(session, campaign_id)
    agent = (
        await session.execute(
            text("SELECT name, language_primary, languages_extra FROM agents WHERE id = :a"),
            {"a": space.agent_id},
        )
    ).one()
    raw = (
        await session.execute(
            text(
                "SELECT settings_overrides, engine_agent_ref IS NOT NULL "
                "AND status = ANY(:holding) FROM campaigns WHERE id = :c"
            ),
            {"c": campaign_id, "holding": list(CAMPAIGN_HOLDING_STATUSES)},
        )
    ).one()
    return CampaignSettingsOut(
        agent_id=space.agent_id,
        agent_name=str(agent.name),
        defaults=CampaignSettingsValues(
            language_primary=str(agent.language_primary),
            languages_extra=list(agent.languages_extra or []),
        ),
        overrides=CampaignSettingsValues(**campaign_settings_rules.language_overrides(raw[0])),
        applied_now=bool(raw[1]),
        offered_languages=list(client_language_tags()),
        example_limits=example_limits_out(),
    )


@router.get(
    "/{campaign_id}/settings",
    response_model=CampaignSettingsOut,
    openapi_extra=permission_meta("leads:read"),
    summary="The agent's languages and the script language this campaign sets over them",
)
async def campaign_settings(campaign_id: UUID, session: Session, _: Reader) -> CampaignSettingsOut:
    return await _settings_out(session, campaign_id)


@router.put(
    "/{campaign_id}/settings",
    response_model=CampaignSettingsOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Set this campaign's script language over its agent's; null follows the agent",
)
async def save_campaign_settings(
    campaign_id: UUID, payload: CampaignSettingsValues, session: Session, principal: Dispatcher
) -> CampaignSettingsOut:
    """Stored, then, when the campaign has its own engine agent, put live on it at once through
    the same publish Start uses; otherwise they reach its calls at the next Start or test
    call. The agent's own settings are never changed (D-1003)."""
    assert principal.tenant_id is not None
    cleaned = campaign_settings_rules.clean_overrides(payload.model_dump(exclude_none=True))
    await workspace.read_workspace(session, campaign_id)
    # Its own transaction, committed before the publish below reads it in another session;
    # committing the request's session instead would drop its tenant setting mid-request.
    async with tenant_session(principal.tenant_id) as own:
        await own.execute(
            text(
                "UPDATE campaigns SET settings_overrides = CAST(:o AS jsonb), updated_at = now() "
                "WHERE id = :c AND archived_at IS NULL"
            ),
            {"o": json.dumps(cleaned) if cleaned else None, "c": campaign_id},
        )
    out = await _settings_out(session, campaign_id)
    if out.applied_now:
        await put_live_after_save(principal.tenant_id, campaign_id)
    return out


# --- What it notes ----------------------------------------------------------------------------


class JobNotesIn(BaseModel):
    """A campaign's or an inbound line's whole "What it notes" list (D-1028)."""

    model_config = ConfigDict(extra="forbid")
    fields: list[ExtractionField] = Field(max_length=MAX_EXTRACTION_FIELDS)
    #: The `digest` of the list the editor was showing. Sent, a save over a list changed since
    #: is refused rather than dropping the other change, because the body is the whole list.
    expected_digest: str | None = Field(default=None, max_length=64)


class JobNotesOut(_Out):
    agent_id: UUID
    agent_name: str
    #: The job's list, in order.
    fields: list[ExtractionField]
    #: The details every call notes whatever the list (name, number, summary...).
    core_fields: list[ExtractionField]
    digest: str
    #: The job's own engine agent holds its script now, so a save reaches its calls at once.
    applied_now: bool


async def job_notes_out(
    session: AsyncSession, kind: campaign_notes.JobKind, job_id: UUID, *, applied_now: bool
) -> JobNotesOut:
    held = await campaign_notes.read_notes(session, kind, job_id)
    return JobNotesOut(
        agent_id=held.agent_id,
        agent_name=held.agent_name,
        fields=list(held.fields),
        core_fields=core_fields(await core_labels(session)),
        digest=held.digest,
        applied_now=applied_now,
    )


async def _notes_out(session: AsyncSession, campaign_id: UUID) -> JobNotesOut:
    live = (
        await session.execute(
            text(
                "SELECT engine_agent_ref IS NOT NULL AND status = ANY(:holding) "
                "FROM campaigns WHERE id = :c"
            ),
            {"c": campaign_id, "holding": list(CAMPAIGN_HOLDING_STATUSES)},
        )
    ).scalar()
    return await job_notes_out(session, "campaign", campaign_id, applied_now=bool(live))


@router.get(
    "/{campaign_id}/notes",
    response_model=JobNotesOut,
    openapi_extra=permission_meta("leads:read"),
    summary="What this campaign's calls note",
)
async def campaign_notes_read(campaign_id: UUID, session: Session, _: Reader) -> JobNotesOut:
    return await _notes_out(session, campaign_id)


@router.put(
    "/{campaign_id}/notes",
    response_model=JobNotesOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Set what this campaign's calls note",
)
async def campaign_notes_save(
    campaign_id: UUID,
    payload: JobNotesIn,
    session: Session,
    request: Request,
    principal: Dispatcher,
) -> JobNotesOut:
    """Stored in its own transaction, then, when the campaign has its own engine agent, put
    live on it so its calls ask for the new details (D-1003); otherwise they reach its calls
    at the next Start or test call."""
    assert principal.tenant_id is not None
    async with tenant_session(principal.tenant_id) as own:
        changed = await campaign_notes.save_notes(
            own, "campaign", campaign_id, payload.fields, expected_digest=payload.expected_digest
        )
        if changed:
            await write_audit(
                own,
                action="campaign.notes_saved",
                actor=principal,
                tenant_id=principal.tenant_id,
                object_type="campaign",
                object_id=str(campaign_id),
                ip=client_request_ip(request),
                # The keys, never a value: who changed which details is what is audited.
                summary={"fields": [field.key for field in payload.fields]},
            )
    out = await _notes_out(session, campaign_id)
    # Unchanged too, as the script and settings saves do: an unchanged save is the Save again
    # that `put_live_after_save`'s refusal asks for, the list already stored.
    if out.applied_now:
        await put_live_after_save(principal.tenant_id, campaign_id)
    return out


# --- A contact list from an Excel sheet --------------------------------------------------------

#: The contact file limit the screen already holds a CSV to (`ContactEditor.MAX_FILE_BYTES`).
CONTACT_SHEET_MAX_BYTES: Final = 4 * 1024 * 1024
CONTACT_SHEET_MAX_ROWS: Final = 20_000


class ContactSheetOut(_Out):
    #: The first sheet as CSV text, for the screen's own CSV checks (numbers, duplicates).
    csv: str
    rows: int


def _cell(value: object) -> str:
    """A cell as text. A phone number typed into Excel is often stored as a number
    (9876543210.0); it is written back without the decimal so it reads as the number."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


@router.post(
    "/contacts/from-excel",
    response_model=ContactSheetOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Read the first sheet of an Excel file (.xlsx) as CSV text for a contact list",
)
async def contacts_from_excel(
    file: Annotated[UploadFile, File()], principal: Dispatcher
) -> ContactSheetOut:
    """Nothing is stored: the screen checks the rows as it checks a CSV and adds them to the
    draft the same way, so one set of rules (numbers, duplicates, consent) covers both."""
    del principal
    data = await read_bounded_upload(file, CONTACT_SHEET_MAX_BYTES)
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ProblemError(
            kind="validation",
            code="contact_sheet_unreadable",
            title="That file could not be read",
            detail="It is not an Excel workbook (.xlsx). Save it as .xlsx or CSV and try again.",
        ) from exc
    out = io.StringIO()
    writer = csv.writer(out)
    rows = 0
    try:
        sheet = book.worksheets[0] if book.worksheets else None
        if sheet is not None:
            for row in sheet.iter_rows(values_only=True):
                cells = [_cell(v) for v in row]
                if not any(cells):
                    continue
                if rows >= CONTACT_SHEET_MAX_ROWS:
                    raise ProblemError(
                        kind="validation",
                        code="contact_sheet_too_long",
                        title="That sheet is too long",
                        detail=f"Keep a list to {CONTACT_SHEET_MAX_ROWS:,} rows; split the rest.",
                    )
                writer.writerow(cells)
                rows += 1
    finally:
        book.close()
    return ContactSheetOut(csv=out.getvalue(), rows=rows)
