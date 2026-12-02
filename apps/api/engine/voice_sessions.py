"""One agent and one call, as the session our loop runs on (D-1097).

Pure: everything is passed in, so what a caller will hear is a function of the agent's record
and the call's facts, and the same call opened twice gets the same session. The database half
is `worker/voice_service`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from calevate_shared.call_script import fill_spoken_line, substitute_variables
from calevate_shared.engine import (
    LAYER_SEPARATOR,
    AgentConfig,
    HandoffSpec,
    call_instructions,
    call_temperature,
    compose_engine_prompt,
    compose_first_utterance,
    without_this_call,
)
from calevate_shared.events import CallDirection
from calevate_shared.voice_session import (
    CallManners,
    HandOver,
    HearingConfig,
    SessionKeys,
    SessionTool,
    SpeakingConfig,
    SpeechProvider,
    ThinkingConfig,
    VoiceSession,
)
from pydantic import SecretStr

from apps.api.core.settings import get_settings
from apps.api.engine.own_stack import (
    CLEAR_PROVIDER,
    STUDIO_PROVIDER,
    in_call_model,
    spoken_voice,
)
from apps.api.engine.thinnest_actions import CALL_ID_HEADER, SECRET_HEADER
from apps.api.engine.voice_records import HeldAgent

#: A stopped agent says one sentence and goodbye; this only bounds a caller who stays on.
STOPPED_CALL_SECONDS: Final = 60
#: The wait of an opening held for the other person, when the client set none.
OPENING_WAIT_MS: Final = 4000
#: The recogniser's own bounds on a hinted word (`own-loop-findings/2026-12-02/sarvam/`).
_KEYTERM_MAX: Final = 64


def call_prompt(agent: HeldAgent) -> str:
    """The instructions a call on this agent runs on, its `{{fields}}` still to be filled.

    Our call frame (`call_instructions`) goes after every rule and before this call's values:
    late enough to weigh, as the other engines place it, and still ahead of what changes per
    call, so the model's cached prefix covers it."""
    if agent.override is not None:
        return agent.override[1]
    composed = compose_engine_prompt(agent.config)
    rules = without_this_call(composed)
    return f"{rules}{LAYER_SEPARATOR}{call_instructions(agent.config)}{composed[len(rules) :]}"


def first_words(agent: HeldAgent) -> str:
    """What this agent says before anybody speaks, unless the dial brings its own words."""
    return agent.override[0] if agent.override else compose_first_utterance(agent.config)


def prompt_digest(prompt: str) -> str:
    return hashlib.sha256(prompt.encode()).hexdigest()


def _keyterms(cfg: AgentConfig) -> list[str]:
    """The names a recogniser is least likely to know and most needs to."""
    named = (" ".join(term.split())[:_KEYTERM_MAX] for term in (cfg.business, cfg.name))
    return list(dict.fromkeys(term for term in named if term))


def _speaking(cfg: AgentConfig) -> SpeakingConfig:
    voice = spoken_voice(cfg)
    tuning = cfg.engine_byok_voice_tuning
    speed = tuning.speed if tuning is not None else cfg.engine_speaking_speed
    provider: SpeechProvider = "cartesia" if voice.provider == STUDIO_PROVIDER else "sarvam"
    return SpeakingConfig(
        provider=provider,
        model=(tuning.model if tuning is not None else None) or voice.model,
        voice=voice.voice_id,
        language=cfg.language_primary,
        speed=float(speed) if speed is not None else None,
        volume=float(tuning.volume) if tuning is not None and tuning.volume is not None else None,
        emotion=tuning.emotion if tuning is not None else None,
        dictionary_id=tuning.dictionary_id if tuning is not None else None,
    )


