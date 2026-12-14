"""What a publish of one config sends the engine, in our terms, for the admin console.

The view is what our config itself states, rendered by the same composers a publish uses, so
the screen cannot drift from what is sent.

`publish_digest` is the digest the publish path stores on the engine agent's route
(`engine_agent_routes.published_digest`) and the screen compares with a digest of what it
would send now. It covers every part a publish takes from the config: the prompt, the first
words, the settings, how the agent behaves on the call, the own-key voice and model, and the
during-call actions. Who takes a caller handed over is left out: that follows the duty hours, so
it would read as a change nobody made.

Admin only. The view carries the client's greeting and filler lines; never the
hand-over phone number (hard rule 6).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from calevate_shared.engine import (
    AgentConfig,
    VoiceEngine,
    call_instructions,
    call_temperature,
    compose_engine_prompt,
    compose_first_utterance,
)

from apps.api.engine.hosted_platform import runs_our_call_rules


@dataclass(frozen=True, slots=True)
class SentSetting:
    key: str
    label: str
    value: str


@dataclass(frozen=True, slots=True)
class SentTool:
    key: str
    label: str
    on: bool


@dataclass(frozen=True, slots=True)
class PublishDigest:
    """sha256 of the canonical publish payload (lower-case hex) and its sizes."""

    sha256: str
    instructions_chars: int
    greeting_chars: int
    payload_bytes: int


@dataclass(frozen=True, slots=True)
class PublishView:
    greeting: str
    settings: tuple[SentSetting, ...]
    thinking_lines: tuple[str, ...]
    built_in_tools: tuple[SentTool, ...]
    #: The client's during-call actions by name (`AgentConfig.action_tools`).
    custom_actions: tuple[str, ...]
    digest: PublishDigest


#: The call settings a call runs on that the console does not list one by one. Without them in the
#: digest, a saved change that never reached the agent read as already live.
_BEHAVIOUR: Final = (
    "acknowledgements",
    "ambience",
    "ambience_volume_pct",
    "call_is_recorded",
    "detect_machines",
    "early_answers",
    "end_after_silence_seconds",
    "end_call_on_finish",
    "max_reply_tokens",
    "nudge_after_seconds",
    "nudge_count",
    "nudge_phrase",
    "opening_wait_ms",
    "opening_waits_for_caller",
    "reask_after_ms",
    "thinking_delay_ms",
    "thinking_repeat_ms",
    "turn_silence_ms",
)


def _text(value: Any) -> str:
    if value is None:
        return "not sent (the platform's default)"
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _canonical(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode()


def _digest(payload: Mapping[str, Any], *, instructions: str, greeting: str) -> PublishDigest:
    raw = _canonical(payload)
    return PublishDigest(
        sha256=hashlib.sha256(raw).hexdigest(),
        instructions_chars=len(instructions),
        greeting_chars=len(greeting),
        payload_bytes=len(raw),
    )


def _actions(cfg: AgentConfig) -> tuple[str, ...]:
    return tuple(tool.name for tool in cfg.action_tools)


def _voice(cfg: AgentConfig) -> str:
    if cfg.engine_byok_voice_id:
        return f"our own voice key, voice {cfg.engine_byok_voice_id}"
    if cfg.engine_voice_id:
        pace = f", at {cfg.engine_speaking_speed:g}x" if cfg.engine_speaking_speed else ""
        return f"platform voice {cfg.engine_voice_id}{pace}"
    return "none chosen"


def _own_key_payload(cfg: AgentConfig) -> dict[str, Any]:
    """The own-key voice and model requests a publish makes after the agent write."""
    tuning = cfg.engine_byok_voice_tuning
    return {
        "byokVoice": cfg.engine_byok_voice_id,
        "byokVoiceTuning": tuning.model_dump(mode="json") if tuning is not None else None,
        "ownModel": cfg.engine_own_model,
        "actions": [tool.model_dump(mode="json") for tool in cfg.action_tools],
    }


def _config_view(cfg: AgentConfig, engine: VoiceEngine) -> PublishView:
    """What our config states, with our call rules where `engine` runs them."""
    ours = runs_our_call_rules(engine)
    instructions = compose_engine_prompt(cfg)
    greeting = compose_first_utterance(cfg)
    settings = (
        SentSetting(
            "languages", "Languages", ", ".join([cfg.language_primary, *cfg.languages_extra])
        ),
        SentSetting("voice", "Voice", _voice(cfg)),
        SentSetting("model", "Language model", cfg.models.llm_model or "the engine's default"),
        SentSetting("temperature", "Temperature", _text(call_temperature(cfg))),
        SentSetting("turn_detection", "Turn detection", cfg.turn_detection),
        SentSetting("interrupt_words", "Words to interrupt", str(cfg.interrupt_words)),
        SentSetting("max_call_seconds", "Longest call", f"{cfg.max_call_duration_s} s"),
        SentSetting(
            "call_instructions",
            "Call rules",
            f"ours, {len(call_instructions(cfg)):,} characters"
            if ours
            else "the engine's defaults",
        ),
    )
    payload = {
        "instructions": instructions,
        "greeting": greeting,
        "settings": [(s.key, s.value) for s in settings],
        "call_rules": call_instructions(cfg) if ours else "",
        "filler": list(cfg.filler_lines),
        "behaviour": {name: getattr(cfg, name) for name in _BEHAVIOUR},
        **_own_key_payload(cfg),
    }
    return PublishView(
        greeting=greeting,
        settings=settings,
        thinking_lines=tuple(cfg.filler_lines),
        built_in_tools=(),
        custom_actions=_actions(cfg),
        digest=_digest(payload, instructions=instructions, greeting=greeting),
    )


def publish_view(engine: VoiceEngine, cfg: AgentConfig) -> PublishView:
    """What a publish of `cfg` on `engine` sends. Raises the adapter's own refusal
    (`ProblemError`) for a config it would refuse to send."""
    return _config_view(cfg, engine)


def publish_digest(engine: VoiceEngine, cfg: AgentConfig) -> PublishDigest:
    return publish_view(engine, cfg).digest


__all__ = [
    "PublishDigest",
    "PublishView",
    "SentSetting",
    "SentTool",
    "publish_digest",
    "publish_view",
]
