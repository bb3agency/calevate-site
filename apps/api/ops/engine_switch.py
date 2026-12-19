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

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal, cast, get_args
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import OWN_KEY_ENGINES, EngineName, Settings
from whyb_shared.languages import find_language

from apps.api.agents.engine_voices import choose_voice_here, keeps_voice
from apps.api.agents.hosted_voices import (
    HostedVoiceRow,
    offered_hosted_voices,
)
from apps.api.agents.llm_models import (
    NO_ATTESTED_PRICE_REASON,
    NO_CREDENTIAL_REASON,
    unofferable_reason,
)
from apps.api.agents.own_model import OWN_MODEL_PROVIDER, own_model_label
from apps.api.billing.engine_minutes import (
    ATTESTED_MINUTE_ENGINES,
    CARRIER_RATE_KEY,
    attested_minute_prices,
    clear_rate_key,
)
from apps.api.campaigns.new_numbers import ToMove, clients_to_move
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import engine_not_chosen, get_settings, is_public_callback_base
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.engine import engine_named, on_engine
from apps.api.engine.acting import handle_pattern
from apps.api.engine.dial_lines import ENGINE_LINE_HORIZON
from apps.api.engine.own_stack import missing_own_keys
from apps.api.ops.model_pricing import in_call_permitted_providers
from apps.api.ops.trial_number import trial_number_held
from apps.api.reliability.service import enqueue_outbox
from apps.api.retrieval.embedding import embedding_leg, embedding_price_is_billable

log = get_logger(__name__)

#: The walk, and one agent of it asked for again.
MOVE_AGENTS_JOB: Final = "move_agents_to_engine"
MOVE_AGENT_JOB: Final = "move_agent_to_engine"

#: An operator's name for each engine. Never on a client's screen (D-679).
ENGINE_LABELS: Final[dict[str, str]] = (
    {"bolna": "Bolna"} | {"pipecat": "Our own call loop"} | {"fake": "Test engine"}
)
#: The longest a preview or a one-agent trial waits for the engine's own voice list.
VOICE_READ_S: Final = 10

CheckCode = Literal[
    "engine_key",
    "own_keys",
    "speech_data_use",
    "language_model",
    "carrier",
    "stream_address",
    "callback_address",
    "meaning_search",
    "price",
    "voices",
]
#: A check whose fix is more than keys and settings, with a panel of its own on the set-up page.
CheckPanel = Literal["data_use", "meaning_search", "model_price", "price", "voices"]
RunStatus = Literal["running", "paused", "done", "cancelled"]


@dataclass(frozen=True, slots=True)
class Check:
    """One thing the engine needs before it can be switched to, and everything that fixes it."""

    code: CheckCode
    label: str
    ok: bool
    #: What is missing, in plain words; None when it is there.
    missing: str | None = None
    #: The stored keys and the settings this step is made of, by field name, in the order an
    #: operator fills them in.
    credentials: tuple[str, ...] = ()
    settings: tuple[str, ...] = ()
    panel: CheckPanel | None = None
    #: The model a `model_price` panel prices.
    model: str | None = None
    #: The phone carrier needs our answer address pasted into its own console.
    gives_address: bool = False
    #: Worth doing and never in the way: the engine runs calls without it.
    optional: bool = False


@dataclass(frozen=True, slots=True)
class EngineReadiness:
    engine: EngineName
    label: str
    checks: tuple[Check, ...]

    @property
    def ready(self) -> bool:
        return all(check.ok or check.optional for check in self.checks)


def switchable_engines() -> tuple[EngineName, ...]:
    """Every real engine; the fake too only where it is the one running, so a local stack can
    show the screen. Never in production, where it means that none was chosen."""
    cfg = get_settings()
    fake_runs = cfg.engine == "fake" and not engine_not_chosen(cfg)
    return tuple(n for n in get_args(EngineName) if n != "fake" or fake_runs)


