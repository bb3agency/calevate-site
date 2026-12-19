"""The client's free-trial panel and its test calls (D-697).

`GET /v1/trial` is what the dashboard's Trial panel reads: days and minutes left, today's
test calls against the cap, and whether a test call can be placed now and, if not, why.
`POST /v1/trial/calls` places one test call (`agents/trial_calls.place_trial_call`).
`GET /v1/trial/calls` lists today's test calls and `GET /v1/trial/calls/{call_id}` follows
one while it runs (`agents/test_call_reads`, D-885). `GET /v1/trial/rings-from` names the
account's own number a test call would ring from, for the panels to say before the call
(D-1020). `POST /v1/trial/get-ready` starts the call service for a call about to be made.

No cost and no vendor name. The one number of ours is the shared trial number a placed
call rings from (D-885: the owner asked where the call came from); the person rung is
never echoed back.
"""

from __future__ import annotations

import time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.paid_test_calls import rings_from
from apps.api.agents.test_call_reads import TestCallOut, read_test_call, recent_test_calls
from apps.api.agents.trial_calls import (
    attest_own_number,
    number_attested_before,
    place_trial_call,
)
from apps.api.agents.trial_panel import TrialPanelOut
from apps.api.agents.trial_panel import read_trial_panel as build_trial_panel
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.logging import get_logger
from apps.api.core.queue import enqueue, job_id_for
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import Strict
from apps.api.core.settings import get_settings
from apps.api.engine.loop_wake import AWAKE_FOR_S
from apps.api.reliability.service import require_idempotency_key

log = get_logger(__name__)

router = APIRouter(prefix="/v1/trial", tags=["billing"])

Session = Annotated[AsyncSession, Depends(db)]
TrialReader = Annotated[Principal, Depends(requires("org:read"))]
TrialCaller = Annotated[Principal, Depends(requires("leads:dispatch"))]
CallReader = Annotated[Principal, Depends(requires("calls:read"))]


class TrialCallIn(Strict):
    agent_id: UUID
    #: The number to ring, as the client typed it: an Indian number only.
    number: str = Field(min_length=8, max_length=20)
    #: The caller ticked "this number is mine" (D-855). Recorded in the audit log by keyed
    #: reference, never the number itself.
    number_is_mine: bool = False
    #: The agent page's "Just the business": the agent with the company training and
    #: knowledge and no job's script, rung from the shared trial number
    #: (`agents/business_only`).
    business: bool = False


class TrialCallOut(Strict):
    status: Literal["queued", "blocked"]
    call_handle: str | None = None
    blocked_reason: str | None = None
    blocked_rule: str | None = None
    #: Our id for the placed call (`GET /v1/trial/calls/{call_id}`); null when blocked.
    call_id: UUID | None = None
    #: The shared trial number the call rings from, E.164; null when the account's own line
    #: places it, whose number the engine picks.
    caller_number: str | None = None


@router.get(
    "",
    response_model=TrialPanelOut,
    openapi_extra=permission_meta("org:read"),
    summary="This account's free trial: days and minutes left, and today's test calls",
)
async def read_trial_panel(session: Session, principal: TrialReader) -> TrialPanelOut:
    assert principal.tenant_id is not None
    return await build_trial_panel(session, tenant_id=principal.tenant_id)


class RingsFromOut(Strict):
    #: The account's own number a test call would ring from, E.164; null when it rings from
    #: our test number (a free trial, or a paid account with no number yet, D-1020).
    own_number: str | None = None
    #: Why a test call cannot ring right now (no shared test number is set), with what the
    #: owner can do; null when it can.
    unavailable: str | None = None


@router.get(
    "/rings-from",
    response_model=RingsFromOut,
    openapi_extra=permission_meta("org:read"),
    summary="Which number a test call of this agent, line or campaign would ring from",
)
async def read_rings_from(
    session: Session,
    principal: TrialReader,
    agent_id: UUID,
    line_id: UUID | None = None,
    campaign_id: UUID | None = None,
) -> RingsFromOut:
    assert principal.tenant_id is not None
    found = await rings_from(
        session,
        tenant_id=principal.tenant_id,
        agent_id=agent_id,
        line_id=line_id,
        campaign_id=campaign_id,
    )
    return RingsFromOut(own_number=found.own_number, unavailable=found.unavailable)


