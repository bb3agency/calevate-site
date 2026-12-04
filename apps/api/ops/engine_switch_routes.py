"""The operator's engine switch: `/v1/ops/engine-switch` (D-1097, `ops/engine_switch`).

Every write is step-up confirmed and audited. Choosing an engine writes the `engine` setting
through the same conditional, audited store every other console setting uses, and opens the run
that moves the agents in the same transaction, so a switch can never be selected without its
walk. The config screen refuses to save `engine` itself and sends the operator here.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from calevate_shared.config import EngineName
from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.campaigns.new_numbers import clients_to_move
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import Instant
from apps.api.core.settings import env_declares, get_settings
from apps.api.core.stepup import StepUpGate
from apps.api.db.session import admin_session
from apps.api.engine import on_engine
from apps.api.engine.outage import hold_is_on, hold_started_at
from apps.api.ops import engine_switch as switch
from apps.api.ops.config_service import current_revision, propagate, set_value
from apps.api.ops.engine_gone import ask_again

router = APIRouter(prefix="/v1/ops/engine-switch", tags=["ops"])

#: Commits before the response and its tasks (`core/deps.global_db`).
GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
Operator = Annotated[Principal, Depends(requires("platform:config", realm="admin"))]


def switch_confirmation(to: str) -> str:
    return f"switch_engine:{to}"


PAUSE_CONFIRMATION = "pause_engine_switch"
RESUME_CONFIRMATION = "resume_engine_switch"


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class SwitchCheckOut(_Out):
    code: switch.CheckCode
    label: str
    ok: bool
    missing: str | None
    #: The stored keys and settings this step is made of, in the order they are filled in.
    credentials: list[str]
    settings: list[str]
    #: The step's own panel, for one that is more than keys and settings.
    panel: switch.CheckPanel | None
    #: The model a `model_price` panel prices.
    model: str | None
    #: Our answer address has to be pasted into the phone carrier's own console.
    gives_address: bool


class SwitchEngineOut(_Out):
    engine: EngineName
    label: str
    #: Where new work goes now.
    selected: bool
    ready: bool
    checks: list[SwitchCheckOut]
    #: Agents answering and calling from it now.
    agents: int
    #: Engine agents left there to answer a number it holds, or to let a call finish.
    left_behind: int
    #: It is not answering, so calls on it are held.
    held: bool
    held_since: Instant | None


class SwitchFailureOut(_Out):
    tenant_id: UUID
    agent_id: UUID
    agent: str | None
    client: str | None
    code: str
    detail: str | None
    at: Instant
    #: Try again was pressed and the new engine has not answered for it yet.
    trying: bool


class SwitchRunOut(_Out):
    id: UUID
    from_engine: EngineName
    from_label: str
    to_engine: EngineName
    to_label: str
    status: switch.RunStatus
    total: int
    moved: int
    failures: list[SwitchFailureOut]
    created_at: Instant
    updated_at: Instant
    finished_at: Instant | None


class EngineSwitchOut(_Out):
    selected: EngineName
    #: The server's environment names the engine, so nothing here can change it.
    locked_by_environment: bool
    engines: list[SwitchEngineOut]
    run: SwitchRunOut | None


class SwitchAgentOut(_Out):
    tenant_id: UUID
    client: str
    agent_id: UUID
    agent: str
    lines: int
    campaigns: int
    voice: str | None
    new_voice: str | None
    #: Set together when the new voice's own language is not the agent's.
    new_voice_language: str | None
    language: str | None
    blocked: str | None


class ClientsToMoveOut(_Out):
    """Clients with a number this engine cannot use. The New numbers list says who and where."""

    clients: int
    #: Those of them with no number on it yet.
    without: int


class SwitchPreviewOut(_Out):
    to: EngineName
    to_label: str
    agents: list[SwitchAgentOut]
    agents_total: int
    to_move: ClientsToMoveOut
    calls_running: int
    #: The shared trial number, when the engine switched to does not hold it.
    trial_number_left: str | None


class EngineSwitchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: EngineName
    reason: str = Field(min_length=3, max_length=300)


class SwitchRetryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: One agent, or every one that could not be moved.
    agent_id: UUID | None = None


class SwitchRetryOut(_Out):
    queued: int


def _run_out(run: switch.Run | None) -> SwitchRunOut | None:
    if run is None:
        return None
    return SwitchRunOut(
        id=run.id,
        from_engine=run.from_engine,
        from_label=switch.ENGINE_LABELS[run.from_engine],
        to_engine=run.to_engine,
        to_label=switch.ENGINE_LABELS[run.to_engine],
        status=run.status,
        total=run.total,
        moved=run.moved,
        failures=[SwitchFailureOut.model_validate(f) for f in run.failures],
        created_at=run.created_at,
        updated_at=run.updated_at,
        finished_at=run.finished_at,
    )


async def _state(
    session: AsyncSession, *, selected: EngineName, run: switch.Run | None = None
) -> EngineSwitchOut:
    """The screen as it is. `selected` and `run` are passed by a write whose transaction has
    not committed, so the answer is what will be in force rather than this process's last
    read."""
    standing = {s.engine: s for s in await switch.standing(session)}
    engines = []
    for name in switch.switchable_engines():
        ready = await switch.readiness(session, name)
        with on_engine(name):
            held = await hold_is_on()
            since = await hold_started_at() if held else None
        here = standing.get(name)
        engines.append(
            SwitchEngineOut(
                engine=name,
                label=ready.label,
                selected=name == selected,
                ready=ready.ready,
                checks=[SwitchCheckOut.model_validate(c) for c in ready.checks],
                agents=here.agents if here else 0,
                left_behind=here.left_behind if here else 0,
                held=held,
                held_since=since,
            )
        )
    return EngineSwitchOut(
        selected=selected,
        locked_by_environment=env_declares("engine"),
        engines=engines,
        run=_run_out(run or await switch.latest_run(session)),
    )


@router.get(
    "",
    response_model=EngineSwitchOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Which voice engine runs, whether each other one is ready, and the switch under way",
)
async def read_engine_switch(session: GlobalSession, _: Operator) -> EngineSwitchOut:
    return await _state(session, selected=get_settings().engine)


@router.get(
    "/preview",
    response_model=SwitchPreviewOut,
    openapi_extra=permission_meta("platform:config"),
    summary="What switching to this engine would move, and which numbers it cannot answer",
)
async def preview_engine_switch(
    _: Operator, to: Annotated[EngineName, Query()]
) -> SwitchPreviewOut:
    found = await switch.preview(to)
    return SwitchPreviewOut(
        to=to,
        to_label=switch.ENGINE_LABELS[to],
        agents=[SwitchAgentOut.model_validate(a) for a in found.agents],
        agents_total=found.agents_total,
        to_move=ClientsToMoveOut.model_validate(found.to_move),
        calls_running=found.calls_running,
        trial_number_left=found.trial_number_left,
    )


@router.get(
    "/numbers",
    response_model=ClientsToMoveOut,
    openapi_extra=permission_meta("platform:config"),
    summary="How many clients still have a number the engine in use cannot use",
)
async def read_clients_to_move(_: Operator) -> ClientsToMoveOut:
    async with admin_session() as directory:
        found = await clients_to_move(directory, on=get_settings().engine)
    return ClientsToMoveOut.model_validate(found)


def operator_id(principal: Principal) -> UUID:
    if principal.user_id is None:
        raise ProblemError(
            kind="auth",
            code="config_actor_unknown",
            title="This session has no admin identity",
            detail="An engine switch has to be attributable to an operator.",
        )
    return principal.user_id


@router.post(
    "",
    response_model=EngineSwitchOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Switch the voice engine, or go back, and start moving every agent (step-up, audited)",
    description=(
        "New work goes to the chosen engine at once. Calls in progress finish where they are, "
        "and each agent is moved on its own, staying on its present engine until it is made and "
        "checked on the new one. Requires `X-Confirm-Action: switch_engine:<engine>`."
    ),
)
async def start_engine_switch(
    payload: EngineSwitchIn,
    session: GlobalSession,
    request: Request,
    tasks: BackgroundTasks,
    principal: Operator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> EngineSwitchOut:
    step_up.require(x_confirm_action, switch_confirmation(payload.to))
    actor = operator_id(principal)
    selected = get_settings().engine
    if payload.to == selected:
        raise ProblemError.conflict(
            "engine_already_selected",
            f"{switch.ENGINE_LABELS[selected]} is already the engine in use.",
            remediation="Nothing was changed. Use Try again for an agent that was not moved.",
        )
    switch.require_ready(await switch.readiness(session, payload.to))
    result = await set_value(
        session,
        key="engine",
        value=payload.to,
        note=payload.reason,
        actor_id=actor,
        expected_revision=await current_revision(session, "engine"),
        through_switch=True,
    )
    await ask_again(session, payload.to, actor_id=actor)
    run = await switch.open_run(session, from_engine=selected, to=payload.to, requested_by=actor)
    await write_audit(
        session,
        action="platform.engine_switched",
        actor=principal,
        object_type="engine_switch_run",
        object_id=str(run.id),
        ip=client_request_ip(request),
        summary={
            "from": selected,
            "to": payload.to,
            "agents": str(run.total),
            "reason": payload.reason,
            "config_version": result.version,
        },
    )
    tasks.add_task(propagate)
    return await _state(session, selected=payload.to, run=run)


async def _pause_or_resume(
    session: AsyncSession, request: Request, principal: Principal, *, paused: bool
) -> EngineSwitchOut:
    run = await switch.set_paused(session, paused=paused)
    await write_audit(
        session,
        action="platform.engine_switch_paused" if paused else "platform.engine_switch_resumed",
        actor=principal,
        object_type="engine_switch_run",
        object_id=str(run.id),
        ip=client_request_ip(request),
        summary={"moved": str(run.moved), "total": str(run.total)},
    )
    return await _state(session, selected=get_settings().engine, run=run)


@router.post(
    "/pause",
    response_model=EngineSwitchOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Stop moving agents; every agent goes on working where it is (step-up, audited)",
)
async def pause_engine_switch(
    session: GlobalSession,
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> EngineSwitchOut:
    step_up.require(x_confirm_action, PAUSE_CONFIRMATION)
    return await _pause_or_resume(session, request, principal, paused=True)


@router.post(
    "/resume",
    response_model=EngineSwitchOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Go on moving the agents that are left (step-up, audited)",
)
async def resume_engine_switch(
    session: GlobalSession,
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> EngineSwitchOut:
    step_up.require(x_confirm_action, RESUME_CONFIRMATION)
    return await _pause_or_resume(session, request, principal, paused=False)


@router.post(
    "/retry",
    response_model=SwitchRetryOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Try again to move one agent, or every agent that could not be moved (audited)",
)
async def retry_engine_switch(
    payload: SwitchRetryIn, session: GlobalSession, request: Request, principal: Operator
) -> SwitchRetryOut:
    queued = await switch.retry_failed(session, agent_id=payload.agent_id)
    await write_audit(
        session,
        action="platform.engine_switch_retried",
        actor=principal,
        object_type="agent" if payload.agent_id else "engine_switch_run",
        object_id=str(payload.agent_id) if payload.agent_id else "all",
        ip=client_request_ip(request),
        summary={
            "scope": "one" if payload.agent_id else "all",
            "queued": str(queued),
        },
    )
    return SwitchRetryOut(queued=queued)


__all__ = ["router", "switch_confirmation"]
