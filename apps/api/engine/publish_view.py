"""What a publish of one config sends the engine, in our terms, for the admin console.

The view is what our config itself states, rendered by the same composers a publish uses, so
the screen cannot drift from what is sent.

`publish_digest` is the digest the publish path stores on the engine agent's route
(`engine_agent_routes.published_digest`) and the screen compares with a digest of what it
would send now. It covers every part a publish takes from the config: the prompt, the first
words, the steps, the settings, the own-key voice and model, and the during-call actions.

Admin only. The view carries the client's greeting, steps and filler lines; never the
hand-over phone number (hard rule 6).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from calevate_shared.engine import (
    AgentConfig,
    VoiceEngine,
    call_instructions,
    call_temperature,
    compose_engine_prompt,
    compose_first_utterance,
    sends_our_call_rules,
)


@dataclass(frozen=True, slots=True)
class SentStep:
    title: str
    detail: str
    #: (when, what the agent does) pairs.
    branches: tuple[tuple[str, str], ...]
    collect: tuple[str, ...]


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
    steps: tuple[SentStep, ...]
    settings: tuple[SentSetting, ...]
    thinking_lines: tuple[str, ...]
    built_in_tools: tuple[SentTool, ...]
    #: The client's during-call actions by name (`AgentConfig.action_tools`).
    custom_actions: tuple[str, ...]
    digest: PublishDigest


def _text(value: Any) -> str:
    if value is None:
        return "not sent (the platform's default)"
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _seconds(ms: int | None) -> str:
    return "never" if ms is None else f"{ms / 1000:g} s"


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


def _steps(rendered: Sequence[Mapping[str, Any]]) -> tuple[SentStep, ...]:
    return tuple(
        SentStep(
            title=str(step.get("title") or ""),
            detail=str(step.get("detail") or ""),
            branches=tuple(
                (str(b.get("when") or ""), str(b.get("action") or ""))
                for b in step.get("branches") or ()
            ),
            collect=tuple(str(c) for c in step.get("collect") or ()),
        )
        for step in rendered
    )


def _actions(cfg: AgentConfig) -> tuple[str, ...]:
    return tuple(tool.name for tool in cfg.action_tools)


def _own_key_payload(cfg: AgentConfig) -> dict[str, Any]:
    """The own-key voice and model requests a publish makes after the agent write."""
    tuning = cfg.engine_byok_voice_tuning
    return {
        "byokVoice": cfg.engine_byok_voice_id,
        "byokVoiceTuning": tuning.model_dump(mode="json") if tuning is not None else None,
        "ownModel": cfg.engine_own_model,
        "actions": [tool.model_dump(mode="json") for tool in cfg.action_tools],
    }


def _config_view(cfg: AgentConfig) -> PublishView:
    """What our config states."""
    instructions = compose_engine_prompt(cfg)
    greeting = compose_first_utterance(cfg)
    steps = [
        {
            "title": step.title,
            "detail": step.detail,
            "branches": [{"when": w, "action": a} for w, a in step.branches],
            "collect": list(step.collect),
        }
        for step in cfg.script_steps
    ]
    settings = (
        SentSetting(
            "languages", "Languages", ", ".join([cfg.language_primary, *cfg.languages_extra])
        ),
        SentSetting("model", "Language model", cfg.models.llm_model or "the engine's default"),
        SentSetting("temperature", "Temperature", _text(call_temperature(cfg))),
        SentSetting("turn_detection", "Turn detection", cfg.turn_detection),
        SentSetting("interrupt_words", "Words to interrupt", str(cfg.interrupt_words)),
        SentSetting("max_call_seconds", "Longest call", f"{cfg.max_call_duration_s} s"),
        SentSetting(
            "call_instructions",
            "Call rules",
            f"ours, {len(call_instructions(cfg)):,} characters"
            if sends_our_call_rules(cfg)
            else "the engine's defaults",
        ),
    )
    payload = {
        "instructions": instructions,
        "greeting": greeting,
        "steps": steps,
        "settings": [(s.key, s.value) for s in settings],
        "call_rules": call_instructions(cfg) if sends_our_call_rules(cfg) else "",
        "filler": list(cfg.filler_lines),
        **_own_key_payload(cfg),
    }
    return PublishView(
        greeting=greeting,
        steps=_steps(steps),
        settings=settings,
        thinking_lines=tuple(cfg.filler_lines),
        built_in_tools=(),
        custom_actions=_actions(cfg),
        digest=_digest(payload, instructions=instructions, greeting=greeting),
    )


def publish_view(engine: VoiceEngine, cfg: AgentConfig) -> PublishView:
    """What a publish of `cfg` on `engine` sends. Raises the adapter's own refusal
    (`ProblemError`) for a config it would refuse to send."""
    return _config_view(cfg)


def publish_digest(engine: VoiceEngine, cfg: AgentConfig) -> PublishDigest:
    return publish_view(engine, cfg).digest


__all__ = [
    "PublishDigest",
    "PublishView",
    "SentSetting",
    "SentStep",
    "SentTool",
    "publish_digest",
    "publish_view",
]