_CARRIER_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    "plivo": ("plivo_auth_id", "plivo_auth_token"),
    "exotel": ("exotel_account_sid", "exotel_api_key", "exotel_api_token", "exotel_flow_id"),
}
#: Settings an operator reads by a plain name on this screen.
_FIELD_WORDS: Final[dict[str, str]] = {
    "sarvam_voice_api_key": "the Sarvam key",
    "gemini_api_key": "the Gemini key",
    "cartesia_api_key": "the Cartesia key",
    "gnani_api_key": "the Gnani key",
    "plivo_auth_id": "the Plivo account id",
    "plivo_auth_token": "the Plivo token",
    "exotel_account_sid": "the Exotel account id",
    "exotel_api_key": "the Exotel key",
    "exotel_api_token": "the Exotel token",
    "exotel_flow_id": "the Exotel answering flow",
    "voice_worker_stream_url": "the call loop's address",
    "voice_worker_api_token": "the call loop's shared secret",
    "voice_worker_service_host": "the call loop's Pipecat Cloud name",
    "pipecat_cloud_private_key": "the Pipecat Cloud private key",
}


def loop_fields(cfg: Settings) -> tuple[str, ...]:
    """What the loop cannot take a call without, where the console says it runs.

    Not Pipecat Cloud's private key: calls run without it, and only the capacity and the ops
    panel go unread, which `pipecat_cloud_key_missing` reports on its own (DEPLOYMENT.md §4f)."""
    if cfg.voice_worker_runs_on == "pipecat_cloud":
        return ("voice_worker_stream_url", "voice_worker_api_token", "voice_worker_service_host")
    return ("voice_worker_stream_url", "voice_worker_api_token")


def _unset(cfg: Settings, fields: Sequence[str]) -> list[str]:
    return [name for name in fields if not str(getattr(cfg, name) or "").strip()]


def _named(fields: Sequence[str]) -> str | None:
    words = [_FIELD_WORDS.get(name, name) for name in fields]
    if not words:
        return None
    if len(words) == 1:
        return f"Missing {words[0]}."
    return f"Missing {', '.join(words[:-1])} and {words[-1]}."


#: What each carrier's step is made of. The carrier itself is chosen first.
_CARRIER_STEP: Final[dict[str, tuple[tuple[str, ...], tuple[str, ...]]]] = {
    "plivo": (
        ("plivo_auth_token",),
        (
            "carrier",
            "plivo_auth_id",
            "plivo_balance_currency",
            "plivo_charge_currency",
            "plivo_rent_currency",
            "plivo_inr_per_usd",
            "plivo_balance_warning",
            "plivo_balance_critical",
            "carrier_charge_tolerance_pct",
        ),
    ),
    "exotel": (
        ("exotel_api_key", "exotel_api_token"),
        (
            "carrier",
            "exotel_account_sid",
            "exotel_api_host",
            "exotel_flow_id",
            "exotel_flow_transfers",
        ),
    ),
}
#: Each vendor engine's own account: its key where the console stores it, and its settings.
_ACCOUNT_STEP: Final[dict[str, tuple[tuple[str, ...], tuple[str, ...]]]] = {
    "bolna": (("bolna_api_key",), ("bolna_telephony_provider", "bolna_max_concurrent_calls")),
}


def gives_address(cfg: Settings, engine: EngineName) -> bool:
    """Must an operator paste our answer address into the carrier's console? Plivo is told it
    through its API; Exotel's answering flow is made by hand (`runbooks/carriers.md`)."""
    return engine == "pipecat" and cfg.carrier == "exotel"


def require_switchable(engine: EngineName) -> None:
    """Refuse moving work to an engine that may not be chosen here. The test double holds
    every credential and has no voices to price, so its readiness passes anywhere: without
    this a switch, or one agent's move, would send real clients' calls to it."""
    if engine not in switchable_engines():
        raise ProblemError.business_rule(
            "engine_not_switchable",
            f"{ENGINE_LABELS[engine]} cannot carry real calls.",
            remediation="Choose one of the engines offered on this screen.",
        )