def _manners(agent: HeldAgent, *, direction: CallDirection, time_limit_s: int) -> CallManners:
    cfg = agent.config
    if agent.override is not None:
        return CallManners(
            max_call_seconds=min(time_limit_s, STOPPED_CALL_SECONDS),
            end_when_finished=True,
            interrupt_words=cfg.interrupt_words,
            end_after_silence_s=8,
            filler_after_ms=cfg.thinking_delay_ms,
        )
    placed = direction == "outbound"
    return CallManners(
        max_call_seconds=time_limit_s,
        end_when_finished=cfg.end_call_on_finish,
        interrupt_words=cfg.interrupt_words,
        # Somebody who rang is waiting to be greeted; only the person we rang says hello first.
        wait_to_open_ms=(cfg.opening_wait_ms or OPENING_WAIT_MS)
        if placed and cfg.opening_waits_for_caller
        else None,
        nudge_after_s=cfg.nudge_after_seconds,
        nudge_count=cfg.nudge_count if cfg.nudge_after_seconds else 0,
        nudge_phrase=cfg.nudge_phrase or "",
        end_after_silence_s=cfg.end_after_silence_seconds,
        filler_lines=list(cfg.filler_lines)[:20],
        filler_after_ms=cfg.thinking_delay_ms,
        leave_on_voicemail=placed and cfg.detect_machines,
    )


def session_tools(agent: HeldAgent, *, secret: str | None, call_ref: str) -> list[SessionTool]:
    """What the agent can do on this call. None while it is stopped, and none without the
    secret our own door asks for: a tool that can only be refused is worse than no tool."""
    if agent.override is not None or secret is None:
        return []
    return [
        SessionTool(
            name=str(tool["name"]),
            description=str(tool["description"]),
            properties={
                str(p["name"]): {"type": "string", "description": str(p["description"])}
                for p in tool["parameters"]
            },
            required=[str(p["name"]) for p in tool["parameters"] if p["required"]],
            url=str(tool["url"]),
            headers={SECRET_HEADER: SecretStr(secret), CALL_ID_HEADER: SecretStr(call_ref)},
            say_before=tool.get("speak_before"),
        )
        for tool in agent.tools
        if tool["enabled"]
    ][:20]


@dataclass(frozen=True, slots=True)
class SessionCall:
    """The call half of a session."""

    ref: str
    direction: CallDirection
    time_limit_s: int
    values: Mapping[str, str]
    #: First words the dial brought, filled already; empty uses the agent's own.
    opening: str = ""
    secret: str | None = None
    #: Who takes the caller now, when somebody can.
    hand_over: HandoffSpec | None = None
    recording_url: str | None = None


def build_session(agent: HeldAgent, call: SessionCall) -> VoiceSession:
    cfg = agent.config
    settings = get_settings()
    values: dict[str, str | None] = {**call.values}
    prompt = substitute_variables(call_prompt(agent), values)
    speaking = _speaking(cfg)
    said = call.opening if call.opening and agent.override is None else first_words(agent)
    return VoiceSession(
        engine_call_id=call.ref,
        direction=call.direction,
        system_prompt=prompt,
        prompt_sha256=prompt_digest(prompt),
        first_words=fill_spoken_line(said, values),
        hearing=HearingConfig(
            model=settings.own_stack_stt_model,
            # One language is pinned; an agent of several lets the recogniser decide.
            language=None if cfg.languages_extra else cfg.language_primary,
            keyterms=_keyterms(cfg),
            silence_ms=min(max(cfg.turn_silence_ms, 100), 3000),
        ),
        thinking=ThinkingConfig(
            model=in_call_model(cfg),
            temperature=call_temperature(cfg),
            max_tokens=cfg.max_reply_tokens,
        ),
        speaking=speaking,
        keys=SessionKeys(
            sarvam=SecretStr(settings.sarvam_voice_api_key or ""),
            google=SecretStr(settings.gemini_api_key or ""),
            cartesia=SecretStr(settings.cartesia_api_key or "")
            if speaking.provider != CLEAR_PROVIDER
            else None,
        ),
        tools=session_tools(agent, secret=call.secret, call_ref=call.ref),
        hand_over=HandOver(trigger=call.hand_over.trigger, say_before=call.hand_over.spoken_line)
        if call.hand_over is not None and agent.override is None
        else None,
        manners=_manners(agent, direction=call.direction, time_limit_s=call.time_limit_s),
        recording_url=SecretStr(call.recording_url) if call.recording_url else None,
    )


__all__ = [
    "OPENING_WAIT_MS",
    "STOPPED_CALL_SECONDS",
    "SessionCall",
    "build_session",
    "call_prompt",
    "first_words",
    "prompt_digest",
    "session_tools",
]
