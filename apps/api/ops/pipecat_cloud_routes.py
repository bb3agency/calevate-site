"""Our call loop on Pipecat Cloud, from the admin console.

    GET    /v1/ops/pipecat-cloud                      where the loop runs; on Pipecat Cloud the
                                                      agent, its active calls, its secret set
                                                      and what its warm instances cost a day
    GET    /v1/ops/pipecat-cloud/account              one-time checks: the organisation's
                                                      default region, the regions, the agents
                                                      and secret sets it holds
    PUT    /v1/ops/pipecat-cloud/account/default-region   set it to our loop's region; step-up
    POST   /v1/ops/pipecat-cloud/agent                create the agent from a cloud build; step-up
    PUT    /v1/ops/pipecat-cloud/scaling              warm and most instances; step-up
    GET    /v1/ops/pipecat-cloud/logs                 the agent's recent log lines, masked
    GET    /v1/ops/pipecat-cloud/sessions/{id}        one session: cold start, how it ended
    DELETE /v1/ops/pipecat-cloud/sessions/{id}        stop a stuck session; step-up
    POST   /v1/ops/pipecat-cloud/secrets/sync         write the loop's secret into its set and
                                                      redeploy, through the outbox; step-up

Every write is audited, the vendor's own before and after it is asked
(`compliance/audit.audited_vendor_act`). While the loop runs on our own server and Pipecat Cloud is
not kept ready beside it, every route but the first refuses, and the first asks it nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.cost_attestations import (
    LOOP_SESSION_SUBJECT,
    LOOP_WARM_SUBJECT,
    attested_costs,
)
from apps.api.billing.own_stack_costs import RESERVED_MINUTES_PER_INSTANCE_DAY, warm_usd_per_day
from apps.api.compliance.audit import audited_vendor_act, write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.settings import get_settings
from apps.api.core.stepup import StepUpGate
from apps.api.engine.pipecat_cloud import (
    LOG_LINES_MAX,
    AgentStatus,
    PipecatCloud,
    Session,
    deployment,
    pipecat_cloud,
    uses_pipecat_cloud,
)
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.reliability.service import enqueue_outbox

router = APIRouter(prefix="/v1/ops/pipecat-cloud", tags=["ops"])

GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
Operator = Annotated[Principal, Depends(requires("ops:manage", realm="admin"))]
SessionId = Annotated[str, Path(min_length=36, max_length=36, pattern=r"^[0-9a-fA-F-]{36}$")]

#: The agent profile `pcc-deploy.toml` deploys, "Best for voice agents" (SPEC
#: `CreateServiceRequest.agentProfile`).
AGENT_PROFILE: Final = "agent-1x"
#: SPEC `autoScaling.maxAgents`: "maximum 50, except in self-hosted regions".
MAX_AGENTS: Final = 50
#: Finished sessions the panel lists.
ENDED_SHOWN: Final = 10

#: The job `ops/secret_routes` also enqueues when the loop's secret is saved.
PUSH_PIPECAT_CLOUD_SECRETS_JOB: Final = "push_pipecat_cloud_secrets"
SCALING_CONFIRMATION: Final = "pipecat_cloud_scaling"
DEFAULT_REGION_CONFIRMATION: Final = "pipecat_cloud_default_region"
CREATE_AGENT_CONFIRMATION: Final = "pipecat_cloud_create_agent"
SECRET_SYNC_CONFIRMATION: Final = "pipecat_cloud_secret_sync"


def stop_confirmation(session_id: str) -> str:
    """The step-up string, bound to one session."""
    return f"stop_pipecat_session:{session_id}"


class PipecatCloudHealthOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ready: bool | None
    state: str | None
    restart_count: int | None
    message: str | None


class PipecatCloudAgentOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    region: str | None
    ready: bool
    available: bool
    min_agents: int | None
    max_agents: int | None
    active_sessions: int | None
    agent_profile: str | None
    phase: str | None
    ready_replicas: int | None
    image: str | None
    secret_sets: list[str]
    health: PipecatCloudHealthOut | None
    updated_at: datetime | None


class PipecatCloudSessionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    deployment_id: str | None
    created_at: datetime | None
    ended_at: datetime | None
    bot_start_seconds: float | None
    cold_start: bool | None
    completion_status: str | None
    cpu_millicores_p95: float | None
    memory_bytes_p95: float | None


class PipecatCloudSecretSetOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    region: str | None
    status: str
    #: The keys it holds, never a value.
    keys: list[str]
    error: str | None


class PipecatCloudWarmCostOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    warm_instances: int
    reserved_minutes_per_day: int
    #: Decimal string; null while the reserved minute is not attested.
    usd_per_day: str | None
    usd_per_active_min: str | None
    usd_per_reserved_min: str | None


class PipecatCloudOverviewOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    runs_on: str
    agent_name: str | None = None
    organization: str | None = None
    region: str | None = None
    #: False while no private key is saved, so nothing could be read.
    connected: bool = False
    agent: PipecatCloudAgentOut | None = None
    active_total: int | None = None
    active: list[PipecatCloudSessionOut] = Field(default_factory=list)
    #: The last sessions that are over, newest first: how each started and how it finished.
    ended: list[PipecatCloudSessionOut] = Field(default_factory=list)
    secret_set: PipecatCloudSecretSetOut | None = None
    warm_cost: PipecatCloudWarmCostOut | None = None


class PipecatCloudRegionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    name: str
    architectures: list[str]
    self_hosted: bool


class PipecatCloudAccountOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    our_region: str
    default_region: str | None
    #: Our region is offered and runs arm64, which our image is built for.
    our_region_offered: bool
    regions: list[PipecatCloudRegionOut]
    agents: list[str]
    secret_sets: list[PipecatCloudSecretSetOut]


class PipecatCloudLogLineOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Phone-shaped digits masked and capped (`core.logging.redact_text`, hard rule 6).
    text_redacted: str
    at: datetime | None
    deployment_id: str | None


class PipecatCloudLogsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    lines: list[PipecatCloudLogLineOut]


class PipecatCloudScalingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_agents: int = Field(ge=0, le=MAX_AGENTS)
    max_agents: int = Field(ge=1, le=MAX_AGENTS)

    @model_validator(mode="after")
    def _ordered(self) -> PipecatCloudScalingIn:
        if self.min_agents > self.max_agents:
            raise ValueError("min_agents may not exceed max_agents")
        return self


class PipecatCloudCreateAgentIn(PipecatCloudScalingIn):
    build_id: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")


class PipecatCloudStoppedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    status: str


class PipecatCloudQueuedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    queued: bool


def _agent_out(agent: AgentStatus) -> PipecatCloudAgentOut:
    return PipecatCloudAgentOut(
        name=agent.name,
        region=agent.region,
        ready=agent.ready,
        available=agent.available,
        min_agents=agent.min_agents,
        max_agents=agent.max_agents,
        active_sessions=agent.active_sessions,
        agent_profile=agent.agent_profile,
        phase=agent.phase,
        ready_replicas=agent.ready_replicas,
        image=agent.image,
        secret_sets=list(agent.secret_sets),
        health=PipecatCloudHealthOut(
            ready=agent.health.ready,
            state=agent.health.state,
            restart_count=agent.health.restart_count,
            message=agent.health.message,
        )
        if agent.health
        else None,
        updated_at=agent.updated_at,
    )


def _session_out(found: Session) -> PipecatCloudSessionOut:
    return PipecatCloudSessionOut(
        session_id=found.session_id,
        deployment_id=found.deployment_id,
        created_at=found.created_at,
        ended_at=found.ended_at,
        bot_start_seconds=found.bot_start_seconds,
        cold_start=found.cold_start,
        completion_status=found.completion_status,
        cpu_millicores_p95=found.cpu_millicores_p95,
        memory_bytes_p95=found.memory_bytes_p95,
    )


def _money(value: Decimal | None) -> str | None:
    return None if value is None else format(value.normalize(), "f")


async def _warm_cost(session: AsyncSession, min_agents: int) -> PipecatCloudWarmCostOut:
    """From the operator's attested minutes (`billing/cost_attestations`); null while unattested."""
    costs = await attested_costs(session, at=datetime.now(UTC))
    session_minute = costs.get(LOOP_SESSION_SUBJECT)
    warm_minute = costs.get(LOOP_WARM_SUBJECT)
    warm = None if warm_minute is None else warm_minute.value
    return PipecatCloudWarmCostOut(
        warm_instances=min_agents,
        reserved_minutes_per_day=RESERVED_MINUTES_PER_INSTANCE_DAY * min_agents,
        usd_per_day=_money(warm_usd_per_day(min_agents, warm)),
        usd_per_active_min=_money(None if session_minute is None else session_minute.value),
        usd_per_reserved_min=_money(warm),
    )