def require_ready(found: EngineReadiness) -> None:
    """Refuse an act that needs the engine ready, naming everything still missing."""
    if not found.ready:
        missing = " ".join(
            c.missing for c in found.checks if not c.ok and c.missing and not c.optional
        )
        raise ProblemError.business_rule(
            "engine_not_ready",
            f"{found.label} is not ready: {missing}",
            remediation="Finish each step of its set-up first.",
        )


def _model_check(cfg: Settings) -> Check:
    """Can the model agents answer with run a call? Publishing refuses one that cannot
    (`own_model.refuse_unofferable_own_model`), so a switch would leave every agent behind."""
    model = cfg.in_call_model_default
    reason = unofferable_reason(model, own_model_call=True)
    name = own_model_label(model).removesuffix(" (our key)")
    missing: str | None = None
    if reason == NO_ATTESTED_PRICE_REASON:
        missing = f"The price of {name} is not recorded yet."
    elif reason == NO_CREDENTIAL_REASON:
        # Only a key saved in the console is read here (`model_pricing.installed_llm_legs`).
        missing = (
            f"{name} needs the Gemini key saved in this console. The server's own does not count."
            if cfg.gemini_api_key
            else f"{name} needs the Gemini key."
        )
    elif reason is not None:
        missing = f"{name} cannot answer calls. Choose another model."
    return Check(
        "language_model",
        "Language model",
        ok=reason is None,
        missing=missing,
        settings=("in_call_model_default",),
        panel="model_price",
        model=model,
    )


def _meaning_check(cfg: Settings) -> Check:
    """Can an agent find an answer said in other words, or in another language? Optional: without
    it a call's search goes by words alone (`worker/in_call_knowledge`), so it never holds a
    switch back, and it is named here because nothing else would say so."""
    priced = embedding_price_is_billable()
    ok = priced and embedding_leg() is not None
    missing = None
    if not ok:
        missing = (
            "The price of Gemini embeddings is not recorded yet, so agents search by words alone."
            if not priced
            else "Searching by meaning needs the Gemini key and the dashboard data use confirmed, "
            "so agents search by words alone."
        )
    return Check(
        "meaning_search",
        "Agents find answers by meaning",
        ok=ok,
        missing=missing,
        panel="meaning_search",
        optional=True,
    )


async def readiness(session: AsyncSession, engine: EngineName) -> EngineReadiness:
    """Everything a switch to `engine` needs, each thing named whether or not it is there."""
    cfg = get_settings()
    checks: list[Check] = []

    if engine == "pipecat":
        carrier = _unset(cfg, _CARRIER_FIELDS[cfg.carrier])
        keys_of, settings_of = _CARRIER_STEP[cfg.carrier]
        checks.append(
            Check(
                "carrier",
                "Phone carrier",
                ok=not carrier,
                missing=_named(carrier),
                credentials=keys_of,
                settings=settings_of,
                gives_address=gives_address(cfg, engine),
            )
        )
        stream = _unset(cfg, loop_fields(cfg))
        checks.append(
            Check(
                "stream_address",
                "Where our call loop runs",
                ok=not stream,
                missing=_named(stream),
                credentials=("voice_worker_api_token", "pipecat_cloud_private_key"),
                settings=(
                    "voice_worker_runs_on",
                    "voice_worker_stream_url",
                    "voice_worker_service_host",
                    "voice_worker_standby_url",
                    "voice_worker_stand_in",
                    "pipecat_cloud_env_set",
                    "pipecat_max_concurrent_calls",
                    "own_loop_places_per_business_pct",
                    "hand_over_max_minutes",
                    "voice_server_disk_percent",
                    "voice_server_steal_percent",
                    "voice_server_certificate_days",
                ),
            )
        )
    else:
        held = engine_named(engine).holds_credentials()
        keys_of, settings_of = _ACCOUNT_STEP.get(engine, ((), ()))
        checks.append(
            Check(
                "engine_key",
                "Account key",
                ok=held,
                missing=None if held else f"Missing the {ENGINE_LABELS[engine]} key.",
                credentials=keys_of,
                settings=settings_of,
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
                credentials=(
                    "sarvam_voice_api_key",
                    "gemini_api_key",
                    "cartesia_api_key",
                    # Optional, so never named as missing: only our own loop speaks with Gnani.
                    *(("gnani_api_key",) if engine == "pipecat" else ()),
                ),
            )
        )

    if engine in OWN_KEY_ENGINES:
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
                panel="data_use",
            )
        )
        checks.append(_model_check(cfg))
        checks.append(_meaning_check(cfg))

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
            settings=("webhook_base_url", "engine_actions_base_url"),
        )
    )

    with on_engine(engine):
        voices = await offered_hosted_voices(session, tenant_id=None)
    has_clear = any(row.source == "engine" for row in voices)
    if engine != "fake":
        # Clear is sold on every engine, so its price is wanted before any voice is on offer.
        wanted: set[str] = {clear_rate_key(engine)} | {row.rate_key for row in voices}
        attested = (
            set(await attested_minute_prices(session, engine=engine, at=datetime.now(UTC)))
            if engine in ATTESTED_MINUTE_ENGINES
            else set()
        )
        minute_priced = wanted <= attested
        # On our own keys a call put through to a person holds our phone line after the agent
        # left, and without the line's price that call is metered with no cost at all
        # (`engine_minutes.engine_minute_cost`, `transferred`).
        line_priced = engine not in OWN_KEY_ENGINES or CARRIER_RATE_KEY in attested
        priced = minute_priced and line_priced
        checks.append(
            Check(
                "price",
                "Price per minute",
                ok=priced,
                missing=None
                if priced
                else "The price we pay per minute is not recorded yet."
                if not minute_priced
                else "The phone line's own price per minute is not recorded yet.",
                panel="price",
            )
        )
        checks.append(
            Check(
                "voices",
                "Clear voices switched on",
                ok=has_clear,
                missing=None if has_clear else "No Clear voice is switched on for it.",
                panel="voices",
            )
        )
    return EngineReadiness(engine=engine, label=ENGINE_LABELS[engine], checks=tuple(checks))


