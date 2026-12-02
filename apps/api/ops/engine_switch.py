"""Switching the voice engine: is the next one ready, what would move, and the run (D-1097).

Switching is two things that must not be confused. The SELECTION (`ENGINE`) decides where new
work goes and takes effect at once. MOVING is one agent at a time, by a resumable walk
(`workers/engine_switch`): each agent, with its lines and running campaigns, is made on the new
engine, read back, and only then swapped, so an agent not moved yet goes on answering and
calling from the old one and a failure leaves it there. Switching back is the same thing in the
other direction, at any moment, a half-finished switch included.

Nothing here switches by itself. A selected engine that is down raises the alarms it always did
and the screen shows which other one is ready; a person decides.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal, cast, get_args
from uuid import UUID

from calevate_shared.carrier import ENGINE_NUMBER_PROVIDER
from calevate_shared.config import OWN_KEY_ENGINES, EngineName, Settings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.engine_voices import choose_voice_here
from apps.api.agents.hosted_voices import (
    HostedVoiceRow,
    offered_hosted_voices,
    speaks_here,
)
from apps.api.agents.own_model import OWN_MODEL_PROVIDER
from apps.api.billing.engine_minutes import ATTESTED_MINUTE_ENGINES, attested_rate_keys
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings, is_public_callback_base
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import engine_named, on_engine
from apps.api.engine.acting import handle_pattern
from apps.api.engine.dial_lines import ENGINE_LINE_HORIZON
from apps.api.engine.own_stack import missing_own_keys
from apps.api.ops.model_pricing import in_call_permitted_providers
from apps.api.reliability.service import enqueue_outbox

log = get_logger(__name__)

#: The walk, and one agent of it asked for again.
MOVE_AGENTS_JOB: Final = "move_agents_to_engine"
MOVE_AGENT_JOB: Final = "move_agent_to_engine"

#: An operator's name for each engine. Never on a client's screen (D-679).
ENGINE_LABELS: Final[dict[str, str]] = (
    {"thinnest": "ThinnestAI"}
    | {"bolna": "Bolna"}
    | {"pipecat": "Our own call loop"}
    | {"fake": "Test engine"}
)
#: Rows listed in the preview and in a run's failures. Counts are exact.
PREVIEW_LIST_MAX: Final = 200

CheckCode = Literal[
    "engine_key",
    "own_keys",
    "speech_data_use",
    "carrier",
    "stream_address",
    "callback_address",
    "price",
    "voices",
]
RunStatus = Literal["running", "paused", "done", "cancelled"]


@dataclass(frozen=True, slots=True)
class Check:
    """One thing the engine needs before it can be switched to, and where to fix it."""

    code: CheckCode
    label: str
    ok: bool
    #: What is missing, in plain words; None when it is there.
    missing: str | None = None
    #: The console setting or screen that fixes it.
    fix_path: str | None = None


@dataclass(frozen=True, slots=True)
class EngineReadiness:
    engine: EngineName
    label: str
    checks: tuple[Check, ...]

    @property
    def ready(self) -> bool:
        return all(check.ok for check in self.checks)


def switchable_engines() -> tuple[EngineName, ...]:
    """Every real engine; the fake too only where it is the one running, so a local stack can
    show the screen."""
    selected = get_settings().engine
    return tuple(n for n in get_args(EngineName) if n != "fake" or selected == "fake")


_CARRIER_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    "plivo": ("plivo_auth_id", "plivo_auth_token"),
    "exotel": ("exotel_account_sid", "exotel_api_key", "exotel_api_token", "exotel_flow_id"),
}
#: Settings an operator reads by a plain name on this screen.
_FIELD_WORDS: Final[dict[str, str]] = {
    "sarvam_voice_api_key": "the Sarvam key",
    "gemini_api_key": "the Gemini key",
    "cartesia_api_key": "the Cartesia key",
    "plivo_auth_id": "the Plivo account id",
    "plivo_auth_token": "the Plivo token",
    "exotel_account_sid": "the Exotel account id",
    "exotel_api_key": "the Exotel key",
    "exotel_api_token": "the Exotel token",
    "exotel_flow_id": "the Exotel answering flow",
    "voice_worker_stream_url": "the call loop's address",
    "voice_worker_api_token": "the call loop's shared secret",
}


def _unset(cfg: Settings, fields: Sequence[str]) -> list[str]:
    return [name for name in fields if not str(getattr(cfg, name) or "").strip()]


def _named(fields: Sequence[str]) -> str | None:
    words = [_FIELD_WORDS.get(name, name) for name in fields]
    if not words:
        return None
    if len(words) == 1:
        return f"Missing {words[0]}."
    return f"Missing {', '.join(words[:-1])} and {words[-1]}."


_VOICE_SETTINGS: Final = "/admin/ops/config?section=voice-engine"


async def readiness(session: AsyncSession, engine: EngineName) -> EngineReadiness:
    """Everything a switch to `engine` needs, each thing named whether or not it is there."""
    cfg = get_settings()
    checks: list[Check] = []

    if engine == "pipecat":
        carrier = _unset(cfg, _CARRIER_FIELDS[cfg.carrier])
        checks.append(
            Check(
                "carrier",
                "Phone carrier",
                ok=not carrier,
                missing=_named(carrier),
                fix_path=_VOICE_SETTINGS,
            )
        )
        stream = _unset(cfg, ("voice_worker_stream_url", "voice_worker_api_token"))
        checks.append(
            Check(
                "stream_address",
                "Call loop running",
                ok=not stream,
                missing=_named(stream),
                fix_path=_VOICE_SETTINGS,
            )
        )
    else:
        held = engine_named(engine).holds_credentials()
        checks.append(
            Check(
                "engine_key",
                "Account key",
                ok=held,
                missing=None if held else f"Missing the {ENGINE_LABELS[engine]} key.",
                fix_path=_VOICE_SETTINGS,
            )
        )

    if engine in OWN_KEY_ENGINES:
        keys = [*missing_own_keys(), *_unset(cfg, ("cartesia_api_key",))]
        checks.append(
            Check(
                "own_keys",
                "Hearing, thinking and voice keys",
                ok=not keys,
                missing=_named(keys),
                fix_path=_VOICE_SETTINGS,
            )
        )

    if engine in OWN_KEY_ENGINES or (engine == "thinnest" and cfg.thinnest_own_model):
        # Every call there sends what the caller says to our Google account (D-839).
        permitted = OWN_MODEL_PROVIDER in await in_call_permitted_providers(session)
        checks.append(
            Check(
                "speech_data_use",
                "What Google may do with callers' speech",
                ok=permitted,
                missing=None
                if permitted
                else "Nobody has confirmed that our Google account does not train on it.",
                fix_path="/admin/ops/config?section=language-models&panel=in_call_data_use",
            )
        )

    addresses_ok = cfg.app_env == "local" or (
        is_public_callback_base(cfg.webhook_base_url)
        and is_public_callback_base(cfg.engine_actions_base_url)
    )
    checks.append(
        Check(
            "callback_address",
            "Our address for call results",
            ok=addresses_ok,
            missing=None if addresses_ok else "The addresses calls report to are not public yet.",
            fix_path=_VOICE_SETTINGS,
        )
    )

    with on_engine(engine):
        voices = await offered_hosted_voices(session)
    has_clear = any(row.source == "engine" for row in voices)
    if engine != "fake":
        wanted = {row.rate_key for row in voices}
        attested = (
            await attested_rate_keys(session, engine=engine, at=datetime.now(UTC))
            if engine in ATTESTED_MINUTE_ENGINES
            else frozenset()
        )
        priced = bool(wanted) and wanted <= set(attested)
        checks.append(
            Check(
                "price",
                "Price per minute",
                ok=priced,
                missing=None if priced else "The price we pay per minute is not recorded yet.",
                fix_path="/admin/ops/config?section=voice-engine",
            )
        )
        checks.append(
            Check(
                "voices",
                "Clear voices switched on",
                ok=has_clear,
                missing=None if has_clear else "No Clear voice is switched on for it.",
                fix_path="/admin/ops/voices",
            )
        )
    return EngineReadiness(engine=engine, label=ENGINE_LABELS[engine], checks=tuple(checks))


# --- what would move -------------------------------------------------------------------

#: Agents still on another engine than `:to`: a route in use, not one left behind.
_TO_MOVE_SQL: Final = text(
    "SELECT DISTINCT tenant_id, agent_id FROM engine_agent_routes "
    "WHERE active AND left_at IS NULL AND engine <> :to ORDER BY tenant_id, agent_id"
)
_AGENTS_SQL: Final = text(
    "SELECT a.id, a.name, a.language_primary, a.engine_voice_id, "
    "(SELECT count(*) FROM inbound_lines l WHERE l.agent_id = a.id AND l.archived_at IS NULL "
    "AND l.published_at IS NOT NULL), "
    "(SELECT count(*) FROM campaigns c WHERE c.agent_id = a.id AND c.archived_at IS NULL "
    "AND c.status IN ('running', 'paused')), o.name FROM agents a "
    "JOIN organizations o ON o.id = a.tenant_id WHERE a.id = ANY(:ids) "
    "AND a.status IN ('live', 'paused') AND a.deleted_at IS NULL AND a.archived_at IS NULL "
    "ORDER BY a.created_at, a.id"
)
#: Numbers in use that another engine holds, with who answers them.
_NUMBERS_SQL: Final = text(
    "SELECT n.id, n.e164, n.provider, a.name, l.name, o.name FROM phone_numbers n "
    "JOIN organizations o ON o.id = n.tenant_id LEFT JOIN agents a ON a.id = n.agent_id "
    "LEFT JOIN inbound_lines l ON l.id = n.inbound_line_id AND l.archived_at IS NULL "
    "WHERE n.released_at IS NULL AND n.provider = ANY(:elsewhere) "
    "AND (n.agent_id IS NOT NULL OR l.id IS NOT NULL) ORDER BY n.created_at, n.id"
)


@dataclass(frozen=True, slots=True)
class AgentToMove:
    tenant_id: UUID
    client: str
    agent_id: UUID
    agent: str
    lines: int
    campaigns: int
    #: The voice it speaks now and the one it would speak, when that changes.
    voice: str | None = None
    new_voice: str | None = None
    #: Why this agent could not be moved as things stand.
    blocked: str | None = None


@dataclass(frozen=True, slots=True)
class NumberLeft:
    """A number the next engine cannot answer, because the engine being left holds it."""

    number_id: UUID
    tenant_id: UUID
    client: str
    e164: str
    held_by: str
    answered_by: str | None


@dataclass(frozen=True, slots=True)
class SwitchPreview:
    to: EngineName
    agents: tuple[AgentToMove, ...]
    agents_total: int
    numbers: tuple[NumberLeft, ...]
    numbers_total: int
    #: Outbound calls running on the engine being left; they finish there.
    calls_running: int


async def _voice_change(
    session: AsyncSession,
    *,
    to: EngineName,
    agent_id: UUID,
    voice_id: str | None,
    language: str,
    names: dict[str, HostedVoiceRow],
) -> tuple[str | None, str | None, str | None]:
    """`(voice, new voice, why blocked)` for one agent moving to `to`."""
    if voice_id is None:
        return None, None, "It has no voice chosen."
    if speaks_here(to, voice_id):
        return None, None, None
    was = names[voice_id].label if voice_id in names else None
    try:
        chosen = await choose_voice_here(
            session, agent_id=agent_id, voice_id=voice_id, language=language
        )
    except ProblemError as refused:
        return was, None, refused.detail
    return was, names[chosen].label if chosen in names else None, None


async def preview(to: EngineName) -> SwitchPreview:
    """What a switch to `to` would do, changing nothing. Each client's rows are read in its own
    session."""
    from apps.api.agents.hosted_voices import list_hosted_voices

    async with untenanted_session() as session:
        rows = (await session.execute(_TO_MOVE_SQL, {"to": to})).all()
        names = {row.voice_id: row for row in await list_hosted_voices(session, scope="all")}
        running = 0
        for name in switchable_engines():
            if name != to:
                running += int(
                    (
                        await session.execute(
                            text(
                                "SELECT outbound_lines_on_engine(:handles, "
                                "make_interval(secs => :horizon))"
                            ),
                            {
                                "handles": handle_pattern(name),
                                "horizon": ENGINE_LINE_HORIZON.total_seconds(),
                            },
                        )
                    ).scalar_one()
                )
    by_tenant: dict[UUID, list[UUID]] = {}
    for tenant_id, agent_id in rows:
        by_tenant.setdefault(UUID(str(tenant_id)), []).append(UUID(str(agent_id)))
    elsewhere = [p for e, p in ENGINE_NUMBER_PROVIDER.items() if e != to]
    agents: list[AgentToMove] = []
    numbers: list[NumberLeft] = []
    for tenant_id, ids in by_tenant.items():
        with on_engine(to):
            async with tenant_session(tenant_id) as session:
                for row in (await session.execute(_AGENTS_SQL, {"ids": ids})).all():
                    was, now, blocked = await _voice_change(
                        session,
                        to=to,
                        agent_id=UUID(str(row[0])),
                        voice_id=row[3],
                        language=str(row[2]),
                        names=names,
                    )
                    agents.append(
                        AgentToMove(
                            tenant_id=tenant_id,
                            client=str(row[6]),
                            agent_id=UUID(str(row[0])),
                            agent=str(row[1]),
                            lines=int(row[4]),
                            campaigns=int(row[5]),
                            voice=was,
                            new_voice=now,
                            blocked=blocked,
                        )
                    )
                for row in (await session.execute(_NUMBERS_SQL, {"elsewhere": elsewhere})).all():
                    numbers.append(
                        NumberLeft(
                            number_id=UUID(str(row[0])),
                            tenant_id=tenant_id,
                            client=str(row[5]),
                            e164=str(row[1]),
                            held_by=ENGINE_LABELS.get(str(row[2]), str(row[2])),
                            answered_by=row[4] or row[3],
                        )
                    )
    return SwitchPreview(
        to=to,
        # What needs a person first.
        agents=tuple(sorted(agents, key=lambda a: a.blocked is None)[:PREVIEW_LIST_MAX]),
        agents_total=len(agents),
        numbers=tuple(numbers[:PREVIEW_LIST_MAX]),
        numbers_total=len(numbers),
        calls_running=running,
    )


# --- the run ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Failure:
    tenant_id: UUID
    agent_id: UUID
    agent: str | None
    code: str
    detail: str | None
    at: datetime


@dataclass(frozen=True, slots=True)
class Run:
    id: UUID
    from_engine: EngineName
    to_engine: EngineName
    status: RunStatus
    total: int
    moved: int
    failures: tuple[Failure, ...]
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None


_RUN_COLUMNS: Final = (
    "id, from_engine, to_engine, status, total, moved, failures, created_at, updated_at, "
    "finished_at"
)


def _run(row: Any) -> Run:
    return Run(
        id=UUID(str(row[0])),
        from_engine=cast("EngineName", row[1]),
        to_engine=cast("EngineName", row[2]),
        status=cast("RunStatus", row[3]),
        total=int(row[4]),
        moved=int(row[5]),
        failures=tuple(
            Failure(
                tenant_id=UUID(str(f["tenant_id"])),
                agent_id=UUID(str(f["agent_id"])),
                agent=f.get("agent_name"),
                code=str(f["code"]),
                detail=f.get("detail"),
                at=datetime.fromisoformat(str(f["at"])),
            )
            for f in sorted(row[6], key=lambda f: str(f["at"]), reverse=True)
        ),
        created_at=row[7],
        updated_at=row[8],
        finished_at=row[9],
    )


async def latest_run(session: AsyncSession) -> Run | None:
    """The open run, else the newest one."""
    row = (
        await session.execute(
            text(
                f"SELECT {_RUN_COLUMNS} FROM engine_switch_runs "
                "ORDER BY status IN ('running', 'paused') DESC, created_at DESC LIMIT 1"
            )
        )
    ).first()
    return None if row is None else _run(row)


@dataclass(frozen=True, slots=True)
class Standing:
    """Where the agents are now, per engine, and what is left to clear up."""

    engine: EngineName
    agents: int
    #: Engine agents left answering numbers this engine holds, or waiting for a call to end.
    left_behind: int


async def standing(session: AsyncSession) -> list[Standing]:
    rows = await session.execute(
        text(
            "SELECT engine, count(DISTINCT agent_id) FILTER (WHERE left_at IS NULL), "
            "count(*) FILTER (WHERE left_at IS NOT NULL) FROM engine_agent_routes "
            "WHERE active GROUP BY engine ORDER BY engine"
        )
    )
    return [
        Standing(engine=cast("EngineName", row[0]), agents=int(row[1]), left_behind=int(row[2]))
        for row in rows.all()
        if row[0] in get_args(EngineName)
    ]


async def open_run(
    session: AsyncSession, *, from_engine: EngineName, to: EngineName, requested_by: uuid.UUID
) -> Run:
    """Start moving agents to `to`, in the transaction that selects it. An open run is called
    off first, whichever way it was going: the walk always moves to the engine selected last,
    so changing one's mind half way, or going back, is this same call."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('engine-switch', 0))")
    )
    await session.execute(
        text(
            "UPDATE engine_switch_runs SET status = 'cancelled', finished_at = now(), "
            "lease_until = NULL, updated_at = now() WHERE status IN ('running', 'paused')"
        )
    )
    total = len((await session.execute(_TO_MOVE_SQL, {"to": to})).all())
    row = (
        await session.execute(
            text(
                "INSERT INTO engine_switch_runs (id, from_engine, to_engine, status, total, "
                "requested_by) VALUES (:id, :from, :to, 'running', :total, :by) "
                f"RETURNING {_RUN_COLUMNS}"
            ),
            {
                "id": uuid.uuid4(),
                "from": from_engine,
                "to": to,
                "total": total,
                "by": requested_by,
            },
        )
    ).one()
    run = _run(row)
    await queue_walk(session, run.id)
    log.warning("engine_switch_started", extra={"from": from_engine, "to": to, "agents": total})
    return run


