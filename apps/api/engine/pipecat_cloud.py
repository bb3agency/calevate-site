"""Pipecat Cloud's REST API, for the routes our call loop needs there (hard rule 2: only this
package sees their shapes).

The contract is their OpenAPI document, mirrored and hash-pinned at
`own-loop-findings/2026-12-11/pipecat-docs/pipecat-cloud-openapi.json` (VERIFIED-VENDOR-DOCS,
fetched 11 Dec 2026; "SPEC:<line>" below points into it). Which of its 35 operations we use, and
why the rest are left out, is `own-loop-findings/2026-12-11/PIPECAT-CLOUD-ROUTES.md` §3: the
fourteen marked Needed, One-time and Optional are here, each a method named after its
`operationId`.

* Base and key. Every one of the fourteen is on the private server `https://api.pipecat.daily.co/v1`
  with `PrivateKeyAuth`, a bearer token (SPEC `servers[0]`, `components.securitySchemes`). The
  public server (`/v1/public`) carries only `/start` and the session proxy, which we do not use:
  Plivo's stream starts the session at the gateway.
* Errors. Their body is `{error, code}` (SPEC:4874), which `vendor_http` already reads: a refusal
  becomes `engine_rejected` with `vendor_code` set to their `PCC-*` code, a 429 is retried with
  jitter and then `engine_rate_limited`. The rate limit itself is not published
  (`pipecat-cloud/fundamentals/active-sessions.md:300` names only the message), so nothing here
  assumes a number.
* Nothing here is called while the loop runs on our own server and Pipecat Cloud is not kept ready
  beside it (`uses_pipecat_cloud`): `pipecat_cloud()` refuses first.

The key is read from the settings on every call, so a key saved in the console reaches the next
request without a restart, and is never logged.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal
from urllib.parse import quote, urlsplit

import httpx
from whyb_shared.config import Settings
from whyb_shared.loop_places import PIPECAT_GATEWAY, address_of

from apps.api.core.errors import ProblemError
from apps.api.core.logging import redact_text
from apps.api.core.settings import get_settings
from apps.api.engine.vendor_http import (
    REQUEST_TIMEOUT_S,
    EngineRejectedError,
    unreadable_answer,
    vendor_request,
)

PRIVATE_BASE: Final = "https://api.pipecat.daily.co/v1"
#: SPEC `serviceName`: lower-case letters, digits and inner dashes.
_NAME_RE: Final = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
_UUID_RE: Final = re.compile(r"^[0-9a-fA-F-]{36}$")
#: SPEC `getLogs.limit` has no maximum; the ops page shows one screen.
LOG_LINES_MAX: Final = 200
#: One log line as shown: `redact_text` masks phone-shaped digits and caps it. A line of our loop's
#: opens with about 200 characters of time and ids, and says what happened after them.
LOG_LINE_MAX: Final = 2000
#: The name its failures are counted under, which is no engine's. Counted as our loop's, a few
#: minutes of this API failing would read as calls not connecting, and every line would be moved to
#: its business's phone (`workers/healer`) while the loop itself answers.
_ENGINE: Final = "pipecat_cloud"

SecretSetStatus = Literal["pending", "ready", "failed", "unknown"]


def runs_on_pipecat_cloud(cfg: Settings) -> bool:
    return cfg.voice_worker_runs_on == "pipecat_cloud"


def uses_pipecat_cloud(cfg: Settings) -> bool:
    """The loop runs there, or its address is kept ready while ours runs the calls."""
    return address_of(cfg, "pipecat_cloud") is not None or runs_on_pipecat_cloud(cfg)


@dataclass(frozen=True, slots=True)
class Deployment:
    """Where our loop is deployed, from the console: the agent and organisation of
    `voice_worker_service_host`, and the region of the gateway in its address."""

    agent: str
    organization: str
    region: str


def deployment(cfg: Settings) -> Deployment:
    """Refused, rather than guessed, while the console does not name all three."""
    if not uses_pipecat_cloud(cfg):
        raise _off()
    agent, dot, organization = (cfg.voice_worker_service_host or "").partition(".")
    host = urlsplit(address_of(cfg, "pipecat_cloud") or "").hostname or ""
    gateway = PIPECAT_GATEWAY.fullmatch(host)
    if not dot or not _NAME_RE.fullmatch(agent) or gateway is None:
        raise ProblemError(
            kind="dependency",
            code="pipecat_cloud_not_configured",
            title="Pipecat Cloud is not set up here",
            detail="The call loop's Pipecat Cloud name (agent.organisation) or its regional "
            "gateway address is not saved.",
            remediation="Save both on the engine's set-up page, then try again.",
        )
    return Deployment(agent=agent, organization=organization, region=gateway.group(1))


def _off() -> ProblemError:
    return ProblemError(
        kind="business_rule",
        code="pipecat_cloud_not_in_use",
        title="The call loop runs on our own server",
        detail="The call loop runs on our own server and no Pipecat Cloud address is kept beside "
        "it, so Pipecat Cloud is not asked anything.",
        remediation="Save Pipecat Cloud's address as the other place, or move the loop there.",
    )


# --- what the answers become --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AgentHealth:
    """`currentRevision.health` (SPEC `ServiceDetailsResponse`)."""

    ready: bool | None
    state: str | None
    restart_count: int | None
    message: str | None


@dataclass(frozen=True, slots=True)
class AgentStatus:
    """`getService` (SPEC:594), the fields the ops page and the capacity reading use."""

    name: str
    region: str | None
    #: The latest deployment validated; true even when scaled to zero.
    ready: bool
    #: Can accept sessions now.
    available: bool
    min_agents: int | None
    max_agents: int | None
    active_sessions: int | None
    agent_profile: str | None
    #: `currentRevision.phase`: Creating, Validating, Active, Draining or Failed.
    phase: str | None
    ready_replicas: int | None
    #: "Redacted when deployed via a build" (SPEC `deployment.manifest.spec.image`).
    image: str | None
    #: The secret sets the deployment reads its environment from (`envFromSecretNames`).
    secret_sets: tuple[str, ...]
    health: AgentHealth | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class AgentSummary:
    """One row of `listServices` (SPEC:218)."""

    name: str
    region: str | None
    created_at: datetime | None


@dataclass(frozen=True, slots=True)
class Session:
    """`SessionResponse` (SPEC:3881), without the resource time series."""

    session_id: str
    deployment_id: str | None
    created_at: datetime | None
    ended_at: datetime | None
    bot_start_seconds: float | None
    cold_start: bool | None
    completion_status: str | None
    cpu_millicores_p95: float | None
    memory_bytes_p95: float | None


@dataclass(frozen=True, slots=True)
class Sessions:
    total: int
    sessions: tuple[Session, ...]


@dataclass(frozen=True, slots=True)
class LogLine:
    #: Masked and capped (`core.logging.redact_text`, hard rule 6): what the loop printed is
    #: ids by design, but this is text we did not write.
    text: str
    at: datetime | None
    deployment_id: str | None


@dataclass(frozen=True, slots=True)
class SecretSet:
    """`getSecretSet` (SPEC:2361): the keys only, never a value."""

    name: str
    region: str | None
    status: SecretSetStatus
    keys: tuple[str, ...]
    error: str | None


@dataclass(frozen=True, slots=True)
class SecretSetSummary:
    name: str
    kind: str | None
    region: str | None
    status: str | None


@dataclass(frozen=True, slots=True)
class Region:
    code: str
    name: str
    architectures: tuple[str, ...]
    self_hosted: bool


# --- reading their JSON without trusting it ------------------------------------------------------


def _str(value: object) -> str | None:
    return value[:200] if isinstance(value, str) and value else None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _obj(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _instant(value: object) -> datetime | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        # `getLogs.timestamp` and the session times may be epoch seconds or ISO text; SPEC
        # types them only as `string`/`integer` by operation.
        return datetime.fromtimestamp(float(value), UTC)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _agent_status(body: dict[str, Any]) -> AgentStatus:
    name = _str(body.get("name"))
    if name is None:
        raise unreadable_answer("a Pipecat Cloud agent without its name")
    scaling = _obj(body.get("autoScaling"))
    revision = _obj(body.get("currentRevision"))
    health = revision.get("health")
    manifest = _obj(_obj(body.get("deployment")).get("manifest"))
    spec = _obj(manifest.get("spec"))
    return AgentStatus(
        name=name,
        region=_str(body.get("region")),
        ready=_bool(body.get("ready")) is True,
        available=_bool(body.get("available")) is True,
        min_agents=_int(scaling.get("minReplicas")),
        max_agents=_int(scaling.get("maxReplicas")),
        active_sessions=_int(body.get("activeSessionCount")),
        agent_profile=_str(body.get("agentProfile")),
        phase=_str(revision.get("phase")),
        ready_replicas=_int(revision.get("readyReplicas")),
        image=_str(spec.get("image")),
        secret_sets=tuple(n for n in spec.get("envFromSecretNames") or () if isinstance(n, str))
        if isinstance(spec.get("envFromSecretNames"), list)
        else (),
        health=AgentHealth(
            ready=_bool(health.get("ready")),
            state=_str(health.get("state")),
            restart_count=_int(health.get("restartCount")),
            message=redact_text(health["message"]) if _str(health.get("message")) else None,
        )
        if isinstance(health, dict)
        else None,
        updated_at=_instant(body.get("updatedAt")),
    )


def _session(row: dict[str, Any]) -> Session | None:
    session_id = _str(row.get("sessionId"))
    if session_id is None:
        return None
    metrics = _obj(row.get("resourceMetrics"))
    return Session(
        session_id=session_id,
        deployment_id=_str(row.get("deploymentId")),
        created_at=_instant(row.get("createdAt")),
        ended_at=_instant(row.get("endedAt")),
        bot_start_seconds=_num(row.get("botStartSeconds")),
        cold_start=_bool(row.get("coldStart")),
        completion_status=_str(row.get("completionStatus")),
        cpu_millicores_p95=_num(metrics.get("cpuMillicoresP95")),
        memory_bytes_p95=_num(metrics.get("memoryBytesP95")),
    )


def _secret_status(value: object) -> SecretSetStatus:
    if value == "pending" or value == "ready" or value == "failed":
        return value
    return "unknown"


def _segment(value: str, what: str) -> str:
    """One path segment, refused rather than escaped when it is not the shape SPEC states."""
    if not _NAME_RE.fullmatch(value):
        raise ProblemError(
            kind="validation",
            code="pipecat_cloud_bad_name",
            title="That name cannot be sent",
            detail=f"The {what} has characters Pipecat Cloud does not use.",
        )
    return quote(value, safe="")


# --- the client ----------------------------------------------------------------------------------


class PipecatCloud:
    """One method per operation, by its SPEC `operationId`."""

    def __init__(self, cfg: Settings, client: httpx.AsyncClient | None = None) -> None:
        if not uses_pipecat_cloud(cfg):
            raise _off()
        key = (cfg.pipecat_cloud_private_key or "").strip()
        if not key:
            raise ProblemError(
                kind="dependency",
                code="pipecat_cloud_key_missing",
                title="Pipecat Cloud's key is not saved",
                detail="PIPECAT_CLOUD_PRIVATE_KEY is not set, so Pipecat Cloud cannot be asked "
                "anything.",
                remediation="Save Pipecat Cloud's private API key in the Secrets panel.",
            )
        self._key = key
        self._given = client

    async def _call(self, method: str, path: str, *, route: str, **kwargs: Any) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._key}"}
        if self._given is not None:
            return await vendor_request(
                self._given,
                method,
                path,
                engine=_ENGINE,
                route=f"pipecat_cloud:{route}",
                headers=headers,
                **kwargs,
            )
        async with httpx.AsyncClient(base_url=PRIVATE_BASE, timeout=REQUEST_TIMEOUT_S) as client:
            return await vendor_request(
                client,
                method,
                path,
                engine=_ENGINE,
                route=f"pipecat_cloud:{route}",
                headers=headers,
                **kwargs,
            )

    # Agents -------------------------------------------------------------------------------

    async def create_service(
        self,
        *,
        name: str,
        build_id: str,
        region: str,
        secret_set: str,
        agent_profile: str,
        min_agents: int,
        max_agents: int,
    ) -> AgentStatus:
        """`POST /agents` (SPEC:18). Our image is a cloud build (`pcc-deploy.toml [build]`), so
        the agent is made from its build id; arm64 because Daily-hosted regions run nothing
        else (SPEC `CreateServiceRequest.architecture`). The region is always sent: without it
        the agent lands in the organisation's default, or `us-west` (map §5 C3)."""
        if not _UUID_RE.fullmatch(build_id):
            raise ProblemError(
                kind="validation",
                code="pipecat_cloud_bad_build",
                title="That is not a build id",
                detail="A Pipecat Cloud build id is a UUID.",
            )
        body = await self._call(
            "POST",
            "/agents",
            route="/agents",
            json={
                "serviceName": _segment(name, "agent name"),
                "buildId": build_id,
                "region": region,
                "architecture": "arm64",
                "secretSet": secret_set,
                "agentProfile": agent_profile,
                "autoScaling": {"minAgents": min_agents, "maxAgents": max_agents},
            },
        )
        return _agent_status(body)

    async def list_services(self, *, region: str | None = None) -> tuple[AgentSummary, ...]:
        """`GET /agents` (SPEC:218)."""
        body = await self._call(
            "GET", "/agents", route="/agents", params={"region": region} if region else None
        )
        rows = body.get("services")
        if not isinstance(rows, list):
            raise unreadable_answer("a Pipecat Cloud agent list without its services")
        found: list[AgentSummary] = []
        for row in rows:
            name = _str(_obj(row).get("name"))
            if name is not None:
                found.append(
                    AgentSummary(
                        name=name,
                        region=_str(row.get("region")),
                        created_at=_instant(row.get("createdAt")),
                    )
                )
        return tuple(found)

    async def update_service(
        self,
        agent: str,
        *,
        min_agents: int | None = None,
        max_agents: int | None = None,
        force_redeploy: bool = False,
    ) -> AgentStatus:
        """`POST /agents/{agentName}` (SPEC:379). Only what is named is sent: an omitted
        `secretSet` keeps the agent's own (SPEC `UpdateServiceRequest.secretSet`).
        `forceRedeploy` is how a changed secret reaches the loop (`fundamentals/secrets.md:
        57-62`)."""
        payload: dict[str, Any] = {}
        scaling = {
            key: value
            for key, value in (("minAgents", min_agents), ("maxAgents", max_agents))
            if value is not None
        }
        if scaling:
            payload["autoScaling"] = scaling
        if force_redeploy:
            payload["forceRedeploy"] = True
        body = await self._call(
            "POST",
            f"/agents/{_segment(agent, 'agent name')}",
            route="/agents/{agentName}",
            json=payload,
        )
        return _agent_status(body)

    async def get_service(self, agent: str) -> AgentStatus:
        """`GET /agents/{agentName}` (SPEC:594)."""
        body = await self._call(
            "GET", f"/agents/{_segment(agent, 'agent name')}", route="/agents/{agentName}"
        )
        return _agent_status(body)

    async def get_logs(
        self, agent: str, *, limit: int = 50, query: str | None = None
    ) -> tuple[int, tuple[LogLine, ...]]:
        """`GET /agents/{agentName}/logs` (SPEC:726), newest first. Each line is masked."""
        params: dict[str, Any] = {"limit": max(1, min(limit, LOG_LINES_MAX)), "order": "desc"}
        if query:
            params["query"] = query
        body = await self._call(
            "GET",
            f"/agents/{_segment(agent, 'agent name')}/logs",
            route="/agents/{agentName}/logs",
            params=params,
        )
        rows = body.get("logs")
        if not isinstance(rows, list):
            raise unreadable_answer("a Pipecat Cloud log page without its lines")
        lines = tuple(
            LogLine(
                text=redact_text(str(_obj(row).get("log") or ""), limit=LOG_LINE_MAX),
                at=_instant(_obj(row).get("timestamp")),
                deployment_id=_str(_obj(row).get("deploymentId")),
            )
            for row in rows
        )
        total = _int(_obj(body.get("total")).get("value"))
        return (total if total is not None else len(lines)), lines

    async def get_session(self, agent: str, session_id: str) -> Session:
        """`GET /agents/{agentName}/sessions/{sessionId}` (SPEC:946)."""
        body = await self._call(
            "GET",
            f"/agents/{_segment(agent, 'agent name')}/sessions/{_session_id(session_id)}",
            route="/agents/{agentName}/sessions/{sessionId}",
        )
        found = _session(body)
        if found is None:
            raise unreadable_answer("a Pipecat Cloud session without its id")
        return found

    async def stop_session(self, agent: str, session_id: str) -> str:
        """`DELETE /agents/{agentName}/sessions/{sessionId}` (SPEC:1064): their status word."""
        body = await self._call(
            "DELETE",
            f"/agents/{_segment(agent, 'agent name')}/sessions/{_session_id(session_id)}",
            route="/agents/{agentName}/sessions/{sessionId}",
        )
        return _str(body.get("status")) or "unknown"

    async def get_sessions(
        self, agent: str, *, status: Literal["active", "ended", "all"] = "active", limit: int = 50
    ) -> Sessions:
        """`GET /agents/{agentName}/sessions` (SPEC:1133). `total_count` is the platform's own
        count, which may exceed the rows on the page."""
        body = await self._call(
            "GET",
            f"/agents/{_segment(agent, 'agent name')}/sessions",
            route="/agents/{agentName}/sessions",
            params={"status": status, "limit": max(1, min(limit, 100))},
        )
        rows = body.get("sessions")
        total = _int(body.get("total_count"))
        if not isinstance(rows, list) or total is None:
            raise unreadable_answer("a Pipecat Cloud session list without its count")
        listed = tuple(s for s in (_session(_obj(row)) for row in rows) if s is not None)
        return Sessions(total=total, sessions=listed)

    # Organisation ------------------------------------------------------------------------

    async def get_properties(self) -> str | None:
        """`GET /properties` (SPEC:1709): the organisation's default region."""
        body = await self._call("GET", "/properties", route="/properties")
        return _str(_obj(body.get("properties")).get("defaultRegion"))

    async def update_properties(self, *, default_region: str) -> None:
        """`PATCH /properties` (SPEC:1769). A secret set made without a region lands in the
        default (`fundamentals/secrets.md:100`), where an agent elsewhere cannot use it."""
        await self._call(
            "PATCH",
            "/properties",
            route="/properties",
            json={"defaultRegion": _segment(default_region, "region")},
        )

    async def list_regions(self) -> tuple[Region, ...]:
        """`GET /regions` (SPEC:1983)."""
        body = await self._call("GET", "/regions", route="/regions")
        rows = body.get("regions")
        if not isinstance(rows, list):
            raise unreadable_answer("a Pipecat Cloud region list without its regions")
        found: list[Region] = []
        for row in rows:
            code = _str(_obj(row).get("code"))
            if code is None:
                continue
            arches = row.get("supported_architectures")
            found.append(
                Region(
                    code=code,
                    name=_str(row.get("display_name")) or code,
                    architectures=tuple(a for a in arches if isinstance(a, str))
                    if isinstance(arches, list)
                    else (),
                    self_hosted=_bool(row.get("self_hosted")) is True,
                )
            )
        return tuple(found)

    # Secrets -------------------------------------------------------------------------------

    async def upsert_secret_set(self, name: str, *, region: str, values: dict[str, str]) -> None:
        """`PUT /secrets/{setName}` (SPEC:2082), form (a). Answered 202: the set is
        provisioned afterwards, `pending` then `ready`, and a deploy before `ready` is refused
        (`fundamentals/secrets.md:64-96`). A 409 is a concurrent change, to be retried."""
        await self._call(
            "PUT",
            f"/secrets/{_segment(name, 'secret set name')}",
            route="/secrets/{setName}",
            json={
                "secrets": [{"secretKey": k, "secretValue": v} for k, v in values.items()],
                "region": region,
            },
        )

    async def get_secret_set(self, name: str) -> SecretSet:
        """`GET /secrets/{setName}` (SPEC:2361)."""
        body = await self._call(
            "GET", f"/secrets/{_segment(name, 'secret set name')}", route="/secrets/{setName}"
        )
        keys = body.get("secrets")
        return SecretSet(
            name=name,
            region=_str(body.get("region")),
            status=_secret_status(body.get("status")),
            keys=tuple(
                field
                for field in (_str(_obj(row).get("fieldName")) for row in keys)
                if field is not None
            )
            if isinstance(keys, list)
            else (),
            error=redact_text(body["errorMessage"]) if _str(body.get("errorMessage")) else None,
        )

    async def list_secret_sets(self) -> tuple[SecretSetSummary, ...]:
        """`GET /secrets` (SPEC:2588)."""
        body = await self._call("GET", "/secrets", route="/secrets")
        rows = body.get("sets")
        if not isinstance(rows, list):
            raise unreadable_answer("a Pipecat Cloud secret-set list without its sets")
        return tuple(
            SecretSetSummary(
                name=name,
                kind=_str(_obj(row).get("type")),
                region=_str(_obj(row).get("region")),
                status=_str(_obj(row).get("status")),
            )
            for row in rows
            if (name := _str(_obj(row).get("name"))) is not None
        )