async def _secret_set(cloud: PipecatCloud, name: str) -> PipecatCloudSecretSetOut | None:
    """None while the set is not made yet; Sync secret makes it."""
    try:
        held = await cloud.get_secret_set(name)
    except EngineRejectedError as exc:
        if not exc.object_absent:
            raise
        return None
    return PipecatCloudSecretSetOut(
        name=held.name,
        region=held.region,
        status=held.status,
        keys=list(held.keys),
        error=held.error,
    )


@router.get(
    "",
    response_model=PipecatCloudOverviewOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Where the call loop runs; on Pipecat Cloud its agent, calls, secret set and cost",
)
async def pipecat_cloud_overview(session: GlobalSession, _: Operator) -> PipecatCloudOverviewOut:
    cfg = get_settings()
    if not uses_pipecat_cloud(cfg):
        return PipecatCloudOverviewOut(runs_on=cfg.voice_worker_runs_on)
    where = deployment(cfg)
    out = PipecatCloudOverviewOut(
        runs_on=cfg.voice_worker_runs_on,
        agent_name=where.agent,
        organization=where.organization,
        region=where.region,
    )
    if not (cfg.pipecat_cloud_private_key or "").strip():
        return out
    cloud = pipecat_cloud()
    secret_set = await _secret_set(cloud, cfg.pipecat_cloud_env_set)
    try:
        agent = await cloud.get_service(where.agent)
    except EngineRejectedError as exc:
        if not exc.object_absent:
            raise
        # Not created yet: the panel offers to create it from a build.
        return out.model_copy(update={"connected": True, "secret_set": secret_set})
    active = await cloud.get_sessions(where.agent, status="active")
    ended = await cloud.get_sessions(where.agent, status="ended", limit=ENDED_SHOWN)
    return out.model_copy(
        update={
            "connected": True,
            "agent": _agent_out(agent),
            "active_total": active.total,
            "active": [_session_out(s) for s in active.sessions],
            "ended": [_session_out(s) for s in ended.sessions],
            "secret_set": secret_set,
            "warm_cost": await _warm_cost(session, agent.min_agents or 0),
        }
    )


