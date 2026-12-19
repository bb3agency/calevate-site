"""Getting an engine ready before anything is switched to it (D-1097).

    GET  /v1/ops/engine-setup/{engine}/voices          its Clear voices, offered or not
    POST /v1/ops/engine-setup/{engine}/voices/refresh  read them from it again (audited)
    PUT  /v1/ops/engine-setup/{engine}/voices          offer one voice, or stop (audited)
    GET  /v1/ops/engine-setup/{engine}/voices/sample   one spoken line in a voice
    POST /v1/ops/engine-setup/{engine}/answer-address  the address our phone carrier is given
                                                       by hand (step-up, audited)
    POST /v1/ops/engine-setup/{engine}/check           does each of its accounts answer (audited)
    GET  /v1/ops/engine-setup/{engine}/carrier-balance our Plivo balance as last read (own loop)
    GET  /v1/ops/engine-setup/{engine}/agents          the agents working on it
    POST /v1/ops/engine-setup/{engine}/agents          move ONE agent to it (step-up, audited)
    GET  /v1/ops/engine-setup/{engine}/left            what our records still say is on it
    POST /v1/ops/engine-setup/{engine}/gone            it will never answer again: close all of
                                                       that in our records (step-up, audited)

The voices screen acts on the engine in use, and a switch needs the next engine's voices on
offer first, so these act on the engine named in the path (`engine.on_engine`).

TRYING ONE AGENT is the ordinary move of a switch for a single agent, with the selection left
alone: its calls run on the new engine while every other agent's stay where they are. Moving it
back is the same request naming the engine in use. Refused while a switch is moving agents,
which would move it again behind the operator's back.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Final
from uuid import UUID

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, Header, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import OWN_KEY_ENGINES, EngineName, Settings
from whyb_shared.languages import find_language, offered_language_tags

from apps.api.agents.hosted_voices import (
    HostedVoiceRow,
    add_hosted_voice,
    is_gnani_voice,
    list_hosted_voices,
    parse_hosted_voice_id,
    set_hosted_curation,
    speaks_here,
    sync_hosted_voices,
)
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.rbac import permission_meta
from apps.api.core.settings import get_settings
from apps.api.core.stepup import StepUpGate
from apps.api.engine import engine_named, on_engine
from apps.api.engine.carriers import callback_address, carrier
from apps.api.engine.catalogue import HostsVoices
from apps.api.engine.gnani_voices import gnani_ready, gnani_test_accounts
from apps.api.engine.loop_health import read_loop_health
from apps.api.engine.own_stack import KeyHeld, read_bolna_account, read_bolna_keys
from apps.api.ops import engine_switch as switch
from apps.api.ops.carrier_balance import BalanceReading, BalanceStanding, kept_balance, standing
from apps.api.ops.config_service import propagate
from apps.api.ops.engine_gone import ask_again, close_records, stop_asking, what_is_left
from apps.api.ops.engine_switch_routes import operator_id
from apps.api.ops.secret_probes import ProbeOutcome, probe_credential

log = get_logger(__name__)

router = APIRouter(prefix="/v1/ops/engine-setup", tags=["ops"])

#: Commits before the response and its tasks (`core/deps.global_db`).
GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
Operator = Annotated[Principal, Depends(requires("platform:config", realm="admin"))]
EngineId = Annotated[EngineName, Path()]


def answer_address_confirmation(engine: str) -> str:
    return f"show_answer_address:{engine}"


def move_one_confirmation(engine: str) -> str:
    """Names the engine, so a captured header cannot move an agent anywhere else."""
    return f"move_agent_to_engine:{engine}"


def gone_confirmation(engine: str) -> str:
    return f"engine_is_gone:{engine}"


def gone_knowingly_confirmation(engine: str) -> str:
    """The same, by an operator who was told that clients are left without a number."""
    return f"engine_is_gone_leaving_clients:{engine}"


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SetupVoiceOut(_Out):
    voice_id: str
    label: str
    gender: str | None
    #: The one language it speaks, or null for a voice that speaks every language.
    language: str | None
    offered: bool


class SetupLanguageOut(_Out):
    tag: str
    name: str


class SetupVoicesOut(_Out):
    voices: list[SetupVoiceOut]
    #: The languages an agent may have, in our own order, to choose a voice by.
    languages: list[SetupLanguageOut]
    offered: int
    #: Its voices can be heard here: their provider speaks a line on our own key.
    samples: bool


class SetupVoiceIn(_In):
    voice_id: str = Field(min_length=1, max_length=255)
    offered: bool


class AnswerAddressOut(_Out):
    #: For each Voicebot step of the flow.
    address: str
    #: For its Connect step, which puts a caller through to a person.
    hand_over_address: str


class SetupProbeOut(_Out):
    label: str
    ok: bool
    #: What it said, in plain words.
    said: str


class SetupCheckOut(_Out):
    results: list[SetupProbeOut]


class CarrierBalanceOut(_Out):
    #: Plivo keys are saved, so the balance is read every five minutes.
    configured: bool
    #: The last figure read, exactly as Plivo stated it; null until one was.
    balance: str | None
    #: "₹1,000 (12.5 credits)", or the bare figure saying its unit is not confirmed.
    shown: str | None
    account_type: str | None
    billing_mode: str | None
    read_at: datetime | None
    tried_at: datetime | None
    #: Readings in a row that read nothing.
    failures: int
    standing: BalanceStanding
    warning: int
    critical: int


class SetupAgentOut(_Out):
    tenant_id: UUID
    client: str
    agent_id: UUID
    agent: str


class SetupAgentsOut(_Out):
    agents: list[SetupAgentOut]


class MoveOneIn(_In):
    tenant_id: UUID
    agent_id: UUID


class EngineLeftOut(_Out):
    #: Agents, live lines and going campaigns whose calls still run there.
    working: int
    #: Engine agents recorded there, those working included.
    routes: int
    numbers: int


class MoveOneOut(_Out):
    #: False when the agent is not published, so there was nothing to move.
    moved: bool


async def _audit(
    session: AsyncSession,
    request: Request,
    principal: Principal,
    *,
    action: str,
    object_type: str,
    object_id: str,
    summary: dict[str, object],
) -> None:
    await write_audit(
        session,
        action=action,
        actor=principal,
        object_type=object_type,
        object_id=object_id,
        ip=client_request_ip(request),
        summary=summary,
    )


# --- voices -----------------------------------------------------------------------------


def _hosting(engine: EngineName) -> HostsVoices:
    adapter = engine_named(engine)
    if not isinstance(adapter, HostsVoices) or adapter.capabilities.is_ours("tts"):
        raise ProblemError.business_rule(
            "voice_hosting_not_here",
            f"{switch.ENGINE_LABELS[engine]} has no voices of its own to offer.",
        )
    return adapter


def _is_clear_here(engine: EngineName, row: HostedVoiceRow) -> bool:
    return (
        row.source == "engine"
        and row.sold
        and row.withdrawn_at is None
        and speaks_here(engine, row.voice_id)
        # A Gnani voice is on this screen once it is one every client may be offered; until then
        # the Voices page has its steps.
        and (gnani_ready(None) or not is_gnani_voice(row.voice_id))
    )


async def _voices(session: AsyncSession, engine: EngineName) -> SetupVoicesOut:
    with on_engine(engine):
        voices = [
            SetupVoiceOut(
                voice_id=row.voice_id,
                label=row.label,
                gender=row.shelf_gender,
                language=row.native_language,
                offered=row.offered_to(None),
            )
            for row in await list_hosted_voices(session, scope="all")
            if _is_clear_here(engine, row)
        ]
    return SetupVoicesOut(
        voices=voices,
        languages=[
            SetupLanguageOut(tag=tag, name=found.english_name)
            for tag in offered_language_tags()
            if (found := find_language(tag)) is not None
        ],
        offered=sum(voice.offered for voice in voices),
        samples=engine in OWN_KEY_ENGINES and bool(get_settings().sarvam_voice_api_key),
    )


@router.get(
    "/{engine}/voices",
    response_model=SetupVoicesOut,
    openapi_extra=permission_meta("platform:config"),
    summary="One engine's Clear voices, offered or not, whether or not it is the engine in use",
)
async def setup_voices(session: GlobalSession, _: Operator, engine: EngineId) -> SetupVoicesOut:
    return await _voices(session, engine)


@router.post(
    "/{engine}/voices/refresh",
    response_model=SetupVoicesOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Read one engine's voices from it again (audited)",
)
async def refresh_setup_voices(
    session: GlobalSession, request: Request, principal: Operator, engine: EngineId
) -> SetupVoicesOut:
    adapter = _hosting(engine)
    with on_engine(engine):
        result = await sync_hosted_voices(session, adapter, engine_name=engine)
    await _audit(
        session,
        request,
        principal,
        action="ops.voice_catalogue_refresh",
        object_type="platform_voice_catalog",
        object_id=engine,
        summary={"engine": engine, "seen": result.seen, "written": result.written},
    )
    return await _voices(session, engine)


@router.put(
    "/{engine}/voices",
    response_model=SetupVoicesOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Offer one Clear voice on an engine, or stop offering it (audited)",
    description="An agent already on the voice keeps it. Idempotent.",
)
async def offer_setup_voice(
    payload: SetupVoiceIn,
    session: GlobalSession,
    request: Request,
    principal: Operator,
    engine: EngineId,
) -> SetupVoicesOut:
    if parse_hosted_voice_id(payload.voice_id) is None or not speaks_here(engine, payload.voice_id):
        raise ProblemError.not_found("Voice")
    with on_engine(engine):
        if payload.offered:
            await add_hosted_voice(session, voice_id=payload.voice_id)
        row = await set_hosted_curation(
            session,
            voice_id=payload.voice_id,
            state="enabled" if payload.offered else "disabled",
        )
    await _audit(
        session,
        request,
        principal,
        action="ops.hosted_voice_curation_set",
        object_type="platform_voice_catalog",
        object_id=row.voice_id,
        summary={"engine": engine, "voice_id": row.voice_id, "state": row.state},
    )
    return await _voices(session, engine)


@router.get(
    "/{engine}/voices/sample",
    response_class=Response,
    openapi_extra=permission_meta("platform:config"),
    summary="Hear one line in a voice, spoken by its provider on our key",
    responses={
        200: {"content": {"audio/mpeg": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
async def setup_voice_sample(
    _: Operator,
    engine: EngineId,
    voice_id: Annotated[str, Query(min_length=1, max_length=255)],
    language: Annotated[str, Query(pattern=r"^[a-z]{2,3}-[A-Z]{2}$")],
) -> Response:
    ref = parse_hosted_voice_id(voice_id)
    if ref is None or not speaks_here(engine, voice_id):
        raise ProblemError.not_found("Voice")
    with on_engine(engine):
        audio = await _hosting(engine).preview_own_key_voice(
            voice_id=ref.vendor_id, text=None, language=language
        )
    return Response(
        content=audio.data,
        media_type=audio.content_type,
        headers={"Cache-Control": "private, max-age=3600"},
    )


# --- the carrier and whether everything answers -----------------------------------------


@router.post(
    "/{engine}/answer-address",
    response_model=AnswerAddressOut,
    openapi_extra=permission_meta("platform:config"),
    summary="The address the phone carrier is given by hand (step-up, audited)",
    description=(
        "It carries the secret that proves a call came through our carrier account, so it is "
        "shown only on request. Requires `X-Confirm-Action: show_answer_address:<engine>`."
    ),
)
async def show_answer_address(
    session: GlobalSession,
    request: Request,
    principal: Operator,
    step_up: StepUpGate,
    engine: EngineId,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> AnswerAddressOut:
    step_up.require(x_confirm_action, answer_address_confirmation(engine))
    cfg = get_settings()
    if not switch.gives_address(cfg, engine):
        raise ProblemError.business_rule(
            "answer_address_not_needed",
            "The phone carrier in use is given our address automatically.",
        )
    await _audit(
        session,
        request,
        principal,
        action="platform.answer_address_shown",
        object_type="engine",
        object_id=engine,
        summary={"engine": engine, "carrier": cfg.carrier},
    )
    return AnswerAddressOut(
        address=callback_address(cfg.webhook_base_url, cfg.carrier, "answer"),
        hand_over_address=callback_address(cfg.webhook_base_url, cfg.carrier, "hand-over"),
    )


async def _answers(label: str, ask: Callable[[], Awaitable[object]]) -> SetupProbeOut:
    """One account, asked now. A refusal is the answer, not an error of this request."""
    try:
        await ask()
    except ProblemError as exc:
        return SetupProbeOut(label=label, ok=False, said=exc.detail or exc.title)
    except (httpx.HTTPError, OSError) as exc:
        log.warning("engine_setup_probe_failed", extra={"reason": type(exc).__name__})
        return SetupProbeOut(label=label, ok=False, said="It did not answer.")
    return SetupProbeOut(label=label, ok=True, said="It answered.")


#: Why Pipecat Cloud could not be read, by our code for it.
_HOSTED_UNREAD: Final[dict[str, str]] = {
    "pipecat_cloud_key_missing": "Pipecat Cloud's private key is not saved, so it cannot be asked.",
    "pipecat_cloud_not_configured": "The call loop's Pipecat Cloud name or its regional address is "
    "not saved.",
    "engine_rejected": "Pipecat Cloud refused our private key or the request. Check the key with "
    "Test in Credentials and keys.",
}


async def _loop_health(cfg: Settings) -> SetupProbeOut:
    health = await read_loop_health(cfg)
    ok = False
    if health.state == "unset":
        said = "Its address is not set."
    elif health.state == "hosted":
        said = _HOSTED_UNREAD.get(
            health.why,
            "Pipecat Cloud did not answer, so the loop was not checked. Try again in a minute.",
        )
    elif health.state == "absent":
        said = (
            "Our key works, but the call loop has not been created on Pipecat Cloud yet. Create "
            "it in the Pipecat Cloud panel, or deploy the project there, then check again."
        )
    elif cfg.voice_worker_runs_on == "pipecat_cloud" and health.state == "stopping":
        said = "Pipecat Cloud says our agent cannot take a call now."
    elif cfg.voice_worker_runs_on == "pipecat_cloud":
        ok = True
        said = f"It is on Pipecat Cloud: {health.calls} of {health.max_calls} calls in use."
        if health.free == 0 and not health.full:
            said += " None is ready, so the next call waits while one starts."
    elif health.state == "unreachable":
        said = "It did not answer at its address."
    elif health.state == "stopping":
        said = "It answered, but is not taking calls."
    elif health.api == "refused":
        said = "It is running with another secret than the one saved here, so it can take no call."
    elif health.api == "unreachable":
        said = "It is running, but cannot reach our service."
    elif health.max_calls == 0:
        # It tells its counts only to whoever sends its own secret.
        said = "It is running, but did not accept the secret saved here."
    else:
        ok = True
        said = f"It is running: {health.calls} of {health.max_calls} calls in use."
        if cfg.pipecat_max_concurrent_calls > health.max_calls:
            said += (
                f" Our setting is {cfg.pipecat_max_concurrent_calls}, so more than one copy has "
                "to run."
            )
    return SetupProbeOut(label="Our call loop", ok=ok, said=said)


async def _bolna_account(cfg: Settings) -> list[SetupProbeOut]:
    """Whether the account can carry calls: its money and how many it runs at once. Bolna takes a
    dial with neither and refuses it afterwards, so nothing else says so before a call does."""
    try:
        read = await read_bolna_account({})
    except (ProblemError, httpx.HTTPError, OSError):
        return [SetupProbeOut(label="Bolna wallet", ok=False, said="It could not be read.")]
    wallet, most = read or (None, None)
    results = []
    if wallet is not None:
        results.append(
            SetupProbeOut(
                label="Bolna wallet",
                ok=wallet > 0 and wallet >= cfg.bolna_low_wallet_usd,
                said=f"${wallet:.2f} left."
                + ("" if wallet >= cfg.bolna_low_wallet_usd else " Add money in Bolna."),
            )
        )
    if most is not None:
        ours = cfg.bolna_max_concurrent_calls
        results.append(
            SetupProbeOut(
                label="Calls at once",
                ok=ours <= most,
                said=f"Bolna runs {most}, and our setting is {ours}."
                + ("" if ours <= most else " Lower our setting."),
            )
        )
    return results


#: The accounts every call on our own keys runs on, by the key that opens each.
_OWN_ACCOUNTS: Final[tuple[tuple[str, str], ...]] = (
    ("sarvam_voice_api_key", "Sarvam, hearing and Clear voices"),
    ("gemini_api_key", "Google, the answers"),
    ("cartesia_api_key", "Cartesia, Studio voices"),
    ("gnani_api_key", "Gnani, Clear voices"),
)
_KEY_ANSWERS: Final[dict[ProbeOutcome, str]] = {
    "accepted": "It answered.",
    "rejected": "It refused our key. Save a new one above.",
}


async def _own_accounts(cfg: Settings) -> list[SetupProbeOut]:
    async def ask(key: str, label: str) -> SetupProbeOut:
        held = str(getattr(cfg, key) or "").strip()
        if not held:
            return SetupProbeOut(label=label, ok=False, said="Its key is not saved.")
        found = await probe_credential(key, held)
        return SetupProbeOut(
            label=label,
            ok=found.outcome == "accepted",
            said=_KEY_ANSWERS.get(found.outcome, "It did not answer, so the key was not checked."),
        )

    # Gnani is an extra: a call service with no key for it has nothing missing.
    asked = [
        (key, label)
        for key, label in _OWN_ACCOUNTS
        if key != "gnani_api_key"
        or cfg.gnani_api_key
        or cfg.gnani_voices_enabled
        or gnani_test_accounts()
    ]
    return list(await asyncio.gather(*(ask(key, label) for key, label in asked)))


#: Bolna's provider names for our three keys, as an operator knows the companies.
_BOLNA_KEY_COMPANIES: Final[dict[str, str]] = {
    "SARVAM": "Sarvam",
    "GOOGLE": "Google",
    "CARTESIA": "Cartesia",
}


def _named(companies: list[str]) -> str:
    if len(companies) == 1:
        return companies[0]
    return f"{', '.join(companies[:-1])} and {companies[-1]}"


async def _bolna_keys() -> SetupProbeOut:
    """Which of our keys Bolna's integrations hold, by company only, judged as the hourly repair
    judges them (`workers/bolna_keys`). A call whose key is not ours there still runs, on Bolna's
    account and at its rates, so nothing else shows it before the bill."""
    label = "Our keys in Bolna"
    try:
        read = await read_bolna_keys({})
    except (ProblemError, httpx.HTTPError, OSError):
        return SetupProbeOut(label=label, ok=False, said="They could not be read.")
    by_state: dict[KeyHeld, list[str]] = {}
    for name, state in (read or {}).items():
        by_state.setdefault(state, []).append(_BOLNA_KEY_COMPANIES[name])
    said = []
    if ours := by_state.get("ours"):
        said.append(f"Bolna holds ours for {_named(ours)}.")
    if absent := by_state.get("absent"):
        said.append(f"It holds none for {_named(absent)}.")
    if another := by_state.get("another"):
        said.append(f"It holds somebody else's for {_named(another)}.")
    if absent or another:
        said.append(
            "Calls there use Bolna's own and it bills them. Ours are put back within the hour, "
            "or at once when the key is saved again in Credentials and keys."
        )
    if unsaved := by_state.get("unsaved"):
        said.append(
            f"Nothing is saved here for {_named(unsaved)}: save it in Credentials and keys."
        )
    ok = len(ours or ()) == len(_BOLNA_KEY_COMPANIES)
    return SetupProbeOut(label=label, ok=ok, said=" ".join(said))


@router.post(
    "/{engine}/check",
    response_model=SetupCheckOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Ask each account this engine runs on whether it answers now",
    description="Reads only. Places no call and changes nothing.",
)
async def check_engine_setup(
    session: GlobalSession, request: Request, principal: Operator, engine: EngineId
) -> SetupCheckOut:
    await _audit(
        session,
        request,
        principal,
        action="platform.engine_setup_checked",
        object_type="engine",
        object_id=engine,
        summary={"engine": engine},
    )
    cfg = get_settings()
    ready = await switch.readiness(session, engine)
    unset = {check.code: check.missing for check in ready.checks if not check.ok}
    if engine == "pipecat":
        missing = unset.get("carrier")
        line = (
            SetupProbeOut(label="Phone carrier", ok=False, said=missing)
            if missing
            else await _answers("Phone carrier", carrier(cfg.carrier).ping)
        )
        return SetupCheckOut(results=[line, await _loop_health(cfg), *await _own_accounts(cfg)])
    label = f"{switch.ENGINE_LABELS[engine]} account"
    ours = await _own_accounts(cfg) if engine in OWN_KEY_ENGINES else []
    if missing := unset.get("engine_key"):
        return SetupCheckOut(results=[SetupProbeOut(label=label, ok=False, said=missing), *ours])
    with on_engine(engine):
        answered = await _answers(label, engine_named(engine).list_engine_numbers)
    if engine != "bolna" or not answered.ok:
        return SetupCheckOut(results=[answered, *ours])
    return SetupCheckOut(results=[answered, *await _bolna_account(cfg), await _bolna_keys(), *ours])


def _instant(seconds: float | None) -> datetime | None:
    return None if seconds is None else datetime.fromtimestamp(seconds, UTC)


@router.get(
    "/{engine}/carrier-balance",
    response_model=CarrierBalanceOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Our phone carrier balance as last read, for our own call loop",
    description="Reads what the five-minute watch kept. Asks the carrier nothing.",
)
async def carrier_balance(_: Operator, engine: EngineId) -> CarrierBalanceOut:
    if engine != "pipecat":
        raise ProblemError(
            kind="not_found",
            code="carrier_balance_not_kept",
            title="This engine has no carrier balance here",
            detail="Only our own call loop runs on a phone carrier account we read.",
        )
    cfg = get_settings()
    held = await kept_balance() or BalanceReading()
    return CarrierBalanceOut(
        configured=carrier("plivo").ready(),
        balance=held.balance,
        shown=held.shown(),
        account_type=held.account_type,
        billing_mode=held.billing_mode,
        read_at=_instant(held.read_at),
        tried_at=_instant(held.tried_at),
        failures=held.failures,
        standing=standing(held, cfg),
        warning=cfg.plivo_balance_warning,
        critical=cfg.plivo_balance_critical,
    )


# --- trying one agent -------------------------------------------------------------------


@router.get(
    "/{engine}/agents",
    response_model=SetupAgentsOut,
    openapi_extra=permission_meta("platform:config"),
    summary="The agents working on one engine now",
)
async def agents_on_engine(_: Operator, engine: EngineId) -> SetupAgentsOut:
    found = await switch.agents_on(engine)
    return SetupAgentsOut(agents=[SetupAgentOut.model_validate(agent) for agent in found])


async def _its_voices_read(_: Operator, engine: EngineId) -> None:
    """The engine's own voice list, read before the route holds a database session of its own."""
    if engine != get_settings().engine:
        await switch.read_its_voices(engine)