def _session_id(value: str) -> str:
    if not _UUID_RE.fullmatch(value):
        raise ProblemError(
            kind="validation",
            code="pipecat_cloud_bad_session",
            title="That is not a session id",
            detail="A Pipecat Cloud session id is a UUID.",
        )
    return value


def pipecat_cloud(client: httpx.AsyncClient | None = None) -> PipecatCloud:
    """The client for the deployment's current settings."""
    return PipecatCloud(get_settings(), client)


# --- the loop's secret set -----------------------------------------------------------------------

#: How long a pushed set is waited on before the redeploy. Provisioning is asynchronous and its
#: duration is not documented (`fundamentals/secrets.md:64-96`); past this the push is retried.
SECRET_READY_TRIES: Final = 10
SECRET_READY_WAIT_S: Final = 3.0


class LoopNotRestartedError(ProblemError):
    """The set holds the new secret and the running loop still holds the old one."""

    def __init__(self, refused: ProblemError) -> None:
        super().__init__(
            kind=refused.kind,
            code="pipecat_cloud_loop_not_restarted",
            title="The call loop was not restarted",
            detail="The secret is saved on Pipecat Cloud, but the loop was not restarted "
            f"({refused.code}), so it still holds the old one.",
            remediation="Redeploy the agent in Pipecat Cloud, or sync again.",
        )