async def queue_walk(session: AsyncSession, run_id: UUID) -> None:
    await enqueue_outbox(session, job=MOVE_AGENTS_JOB, payload={"run_id": str(run_id)})


async def set_paused(session: AsyncSession, *, paused: bool) -> Run:
    """Stop moving agents, or go on. Both engines keep every agent they have working."""
    row = (
        await session.execute(
            text(
                "UPDATE engine_switch_runs SET status = :to, lease_until = NULL, "
                f"updated_at = now() WHERE status = :from RETURNING {_RUN_COLUMNS}"
            ),
            {
                "to": "paused" if paused else "running",
                "from": "running" if paused else "paused",
            },
        )
    ).first()
    if row is None:
        raise ProblemError.conflict(
            "engine_switch_not_open",
            "There is no switch to pause." if paused else "There is no paused switch.",
            remediation="Reload this page to see where the switch is.",
        )
    run = _run(row)
    if not paused:
        await queue_walk(session, run.id)
    return run


async def retry_failed(session: AsyncSession, *, agent_id: UUID | None) -> int:
    """Try the agents that could not be moved again: one, or all of them. Their old engine has
    been answering for them meanwhile. Returns how many were queued."""
    run = await latest_run(session)
    if run is None or run.status == "cancelled":
        raise ProblemError.conflict(
            "engine_switch_not_open",
            "There is no switch to try again.",
            remediation="Reload this page to see where the switch is.",
        )
    wanted = [f for f in run.failures if agent_id is None or f.agent_id == agent_id]
    for failure in wanted:
        await enqueue_outbox(
            session,
            job=MOVE_AGENT_JOB,
            payload={
                "run_id": str(run.id),
                "tenant_id": str(failure.tenant_id),
                "agent_id": str(failure.agent_id),
            },
        )
    return len(wanted)


__all__ = [
    "ENGINE_LABELS",
    "MOVE_AGENTS_JOB",
    "MOVE_AGENT_JOB",
    "PREVIEW_LIST_MAX",
    "AgentToMove",
    "Check",
    "EngineReadiness",
    "Failure",
    "NumberLeft",
    "Run",
    "Standing",
    "SwitchPreview",
    "latest_run",
    "open_run",
    "preview",
    "queue_walk",
    "readiness",
    "retry_failed",
    "set_paused",
    "standing",
    "switchable_engines",
]