# --- what would move -------------------------------------------------------------------

#: An `engine_agent_routes` row naming an agent that works on its engine: in use, not left
#: behind, and not a campaign's old engine agent. That one is kept, unmarked, until its calls
#: have settled, so counting it would show an agent already moved as still to move. A campaign
#: route counts only while no newer route of the same agent exists, so an agent that works
#: through campaigns alone is still found, on the engine its last campaign was published to.
#: Every count and walk of "agents on an engine" filters with this one predicate; it reads the
#: outer row as `engine_agent_routes`, so the query must not alias that table.
AGENT_ON_ENGINE_SQL: Final = (
    "engine_agent_routes.active AND engine_agent_routes.left_at IS NULL "
    "AND (engine_agent_routes.campaign_id IS NULL OR NOT EXISTS (SELECT 1 "
    "FROM engine_agent_routes o WHERE o.agent_id = engine_agent_routes.agent_id AND o.active "
    "AND o.left_at IS NULL AND (o.campaign_id IS NULL OR COALESCE(o.published_at, o.created_at) "
    "> COALESCE(engine_agent_routes.published_at, engine_agent_routes.created_at))))"
)

#: Agents still on another engine than `:to`.
_TO_MOVE_SQL: Final = text(
    "SELECT DISTINCT tenant_id, agent_id FROM engine_agent_routes "
    f"WHERE {AGENT_ON_ENGINE_SQL} AND engine <> :to ORDER BY tenant_id, agent_id"
)
_AGENTS_SELECT: Final = (
    "SELECT a.id, a.name, a.language_primary, a.engine_voice_id, "
    "(SELECT count(*) FROM inbound_lines l WHERE l.agent_id = a.id AND l.archived_at IS NULL "
    "AND l.published_at IS NOT NULL), "
    "(SELECT count(*) FROM campaigns c WHERE c.agent_id = a.id AND c.archived_at IS NULL "
    "AND c.status IN ('running', 'paused')), o.name FROM agents a "
    "JOIN organizations o ON o.id = a.tenant_id WHERE a.id = ANY(:ids) "
    "AND a.status IN ('live', 'paused') AND a.deleted_at IS NULL AND a.archived_at IS NULL "
)
_AGENTS_SQL: Final = text(f"{_AGENTS_SELECT} ORDER BY a.created_at, a.id")
#: Those of them that answer or call from one engine: themselves, on a live line, or for a
#: campaign under way. Binds `:mine`, the pattern of that engine's handles.
_AGENTS_HERE_SQL: Final = text(
    f"{_AGENTS_SELECT} AND (a.engine_agent_ref ~ :mine OR EXISTS (SELECT 1 FROM inbound_lines l "
    "WHERE l.agent_id = a.id AND l.archived_at IS NULL AND l.published_at IS NOT NULL "
    "AND l.engine_agent_ref ~ :mine) OR EXISTS (SELECT 1 FROM campaigns c "
    "WHERE c.agent_id = a.id AND c.archived_at IS NULL AND c.status IN ('running', 'paused') "
    "AND c.engine_agent_ref ~ :mine)) ORDER BY a.created_at, a.id"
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
    #: The new voice's own language and the agent's, when they differ: it speaks the agent's
    #: with another accent, and a voice of the agent's own language is not on offer.
    new_voice_language: str | None = None
    language: str | None = None
    #: Why this agent could not be moved as things stand.
    blocked: str | None = None


@dataclass(frozen=True, slots=True)
class SwitchPreview:
    to: EngineName
    agents: tuple[AgentToMove, ...]
    agents_total: int
    #: Clients with a number `to` cannot use (`campaigns/new_numbers`).
    to_move: ToMove
    #: Outbound calls running on the engine being left; they finish there.
    calls_running: int
    #: The shared trial number, when our account on `to` does not hold it: trial accounts'
    #: test calls stop until one held there is chosen. None when it is held or none is set.
    trial_number_left: str | None


@dataclass(frozen=True, slots=True)
class _VoiceChange:
    was: str | None = None
    now: str | None = None
    blocked: str | None = None
    now_language: str | None = None
    language: str | None = None


def _language_name(tag: str) -> str:
    found = find_language(tag)
    return found.english_name if found else tag


async def _voice_change(
    session: AsyncSession,
    *,
    to: EngineName,
    tenant_id: UUID,
    agent_id: UUID,
    voice_id: str | None,
    language: str,
    names: dict[str, HostedVoiceRow],
) -> _VoiceChange:
    """What happens to one agent's voice when it moves to `to`."""
    if voice_id is None:
        return _VoiceChange(blocked="It has no voice chosen.")
    if await keeps_voice(session, voice_id=voice_id):
        return _VoiceChange()
    was = names[voice_id].label if voice_id in names else None
    try:
        chosen = await choose_voice_here(
            session, tenant_id=tenant_id, agent_id=agent_id, voice_id=voice_id, language=language
        )
    except ProblemError as refused:
        return _VoiceChange(was=was, blocked=refused.detail)
    found = names.get(chosen)
    if found is None:
        return _VoiceChange(was=was)
    own = found.native_language
    if own is None or own == language:
        return _VoiceChange(was=was, now=found.label)
    return _VoiceChange(
        was=was,
        now=found.label,
        now_language=_language_name(own),
        language=_language_name(language),
    )


async def read_its_voices(to: EngineName) -> None:
    """Read `to`'s own voice list before agents are given voices there. The hourly read may be
    up to an hour behind a key saved today, and each agent on a voice `to` turns out not to
    have is then refused. Not being able to read it stops nothing: the last list stands."""
    from apps.api.agents.hosted_voices import sync_hosted_voices
    from apps.api.engine.catalogue import HostsVoices

    adapter = engine_named(to)
    if not isinstance(adapter, HostsVoices) or adapter.capabilities.is_ours("tts"):
        return
    try:
        async with asyncio.timeout(VOICE_READ_S):
            with on_engine(to):
                async with untenanted_session() as session:
                    await sync_hosted_voices(session, adapter, engine_name=to)
    except Exception as exc:
        log.warning("engine_voices_not_read", extra={"engine": to, "error": type(exc).__name__})


async def preview(to: EngineName) -> SwitchPreview:
    """What a switch to `to` would do, moving nobody. Each client's rows are read in its own
    session."""
    from apps.api.agents.hosted_voices import list_hosted_voices

    await read_its_voices(to)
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
    trial = get_settings().trial_caller_number
    if trial is not None:
        with on_engine(to):
            trial = None if await trial_number_held(trial) else trial
    by_tenant: dict[UUID, list[UUID]] = {}
    for tenant_id, agent_id in rows:
        by_tenant.setdefault(UUID(str(tenant_id)), []).append(UUID(str(agent_id)))
    agents: list[AgentToMove] = []
    async with admin_session() as directory:
        to_move = await clients_to_move(directory, on=to)
    for tenant_id, ids in by_tenant.items():
        with on_engine(to):
            async with tenant_session(tenant_id) as session:
                for row in (await session.execute(_AGENTS_SQL, {"ids": ids})).all():
                    voice = await _voice_change(
                        session,
                        to=to,
                        tenant_id=tenant_id,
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
                            voice=voice.was,
                            new_voice=voice.now,
                            blocked=voice.blocked,
                            new_voice_language=voice.now_language,
                            language=voice.language,
                        )
                    )
    return SwitchPreview(
        to=to,
        # What needs a person first.
        agents=tuple(sorted(agents, key=lambda a: a.blocked is None)),
        agents_total=len(agents),
        to_move=to_move,
        calls_running=running,
        trial_number_left=trial,
    )