async def _agent_exists(cloud: PipecatCloud, agent: str) -> bool:
    try:
        await cloud.get_service(agent)
    except ProblemError as exc:
        return not (isinstance(exc, EngineRejectedError) and exc.object_absent)
    return True


async def _restarted(cloud: PipecatCloud, agent: str) -> AgentStatus | None:
    try:
        return await cloud.update_service(agent, force_redeploy=True)
    except EngineRejectedError as exc:
        # Their 404 is "Agent or referenced secret not found" (SPEC `updateService`), so the agent
        # itself is asked for before its absence is believed.
        if exc.object_absent and not await _agent_exists(cloud, agent):
            return None
        raise LoopNotRestartedError(exc) from exc
    except ProblemError as exc:
        raise LoopNotRestartedError(exc) from exc


async def push_loop_secrets(
    cloud: PipecatCloud,
    cfg: Settings,
    *,
    token: str,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> AgentStatus | None:
    """Write `WORKER_API_BASE_URL` and `WORKER_API_TOKEN` into the loop's secret set, wait for
    it to be `ready`, and force a new version of the agent: a new secret value alone replaces
    no running instance (`fundamentals/deploy.md:181`). Running sessions keep the old secret
    until they end (`:167`), and our API takes only the current one
    (`worker/voice_service.py`), so a call in progress during a rotation cannot report: rotate
    between calls (`runbooks/voice-worker.md`). Raises `pipecat_cloud_secret_pending`
    (transient) while the set is still provisioning, so the job comes back for it.

    None when the set is written and there is no agent yet: the one made next reads it. A set
    written for a loop that then would not restart is `LoopNotRestartedError`."""
    where = deployment(cfg)
    base = (cfg.engine_actions_base_url or "").rstrip("/")
    if not base.startswith("https://"):
        raise ProblemError(
            kind="dependency",
            code="pipecat_cloud_api_address_missing",
            title="Our API's public address is not saved",
            detail="The call loop on Pipecat Cloud reaches our API at ENGINE_ACTIONS_BASE_URL, "
            "which is not a secure web address.",
            remediation="Save our API's public secure address, then sync again.",
        )
    name = cfg.pipecat_cloud_env_set
    await cloud.upsert_secret_set(
        name,
        region=where.region,
        values={"WORKER_API_BASE_URL": base, "WORKER_API_TOKEN": token},
    )
    for _ in range(SECRET_READY_TRIES):
        held = await cloud.get_secret_set(name)
        if held.status == "ready":
            return await _restarted(cloud, where.agent)
        if held.status == "failed":
            raise ProblemError(
                kind="dependency",
                code="pipecat_cloud_secret_failed",
                title="Pipecat Cloud could not take the loop's secret",
                detail=f"Pipecat Cloud says the secret set failed: {held.error or 'no reason'}.",
                remediation="Check the set in Pipecat Cloud's dashboard, then sync again.",
            )
        await sleep(SECRET_READY_WAIT_S)
    raise ProblemError(
        kind="transient",
        code="pipecat_cloud_secret_pending",
        title="Pipecat Cloud is still taking the loop's secret",
        detail="The secret set is not ready yet, so the agent was not redeployed.",
        remediation="It is tried again shortly.",
    )


__all__ = [
    "LOG_LINES_MAX",
    "PRIVATE_BASE",
    "SECRET_READY_TRIES",
    "SECRET_READY_WAIT_S",
    "AgentHealth",
    "AgentStatus",
    "AgentSummary",
    "Deployment",
    "LogLine",
    "LoopNotRestartedError",
    "PipecatCloud",
    "Region",
    "SecretSet",
    "SecretSetStatus",
    "SecretSetSummary",
    "Session",
    "Sessions",
    "deployment",
    "pipecat_cloud",
    "push_loop_secrets",
    "runs_on_pipecat_cloud",
    "uses_pipecat_cloud",
]