@router.post(
    "/{engine}/agents",
    response_model=MoveOneOut,
    openapi_extra=permission_meta("platform:config"),
    summary="Move one agent to this engine, every other left where it is (step-up, audited)",
    description=(
        "The agent is made and checked on this engine before its calls go there, and its calls "
        "in progress finish where they are. Requires "
        "`X-Confirm-Action: move_agent_to_engine:<engine>`."
    ),
)
async def move_one_agent(
    payload: MoveOneIn,
    principal: Operator,
    _voices: Annotated[None, Depends(_its_voices_read)],
    session: GlobalSession,
    request: Request,
    tasks: BackgroundTasks,
    step_up: StepUpGate,
    engine: EngineId,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> MoveOneOut:
    step_up.require(x_confirm_action, move_one_confirmation(engine))
    run = await switch.latest_run(session)
    if run is not None and run.status in ("running", "paused"):
        raise ProblemError.conflict(
            "engine_switch_open",
            "A switch is already moving agents.",
            remediation="Wait for it to finish, then move this agent.",
        )
    switch.require_switchable(engine)
    if engine != get_settings().engine:
        switch.require_ready(await switch.readiness(session, engine))
    if await ask_again(session, engine, actor_id=operator_id(principal)):
        tasks.add_task(propagate)
    moved = await switch.move_one(tenant_id=payload.tenant_id, agent_id=payload.agent_id, to=engine)
    await _audit(
        session,
        request,
        principal,
        action="platform.agent_moved_to_engine",
        object_type="agent",
        object_id=str(payload.agent_id),
        summary={"engine": engine, "tenant_id": str(payload.tenant_id), "moved": str(moved)},
    )
    return MoveOneOut(moved=moved)


# --- an engine that is gone -------------------------------------------------------------


@router.get(
    "/{engine}/left",
    response_model=EngineLeftOut,
    openapi_extra=permission_meta("platform:config"),
    summary="What our records still say is on one engine",
)
async def left_on_engine(_: Operator, engine: EngineId) -> EngineLeftOut:
    return EngineLeftOut.model_validate(await what_is_left(engine))


@router.post(
    "/{engine}/gone",
    response_model=EngineLeftOut,
    openapi_extra=permission_meta("platform:config"),
    summary="This engine is gone: close everything of it in our records (step-up, audited)",
    description=(
        "Retires what agents left there, the knowledge copies and the numbers, whose monthly "
        "charge stops. Nothing is asked of the engine, so a number it still rents us goes on "
        "being charged there. Cannot be undone. Refused for the engine in use and while any "
        "agent, line or campaign works there, and with `number_is_the_last_that_answers` while a "
        "client has no other number that answers, unless the confirmation is "
        "`engine_is_gone_leaving_clients:<engine>`. Answers with what was closed. Requires "
        "`X-Confirm-Action: engine_is_gone:<engine>`."
    ),
)
async def engine_is_gone(
    session: GlobalSession,
    request: Request,
    tasks: BackgroundTasks,
    principal: Operator,
    step_up: StepUpGate,
    engine: EngineId,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> EngineLeftOut:
    knowingly = x_confirm_action == gone_knowingly_confirmation(engine)
    step_up.require(
        x_confirm_action,
        gone_knowingly_confirmation(engine) if knowingly else gone_confirmation(engine),
    )
    run = await switch.latest_run(session)
    if run is not None and run.status in ("running", "paused"):
        raise ProblemError.conflict(
            "engine_switch_open",
            "A switch is still moving agents.",
            remediation="Wait for it to finish first.",
        )
    closed = await close_records(
        engine,
        label=switch.ENGINE_LABELS[engine],
        actor=principal,
        ip=client_request_ip(request),
        knowingly=knowingly,
    )
    await stop_asking(session, engine, actor_id=operator_id(principal))
    tasks.add_task(propagate)
    await _audit(
        session,
        request,
        principal,
        action="platform.engine_gone",
        object_type="engine",
        object_id=engine,
        summary={
            "routes": closed.routes,
            "numbers": closed.numbers,
        },
    )
    return EngineLeftOut.model_validate(closed)


__all__ = [
    "answer_address_confirmation",
    "gone_confirmation",
    "move_one_confirmation",
    "router",
]