# --- the run ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Failure:
    tenant_id: UUID
    agent_id: UUID
    agent: str | None
    client: str | None
    code: str
    detail: str | None
    at: datetime
    #: Asked for again and not answered yet.
    trying: bool = False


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


#: A try again that has said nothing for this long was lost, and may be pressed again.
RETRY_SILENT_AFTER: Final = timedelta(minutes=5)

_MARK_RETRIED: Final = text(
    "UPDATE engine_switch_runs SET failures = (SELECT COALESCE(jsonb_agg("
    "CASE WHEN f->>'agent_id' = ANY(:agents) "
    "THEN f || jsonb_build_object('retried_at', CAST(:at AS text)) ELSE f END), '[]'::jsonb) "
    "FROM jsonb_array_elements(failures) f), updated_at = now() WHERE id = :id"
)


def _trying(retried_at: object) -> bool:
    if retried_at is None:
        return False
    return datetime.now(UTC) - datetime.fromisoformat(str(retried_at)) < RETRY_SILENT_AFTER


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
                client=f.get("client_name"),
                code=str(f["code"]),
                detail=f.get("detail"),
                at=datetime.fromisoformat(str(f["at"])),
                trying=_trying(f.get("retried_at")),
            )
            for f in sorted(row[6], key=lambda f: str(f["at"]), reverse=True)
        ),
        created_at=row[7],
        updated_at=row[8],
        finished_at=row[9],
    )


