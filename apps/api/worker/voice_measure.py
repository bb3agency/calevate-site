"""The session our call loop's latency measure runs on (`runbooks/voice-worker.md`).

The measure plays a caller to the loop's real pipeline, on the machine the loop runs on, so it
needs what a real call gets from `open_session`: the provider keys and the models, settings and
instructions a call is given. It gets them here, for a made-up business
(`voice_measure.json`) whose agent is built by the publish's own code from a ready-made script:
`_to_config` makes the config a publish would store and `build_session` the session a call on it
would open. The instructions are therefore composed exactly as a client's are, at the size a new
client's agent starts with.

A loop secret alone never reaches a provider key anywhere else: `open_session` also wants a
claim we signed for a real call. So this answers only while an operator has switched on
`voice_worker_measure_keys` in the console, and nothing about the measure is stored: no call
row, no report, no ledger entry.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any, Final

from whyb_shared.call_script import compile_call_script
from whyb_shared.engine import PLATFORM_CALL_VARIABLES, TODAY_VARIABLE, today_value
from whyb_shared.voice_session import MeasureRequest, VoiceSession

from apps.api.agents.call_handling import platform_turn_detection
from apps.api.agents.default_agent import read_default_agent
from apps.api.agents.hosted_voices import (
    STUDIO_VOICE_PROVIDER,
    offered_hosted_voices,
    parse_hosted_voice_id,
)
from apps.api.agents.languages import default_extra_languages, platform_default_language
from apps.api.agents.service import AgentRow, _to_config
from apps.api.agents.starters import STARTER_JOBS, StarterJob, starter_opening, starter_script
from apps.api.agents.voice_offer import tts_price_is_billable
from apps.api.agents.voice_pick import choose_voice, rank_voices
from apps.api.billing.engine_minutes import attested_rate_keys
from apps.api.compliance.disclosure import (
    ai_disclosure_for,
    caller_memory_notice_for,
    recording_notice_for,
)
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.engine import engine_named, gnani_voices
from apps.api.engine.acting import on_engine
from apps.api.engine.hosted_platform import engine_platform_label
from apps.api.engine.in_call_actions import ActionDefinition
from apps.api.engine.pipecat_actions import held
from apps.api.engine.voice_records import ENGINE, HeldAgent, agent_ref
from apps.api.engine.voice_sessions import SessionCall, build_session
from apps.api.reliability.engine_actions import (
    WHATSAPP_CONSENT_PARAMS,
    client_action_url,
    definitions,
    knowledge_definition,
)

log = get_logger(__name__)

#: Ids of nothing in our database, so a measure can never be mistaken for a client's call.
_NAMESPACE: Final = uuid.UUID("2f6c0a8e-3b1d-5c7e-9a40-6d1e8b2c4f17")
_TENANT: Final = uuid.uuid5(_NAMESPACE, "tenant")
_AGENT: Final = uuid.uuid5(_NAMESPACE, "agent")
#: A call can last this long on the measure; it ends far sooner.
_TIME_LIMIT_S: Final = 900

MEASURE_OFF: Final = "voice_measure_off"
MEASURE_NO_VOICE: Final = "voice_measure_no_voice"


@dataclass(frozen=True, slots=True)
class MadeUpBusiness:
    name: str
    vertical: str
    job: StarterJob


@cache
def business() -> MadeUpBusiness:
    raw = json.loads(Path(__file__).with_name("voice_measure.json").read_text(encoding="utf-8"))
    job = next((job for job in STARTER_JOBS if job == raw["job"]), None)
    if job is None:
        raise RuntimeError(f"voice_measure.json names no ready-made job: {raw['job']!r}")
    return MadeUpBusiness(str(raw["business"]), str(raw["vertical"]), job)


async def _voice(request: MeasureRequest, language: str) -> str:
    """Our catalogue id of the voice to measure: the one asked for, else the one a new agent
    gets (the admin's default agent voice, else a Studio voice, else a Clear one), always among
    the voices clients are offered today. A Gnani voice asked for by name is measured as soon as
    our key is saved, because its delay is what an operator wants to know before switching it on."""
    engine = engine_named(ENGINE)
    ref = parse_hosted_voice_id(request.voice_id)
    if (
        request.voice_id is not None
        and ref is not None
        and ref.vendor_id in gnani_voices.catalogue()
        and (get_settings().gnani_api_key or "").strip()
    ):
        return request.voice_id
    async with untenanted_session() as session:
        attested = await attested_rate_keys(session, engine=engine.name, at=datetime.now(UTC))
        rows = await offered_hosted_voices(session, tenant_id=None)
        default = await read_default_agent(session)
    ranked = {
        rung: rank_voices(
            rows,
            rung=rung,
            engine=engine.name,
            language=language,
            attested=attested,
            platform=engine_platform_label(engine),
            voice_key_priced=tts_price_is_billable(STUDIO_VOICE_PROVIDER),
        )
        for rung in ("studio", "clear")
    }
    if request.rung is not None:
        ranked = {rung: rows if rung == request.rung else [] for rung, rows in ranked.items()}
    if request.voice_id is not None:
        found = [r for rows in ranked.values() for r in rows if r.voice_id == request.voice_id]
        if not found:
            raise _no_voice()
        return request.voice_id
    picked = choose_voice(ranked["studio"], ranked["clear"], None, preferred=default.voice_id)
    if picked is None:
        raise _no_voice()
    return picked.row.voice_id


def _no_voice() -> ProblemError:
    return ProblemError.business_rule(
        MEASURE_NO_VOICE,
        "No voice clients are offered matches what the measure asked for.",
        remediation="Leave out --voice, or name a voice that is enabled on the Voices page.",
    )


def _agent_row(voice_id: str, language: str) -> AgentRow:
    """The agent record `_to_config` reads, as `_load_agent` would return it for a new agent
    of the made-up business on the ready-made script, every call setting inherited."""
    made = business()
    name = get_settings().default_agent_name.strip()
    script = starter_script(made.vertical, made.job, business=made.name, language=language)
    body = compile_call_script(script)
    return {
        "id": _AGENT,
        "name": name,
        "direction": "inbound",
        "language_primary": language,
        "languages_extra": default_extra_languages(language),
        "disclosure_line": None,
        "stt_provider": None,
        "stt_model": None,
        "llm_model": None,
        "organization_llm_model": None,
        "tts_provider": None,
        "tts_voice": None,
        "engine_voice_id": voice_id,
        "engine_model_id": None,
        "engine": ENGINE,
        "engine_agent_ref": None,
        "status": "live",
        "prompt": body,
        "max_call_duration_s": None,
        "ai_disclosure_line": ai_disclosure_for(language=language, business=made.name, name=name),
        "ai_disclosure_enabled": True,
        "recording_notice_line": recording_notice_for(language=language),
        "recording_notice_enabled": True,
        "caller_memory_notice_line": caller_memory_notice_for(language=language),
        "caller_memory_enabled": False,
        "handoff_enabled": False,
        "handoff_trigger": None,
        "business_hours": None,
        "structured_script": script.model_dump(mode="json"),
        "business_name": made.name,
        "turn_detection": platform_turn_detection(),
    }


def _every_tool() -> tuple[dict[str, Any], ...]:
    """Every tool of ours an agent can hold, as publishing one writes them, and a client's action
    of each shape: with the two values a WhatsApp asks for, and with none. They are declared to the
    model and never called."""
    ref = f"{ENGINE}:{_TENANT}:{_AGENT}"
    plain = ActionDefinition(
        name="send_price_list",
        description="Send the price list when the caller asks for it.",
        url=client_action_url(ENGINE, ref, "send_price_list"),
        parameters=(),
        client=True,
    )
    return tuple(
        held(definition, enabled=True)
        for definition in (
            *definitions(ENGINE, ref),
            knowledge_definition(ENGINE, ref),
            plain,
            replace(
                plain,
                name="send_on_whatsapp",
                url=client_action_url(ENGINE, ref, "send_on_whatsapp"),
                parameters=WHATSAPP_CONSENT_PARAMS,
            ),
        )
    )


async def measure_session(request: MeasureRequest) -> VoiceSession:
    """The session a call to the made-up business's agent would open now. Refused while the
    console's switch is off."""
    if not get_settings().voice_worker_measure_keys:
        raise ProblemError(
            kind="permission",
            code=MEASURE_OFF,
            title="The delay measure is switched off",
            detail="Our provider keys are not given to the delay measure right now.",
            remediation="Switch on 'Let the delay measure use our provider keys' in Platform "
            "configuration, run the measure, then switch it off again.",
        )
    language = request.language or platform_default_language()
    voice_id = await _voice(request, language)
    with on_engine(ENGINE):
        engine = engine_named(ENGINE)
        made = business()
        config = _to_config(_TENANT, _agent_row(voice_id, language), engine=engine)
        values: dict[str, Any] = dict.fromkeys(PLATFORM_CALL_VARIABLES, "")
        values[TODAY_VARIABLE] = today_value(datetime.now(UTC))
        session = build_session(
            HeldAgent(
                ref=agent_ref(config),
                config=config,
                override=None,
                forward=None,
                tools=_every_tool() if request.tools else (),
                updated_at=datetime.now(UTC),
            ),
            SessionCall(
                ref=f"measure-{uuid.uuid4().hex}",
                direction="inbound",
                time_limit_s=_TIME_LIMIT_S,
                values=values,
                opening=starter_opening(
                    made.vertical, made.job, business=made.name, language=language
                ),
                # No agent's: the tools of the made-up one reach nobody.
                secret="measure" if request.tools else None,
            ),
        )
    log.info(
        "voice_measure_session_issued",
        extra={
            "engine_call_id": session.engine_call_id,
            "voice_provider": session.speaking.provider,
        },
    )
    return session


__all__ = ["MEASURE_NO_VOICE", "MEASURE_OFF", "business", "measure_session"]
