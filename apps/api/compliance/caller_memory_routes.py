"""Client-realm endpoints for "What your agents remember" on Data rights (W7.3).

The list is read from OUR calls (`caller_memory.remembered_callers`). "Forget this caller"
files the ordinary DPDP erasure for that person (`deletion.request_erasure`). On our own keys
that is the whole memory, because an agent is told only what our calls hold (D-1098).
ThinnestAI holds its own (D-973) with no documented per-contact list or delete (Q6): the
erasure asks it to delete the contact in the client's own workspace, and whether that clears
its memory of past conversations is not known, so `engine_memory_cleared` is false there
rather than letting the screen imply it.

Forget is keyed by a call id, never a number: the caller's number never leaves the server
on this surface, in a URL, a body or a log (hard rule 6).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from calevate_shared.extraction import OutcomeTag
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance import deletion
from apps.api.compliance.audit import write_audit
from apps.api.compliance.caller_memory import (
    REMEMBERED_CALLERS_LIMIT,
    caller_of_call,
    remembered_callers,
)
from apps.api.core.auth import assert_view_as_may, client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import Strict
from apps.api.core.settings import get_settings
from apps.api.engine.hosted_platform import hosted_agent_limits

router = APIRouter(prefix="/v1/compliance/remembered-callers", tags=["compliance"])

Session = Annotated[AsyncSession, Depends(db)]
Reader = Annotated[Principal, Depends(requires("calls:read", realm="client"))]
# Erasure's own permission (`deletion_routes.ErasureRequester`): forgetting a caller files
# the same irreversible erasure.
Forgetter = Annotated[Principal, Depends(requires("org:manage", realm="client"))]


class RememberedCallerOut(Strict):
    call_id: UUID
    #: The caller's number, last four digits only.
    last4: str
    lead_name: str | None
    agent_name: str
    calls: int
    last_call_at: datetime
    last_outcome: OutcomeTag | None


class RememberedCallersOut(Strict):
    #: Is any agent remembering callers now? False: every call starts fresh.
    memory_on: bool
    callers: list[RememberedCallerOut]
    #: More than `limit` callers: the newest are listed.
    more: bool
    limit: int
    #: Does Forget clear everything an agent remembers of the person? False where the voice
    #: platform keeps a memory we cannot clear.
    engine_memory_clearable: bool


class ForgetCallerOut(Strict):
    request_id: UUID
    status: str
    already_open: bool
    #: As `RememberedCallersOut.engine_memory_clearable`, once the erasure has run.
    engine_memory_cleared: bool


def _memory_is_our_calls() -> bool:
    return hosted_agent_limits(get_settings().engine).recalls_our_calls


@router.get(
    "",
    response_model=RememberedCallersOut,
    openapi_extra=permission_meta("calls:read"),
    summary="The callers this account's agents may remember, newest first",
    description=(
        "One row per caller and agent, for agents whose caller memory is on, from this "
        "account's own calls. Numbers are shown as their last four digits."
    ),
)
async def list_remembered_callers(session: Session, principal: Reader) -> RememberedCallersOut:
    found = await remembered_callers(session)
    return RememberedCallersOut(
        memory_on=found.memory_on,
        callers=[
            RememberedCallerOut(
                call_id=c.call_id,
                last4=c.last4,
                lead_name=c.lead_name,
                agent_name=c.agent_name,
                calls=c.calls,
                last_call_at=c.last_call_at,
                last_outcome=c.last_outcome,
            )
            for c in found.callers
        ],
        more=found.more,
        limit=REMEMBERED_CALLERS_LIMIT,
        engine_memory_clearable=_memory_is_our_calls(),
    )


@router.post(
    "/{call_id}/forget",
    response_model=ForgetCallerOut,
    status_code=201,
    openapi_extra=permission_meta("org:manage"),
    summary="Forget one caller: file a DPDP erasure for the person on this call",
    description=(
        "Files the same erasure as Data rights for the other party of this call, by the "
        "call's id so no number is sent. It erases this account's records of the person "
        "and asks the voice platform to delete the contact; `engine_memory_cleared` is "
        "false where the platform keeps a memory of past conversations we cannot clear."
    ),
)
async def forget_caller(
    call_id: UUID,
    session: Session,
    request: Request,
    response: Response,
    principal: Forgetter,
) -> ForgetCallerOut:
    assert principal.tenant_id is not None
    # The lock `deletion_routes.request_erasure` takes, for its reason: an operator viewing
    # the account must not destroy a client's records about a third party.
    assert_view_as_may(principal, "compliance.erasure_request")
    phone = await caller_of_call(session, call_id=call_id)
    if phone is None:
        raise ProblemError.not_found("Caller")
    await deletion.refuse_own_business_number(
        session,
        principal=principal,
        phone_e164=phone,
        ip=client_request_ip(request),
        via="remembered_callers",
    )
    record = await deletion.request_erasure(
        session, tenant_id=principal.tenant_id, phone_e164=phone
    )
    await write_audit(
        session,
        action="dpdp.deletion_requested",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="data_subject",
        object_id=record.subject_ref,
        ip=client_request_ip(request),
        summary={
            "request_id": str(record.id),
            "already_open": record.already_open,
            "scope": deletion.DELETION_SCOPE,
            "via": "remembered_callers",
        },
    )
    if record.already_open:
        response.status_code = 200
    return ForgetCallerOut(
        request_id=record.id,
        status=record.status,
        already_open=record.already_open,
        engine_memory_cleared=_memory_is_our_calls(),
    )