async def latest_run(session: AsyncSession) -> Run | None:
    """The open run, else the newest one, between engines this build has. A run to or from a
    retired engine (D-1124) stays in the table as history; this
    screen has nothing to do with it."""
    row = (
        await session.execute(
            text(
                f"SELECT {_RUN_COLUMNS} FROM engine_switch_runs "
                "WHERE from_engine = ANY(:engines) AND to_engine = ANY(:engines) "
                "ORDER BY status IN ('running', 'paused') DESC, created_at DESC LIMIT 1"
            ),
            {"engines": list(get_args(EngineName))},
        )
    ).first()
    return None if row is None else _run(row)


@dataclass(frozen=True, slots=True)
class Standing:
    """Where the agents are now, per engine, and what is left to clear up."""

    engine: EngineName
    agents: int
    #: Agents moved off it that still answer a number it holds, or wait for a call to end there.
    left_behind: int


_STANDING_SQL: Final = text(
    f"SELECT engine, count(DISTINCT agent_id) FILTER (WHERE {AGENT_ON_ENGINE_SQL}), "
    "count(DISTINCT agent_id) FILTER (WHERE left_at IS NOT NULL) "
    "FROM engine_agent_routes WHERE active GROUP BY engine ORDER BY engine"
)


async def standing(session: AsyncSession) -> list[Standing]:
    rows = await session.execute(_STANDING_SQL)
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