#: `workers/loop_wake.wake_call_loop`. A literal for `scripts/check_job_wiring`.
WAKE_JOB = "wake_call_loop"


class GetReadyOut(Strict):
    #: The call service was asked to start, if it was resting.
    asked: bool


@router.post(
    "/get-ready",
    response_model=GetReadyOut,
    status_code=202,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Start the call service for a test call about to be placed",
    description="Sent when a full number has been typed. Rings nobody; costs the account nothing.",
)
async def get_ready_for_a_test_call(_: TrialCaller) -> GetReadyOut:
    cfg = get_settings()
    if cfg.engine != "pipecat" or cfg.voice_worker_runs_on != "pipecat_cloud":
        return GetReadyOut(asked=False)
    # One for everybody who asks while the copy it wakes is still there.
    window = str(int(time.time()) // AWAKE_FOR_S)
    try:
        queued = await enqueue(WAKE_JOB, {}, job_id=job_id_for(WAKE_JOB, window))
    except (RedisError, OSError) as exc:
        # The dial wakes it itself.
        log.warning("call_loop_wake_unqueued", extra={"error": type(exc).__name__})
        return GetReadyOut(asked=False)
    return GetReadyOut(asked=queued is not None)


@router.post(
    "/calls",
    response_model=TrialCallOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Place one free-trial test call to an Indian number — gated, idempotent",
)
async def create_trial_call(
    payload: TrialCallIn,
    request: Request,
    session: Session,
    principal: TrialCaller,
) -> TrialCallOut:
    assert principal.tenant_id is not None
    # A test call rings a real phone, so a repeat of one attempt must be answered, not
    # dialled again: the key is required, as on the lead call route.
    idem_key = require_idempotency_key(
        request.headers.get("Idempotency-Key"),
        title="A test call needs an Idempotency-Key header",
        detail="Each test call rings a real phone, so every attempt names itself.",
    )
    if payload.number_is_mine:
        await attest_own_number(
            principal=principal, number=payload.number, ip=client_request_ip(request)
        )
    result = await place_trial_call(
        session,
        principal=principal,
        agent_id=payload.agent_id,
        number=payload.number,
        idempotency_key=idem_key,
        ip=client_request_ip(request),
        own_number_attested=payload.number_is_mine,
        business=payload.business,
    )
    return TrialCallOut(
        status=result.status,
        call_handle=result.call_handle,
        blocked_reason=result.blocked_reason,
        blocked_rule=result.blocked_rule,
        call_id=result.call_id,
        caller_number=result.caller_number,
    )


class OwnNumberIn(Strict):
    #: The number as typed. In the body rather than the query string, so it never reaches an
    #: access log (hard rule 6).
    number: str = Field(min_length=8, max_length=20)


class OwnNumberOut(Strict):
    #: Someone at this account already ticked "this number is my own" for it.
    attested: bool


@router.post(
    "/own-number",
    response_model=OwnNumberOut,
    openapi_extra=permission_meta("org:read"),
    summary="Whether this account already said a number is its own, so the tick starts ticked",
)
async def read_own_number(
    payload: OwnNumberIn, session: Session, principal: TrialReader
) -> OwnNumberOut:
    """A read sent as a POST for the reason the body gives. Answers only for this account's
    own attestations, by keyed reference; a number it cannot read is simply not attested."""
    assert principal.tenant_id is not None
    return OwnNumberOut(
        attested=await number_attested_before(
            session, tenant_id=principal.tenant_id, number=payload.number
        )
    )


@router.get(
    "/calls",
    response_model=list[TestCallOut],
    openapi_extra=permission_meta("calls:read"),
    summary="Today's test calls, newest first, at most three",
)
async def list_test_calls(session: Session, principal: CallReader) -> list[TestCallOut]:
    assert principal.tenant_id is not None
    return await recent_test_calls(session, tenant_id=principal.tenant_id)


@router.get(
    "/calls/{call_id}",
    response_model=TestCallOut,
    openapi_extra=permission_meta("calls:read"),
    summary="One test call's status, asked of the voice platform while it runs",
)
async def get_test_call(call_id: UUID, session: Session, principal: CallReader) -> TestCallOut:
    assert principal.tenant_id is not None
    return await read_test_call(session, tenant_id=principal.tenant_id, call_id=call_id)


__all__ = ["router"]