@router.get(
    "/account",
    response_model=PipecatCloudAccountOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="One-time checks of our Pipecat Cloud organisation",
)
async def pipecat_cloud_account(_: Operator) -> PipecatCloudAccountOut:
    where = deployment(get_settings())
    cloud = pipecat_cloud()
    regions = await cloud.list_regions()
    ours = next((r for r in regions if r.code == where.region), None)
    sets = await cloud.list_secret_sets()
    return PipecatCloudAccountOut(
        our_region=where.region,
        default_region=await cloud.get_properties(),
        our_region_offered=ours is not None and "arm64" in ours.architectures,
        regions=[
            PipecatCloudRegionOut(
                code=r.code,
                name=r.name,
                architectures=list(r.architectures),
                self_hosted=r.self_hosted,
            )
            for r in regions
        ],
        agents=[a.name for a in await cloud.list_services()],
        secret_sets=[
            PipecatCloudSecretSetOut(
                name=s.name, region=s.region, status=s.status or "unknown", keys=[], error=None
            )
            for s in sets
        ],
    )


@router.put(
    "/account/default-region",
    response_model=PipecatCloudAccountOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Make our loop's region the organisation's default (step-up confirmed, audited)",
    description="Requires `X-Confirm-Action: pipecat_cloud_default_region`. A secret set made "
    "without a region lands in the default, where an agent in another region cannot read it.",
)
async def set_pipecat_cloud_default_region(
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> PipecatCloudAccountOut:
    step_up.require(x_confirm_action, DEFAULT_REGION_CONFIRMATION)
    where = deployment(get_settings())
    await audited_vendor_act(
        lambda: pipecat_cloud().update_properties(default_region=where.region),
        action="platform.pipecat_cloud_default_region_set",
        actor=principal,
        object_type="pipecat_cloud",
        object_id=where.organization,
        ip=client_request_ip(request),
        summary={"region": where.region},
    )
    return await pipecat_cloud_account(principal)


@router.post(
    "/agent",
    response_model=PipecatCloudAgentOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Create our loop's agent from a cloud build (step-up confirmed, audited)",
    description="Requires `X-Confirm-Action: pipecat_cloud_create_agent`. The agent is made in "
    "our region, on arm64, with our secret set and the agent-1x profile; the build comes from "
    "`pipecat cloud deploy` or a cloud build of `apps/voice-worker/Dockerfile`.",
)
async def create_pipecat_cloud_agent(
    payload: PipecatCloudCreateAgentIn,
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> PipecatCloudAgentOut:
    step_up.require(x_confirm_action, CREATE_AGENT_CONFIRMATION)
    cfg = get_settings()
    where = deployment(cfg)
    made = await audited_vendor_act(
        lambda: pipecat_cloud().create_service(
            name=where.agent,
            build_id=payload.build_id,
            region=where.region,
            secret_set=cfg.pipecat_cloud_env_set,
            agent_profile=AGENT_PROFILE,
            min_agents=payload.min_agents,
            max_agents=payload.max_agents,
        ),
        action="platform.pipecat_cloud_agent_created",
        actor=principal,
        object_type="pipecat_cloud_agent",
        object_id=where.agent,
        ip=client_request_ip(request),
        summary={
            "build_id": payload.build_id,
            "region": where.region,
            "min_agents": payload.min_agents,
            "max_agents": payload.max_agents,
        },
    )
    return _agent_out(made)


@router.put(
    "/scaling",
    response_model=PipecatCloudAgentOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Set the loop's warm and most instances (step-up confirmed, audited)",
    description="Requires `X-Confirm-Action: pipecat_cloud_scaling`. One instance carries one "
    "call; each warm instance bills 1,440 reserved minutes a day. A scaling change replaces no "
    "running instance.",
)
async def set_pipecat_cloud_scaling(
    payload: PipecatCloudScalingIn,
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> PipecatCloudAgentOut:
    step_up.require(x_confirm_action, SCALING_CONFIRMATION)
    where = deployment(get_settings())
    updated = await audited_vendor_act(
        lambda: pipecat_cloud().update_service(
            where.agent, min_agents=payload.min_agents, max_agents=payload.max_agents
        ),
        action="platform.pipecat_cloud_scaling_set",
        actor=principal,
        object_type="pipecat_cloud_agent",
        object_id=where.agent,
        ip=client_request_ip(request),
        summary={"min_agents": payload.min_agents, "max_agents": payload.max_agents},
    )
    return _agent_out(updated)


@router.get(
    "/logs",
    response_model=PipecatCloudLogsOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="The loop's latest log lines on Pipecat Cloud, phone-shaped digits masked",
)
async def pipecat_cloud_logs(
    _: Operator,
    limit: Annotated[int, Query(ge=1, le=LOG_LINES_MAX)] = 50,
    query: Annotated[str | None, Query(max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")] = None,
) -> PipecatCloudLogsOut:
    where = deployment(get_settings())
    total, lines = await pipecat_cloud().get_logs(where.agent, limit=limit, query=query)
    return PipecatCloudLogsOut(
        total=total,
        lines=[
            PipecatCloudLogLineOut(text_redacted=x.text, at=x.at, deployment_id=x.deployment_id)
            for x in lines
        ],
    )


@router.get(
    "/sessions/{session_id}",
    response_model=PipecatCloudSessionOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="One Pipecat Cloud session: its start, cold or warm, and how it ended",
)
async def pipecat_cloud_session(session_id: SessionId, _: Operator) -> PipecatCloudSessionOut:
    where = deployment(get_settings())
    return _session_out(await pipecat_cloud().get_session(where.agent, session_id))


@router.delete(
    "/sessions/{session_id}",
    response_model=PipecatCloudStoppedOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Stop one Pipecat Cloud session (step-up confirmed, audited)",
    description="Requires `X-Confirm-Action: stop_pipecat_session:<id>`. The call on it ends "
    "with no goodbye; use it for a session left running after its call.",
)
async def stop_pipecat_cloud_session(
    session_id: SessionId,
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> PipecatCloudStoppedOut:
    step_up.require(x_confirm_action, stop_confirmation(session_id))
    where = deployment(get_settings())
    status = await audited_vendor_act(
        lambda: pipecat_cloud().stop_session(where.agent, session_id),
        action="platform.pipecat_cloud_session_stopped",
        actor=principal,
        object_type="pipecat_cloud_session",
        object_id=session_id,
        ip=client_request_ip(request),
        summary={"agent": where.agent},
    )
    return PipecatCloudStoppedOut(session_id=session_id, status=status)


@router.post(
    "/secrets/sync",
    response_model=PipecatCloudQueuedOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Put the loop's secret in its Pipecat Cloud set and redeploy (step-up, audited)",
    description="Requires `X-Confirm-Action: pipecat_cloud_secret_sync`. Queued: the set is "
    "written, waited on until ready, and the agent redeployed with `forceRedeploy`. A call in "
    "progress keeps the old secret and cannot report; sync between calls.",
)
async def sync_pipecat_cloud_secrets(
    session: GlobalSession,
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> PipecatCloudQueuedOut:
    step_up.require(x_confirm_action, SECRET_SYNC_CONFIRMATION)
    cfg = get_settings()
    where = deployment(cfg)
    if not (cfg.voice_worker_api_token or "").strip():
        raise ProblemError(
            kind="business_rule",
            code="voice_worker_token_missing",
            title="The call loop has no secret to send",
            detail="VOICE_WORKER_API_TOKEN is not saved.",
            remediation="Save the call loop's secret in Credentials and keys; that syncs it too.",
        )
    await write_audit(
        session,
        action="platform.pipecat_cloud_secret_synced",
        actor=principal,
        object_type="pipecat_cloud_env_set",
        object_id=cfg.pipecat_cloud_env_set,
        ip=client_request_ip(request),
        summary={"agent": where.agent, "region": where.region},
    )
    await enqueue_outbox(session, job=PUSH_PIPECAT_CLOUD_SECRETS_JOB, payload={"by": "console"})
    return PipecatCloudQueuedOut(queued=True)


__all__ = [
    "CREATE_AGENT_CONFIRMATION",
    "DEFAULT_REGION_CONFIRMATION",
    "SCALING_CONFIRMATION",
    "SECRET_SYNC_CONFIRMATION",
    "router",
    "stop_confirmation",
]