async def move_one(*, tenant_id: UUID, agent_id: UUID, to: EngineName) -> bool:
    """Move one agent and everything that answers or calls for it, made and checked on `to`
    before its handle is swapped. False when there was nothing to move: a draft, archived or
    deleted agent's first publish goes to the selected engine anyway."""
    from apps.api.agents.engine_moves import leave_if_deleted
    from apps.api.agents.live_apply import converge_agent
    from apps.api.agents.service import give_back_test_holders_elsewhere

    outcome, _name = await converge_agent(tenant_id=tenant_id, agent_id=agent_id, onto=to)
    async with tenant_session(tenant_id) as session:
        if outcome == "not_live":
            await leave_if_deleted(
                session, tenant_id=tenant_id, agent_id=agent_id, now_on=engine_named(to)
            )
        await give_back_test_holders_elsewhere(
            session, tenant_id=tenant_id, agent_id=agent_id, engine=to
        )
    return outcome == "applied"


@dataclass(frozen=True, slots=True)
class AgentHere:
    tenant_id: UUID
    client: str
    agent_id: UUID
    agent: str


async def agents_on(engine: EngineName) -> list[AgentHere]:
    """The agents working on `engine` now: while it is not selected, the ones trying it. The
    routes say whom to ask about, the agents themselves where they work: a route outlives the
    campaign that has moved until its calls have settled."""
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT DISTINCT tenant_id, agent_id FROM engine_agent_routes "
                    f"WHERE {AGENT_ON_ENGINE_SQL} AND engine = :engine "
                    "ORDER BY tenant_id, agent_id"
                ),
                {"engine": engine},
            )
        ).all()
    by_tenant: dict[UUID, list[UUID]] = {}
    for tenant_id, agent_id in rows:
        by_tenant.setdefault(UUID(str(tenant_id)), []).append(UUID(str(agent_id)))
    found: list[AgentHere] = []
    for tenant_id, ids in by_tenant.items():
        async with tenant_session(tenant_id) as session:
            here = await session.execute(
                _AGENTS_HERE_SQL, {"ids": ids, "mine": handle_pattern(engine)}
            )
            found.extend(
                AgentHere(
                    tenant_id=tenant_id,
                    client=str(row[6]),
                    agent_id=UUID(str(row[0])),
                    agent=str(row[1]),
                )
                for row in here.all()
            )
    return found


async def queue_walk(session: AsyncSession, run_id: UUID) -> None:
    await enqueue_outbox(session, job=MOVE_AGENTS_JOB, payload={"run_id": str(run_id)})


async def set_paused(session: AsyncSession, *, paused: bool) -> Run:
    """Stop moving agents, or go on. Both engines keep every agent they have working.

    The lease is left to the walker holding it (`workers/engine_switch._CLAIM`): one still in
    the middle of an agent goes on after a quick Resume, and the walk Resume queues does
    nothing beside it."""
    row = (
        await session.execute(
            text(
                "UPDATE engine_switch_runs SET status = :to, "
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
    wanted = [
        f for f in run.failures if not f.trying and (agent_id is None or f.agent_id == agent_id)
    ]
    if wanted:
        await session.execute(
            _MARK_RETRIED,
            {
                "id": run.id,
                "agents": [str(f.agent_id) for f in wanted],
                "at": datetime.now(UTC).isoformat(),
            },
        )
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
    "AgentHere",
    "AgentToMove",
    "Check",
    "CheckPanel",
    "EngineReadiness",
    "Failure",
    "Run",
    "Standing",
    "SwitchPreview",
    "agents_on",
    "gives_address",
    "latest_run",
    "move_one",
    "open_run",
    "preview",
    "queue_walk",
    "readiness",
    "require_ready",
    "require_switchable",
    "retry_failed",
    "set_paused",
    "standing",
    "switchable_engines",
]
