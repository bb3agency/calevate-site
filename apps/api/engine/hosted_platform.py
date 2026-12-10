"""What an engine's own limits mean for our product surfaces.

A `control_plane` engine holds our agent in ITS records, so what it does with our text, which
call settings it follows and where its numbers are bought are vendor facts (hard rule 2 keeps
them in this package). They are needed OUTSIDE the adapter, so each is collected here keyed by
the engine's `name`, and business code asks this module instead of an adapter.

An engine with no entry has no limit we know of: the fake.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Literal

from calevate_shared.config import OWN_KEY_ENGINES, SELECTABLE_ENGINES
from calevate_shared.engine import TurnDetection, VoiceEngine

from apps.api.core.settings import get_settings
from apps.api.engine.bolna import (
    PLATFORM_DOCUMENT_VALUES,
    BolnaEngine,
    call_values,
    number_application_not_accepted,
    plays_background_sound,
)
from apps.api.engine.text_split import split_for_text_cap


@dataclass(frozen=True, slots=True)
class HostedAgentLimits:
    """The ceilings an engine puts on the text we hand it. `None` is "no ceiling known"."""

    #: The agent's whole system prompt, as `compose_engine_prompt` renders it.
    prompt_chars: int | None
    #: The agent-level first utterance (spoken on an inbound call).
    greeting_chars: int | None
    #: The per-call first utterance on an outbound dial.
    call_opening_chars: int | None
    #: Does an outbound dial REQUIRE a first utterance? Where it does, an agent with no
    #: first words at all (both notices off AND no opening line written) cannot place a call.
    call_opening_required: bool
    #: One knowledge document's text.
    kb_text_chars: int | None
    #: Does the engine speak one greeting field verbatim as the whole first utterance? Then
    #: that field holds the agent's opening line AND the notices (`compose_first_utterance`,
    #: D-861). False where the notices are spoken and the model then greets from the prompt.
    greeting_is_first_words: bool = False
    #: The name of the knowledge-search tool, which the prompt names so the agent searches
    #: before saying it does not know.
    knowledge_tool: str | None = None
    #: Do we give the model what our own calls with this person said, on an engine that keeps
    #: no memory (`crm/caller_lookup.earlier_calls`, D-1098)?
    recalls_our_calls: bool = False
    #: How many of a client's own during-call actions one agent may carry. Bolna and our own
    #: loop publish no limit; this is ours, because every tool is read on every turn and a
    #: model picks worse from a long list.
    client_actions_max: int = 12
    #: Is the business's knowledge answered from OUR store, through a tool of ours
    #: (`reliability/engine_actions.KNOWLEDGE`), because the engine keeps none?
    knowledge_is_ours: bool = False


NO_HOSTED_LIMITS: Final = HostedAgentLimits(
    prompt_chars=None,
    greeting_chars=None,
    call_opening_chars=None,
    call_opening_required=False,
    kb_text_chars=None,
)


#: Our tool that searches the business's knowledge, where the engine has no search of its own.
#: One name on every engine, so a prompt, a practice test and a call record say one thing.
OWN_KNOWLEDGE_TOOL: Final = "search_knowledge"

#: Bolna and our own call loop: no ceiling of theirs on our text, the opening line spoken
#: exactly as we send it, and knowledge answered by us.
OWN_KEYS_LIMITS: Final = HostedAgentLimits(
    prompt_chars=None,
    greeting_chars=None,
    call_opening_chars=None,
    call_opening_required=True,
    kb_text_chars=None,
    greeting_is_first_words=True,
    knowledge_tool=OWN_KNOWLEDGE_TOOL,
    recalls_our_calls=True,
    knowledge_is_ours=True,
)

_LIMITS_BY_ENGINE: Final[dict[str, HostedAgentLimits]] = {
    # Every real engine runs calls on our own keys; `fake` runs none.
    **dict.fromkeys(SELECTABLE_ENGINES - {"fake"}, OWN_KEYS_LIMITS),
}

#: The call-behaviour values every agent of an engine is published with that only a deploy
#: can change (`bolna.PLATFORM_DOCUMENT_VALUES`). Values the console sets (filler timing,
#: wording temperature) are republished by saving them (`core/platform_config.LIVE_AGENTS`).
#: Part of `agents/live_apply.platform_prompt_revision`, so a change reaches every live agent
#: by the worker-start republish instead of surfacing as drift on each one.
PLATFORM_AGENT_VALUES: Final[dict[str, dict[str, Any]]] = {
    BolnaEngine.name: PLATFORM_DOCUMENT_VALUES,
}


def hosted_agent_limits(engine: VoiceEngine | str) -> HostedAgentLimits:
    """The text ceilings of `engine`, or `NO_HOSTED_LIMITS`. Takes the NAME as well as an
    adapter, for callers that hold only the engine a row or a request names."""
    name = engine if isinstance(engine, str) else engine.name
    return _LIMITS_BY_ENGINE.get(name, NO_HOSTED_LIMITS)


#: What an engine's knowledge look-up is called, on whichever one a conversation ran.
KNOWLEDGE_TOOLS: Final[frozenset[str]] = frozenset(
    limits.knowledge_tool for limits in _LIMITS_BY_ENGINE.values() if limits.knowledge_tool
)


#: A setting a client or an operator can make on an agent. Named by what it does on a call, so
#: a screen can say what happens instead.
CallSetting = Literal[
    "background_sound",
    "emotion",
    "filler_lines",
    "keeps_asking",
    "loudness",
    "reask",
    "turn_detection",
    "waits_for_hello",
]
#: What Bolna's agent document has no field for (`BolnaEngine._task_config`, `_synthesizer`):
#: its opening plays at once, it asks "are you still there?" once per silence, and it takes no
#: filler line, no re-ask, no loudness and no emotion. Nor a turn detection mode: its recogniser
#: ends the turn after the agent's own pause.
_BOLNA_LACKS: Final[frozenset[CallSetting]] = frozenset(
    {
        "emotion",
        "filler_lines",
        "keeps_asking",
        "loudness",
        "reask",
        "turn_detection",
        "waits_for_hello",
    }
)
#: The modes an operator may choose. An agent saved on `smart`, a model that judges the end of a
#: turn, is treated as `timer_v2`, which is that on our loop.
_TURN_DETECTION_MODES: Final[tuple[TurnDetection, ...]] = ("timer", "ear", "timer_v2")


def settings_not_followed(engine: VoiceEngine | str) -> frozenset[CallSetting]:
    """The settings a call on `engine` would ignore. A screen offers none of them: a control
    that saves and changes nothing is worse than no control."""
    name = engine if isinstance(engine, str) else engine.name
    if name not in OWN_KEY_ENGINES:
        return frozenset()
    if name == BolnaEngine.name:
        return _BOLNA_LACKS | (set() if plays_background_sound() else {"background_sound"})
    # Our own loop follows every one of them (`calevate_shared.voice_session`).
    return frozenset()


def turn_detection_modes(engine: VoiceEngine | str) -> tuple[TurnDetection, ...]:
    """The turn detections an operator may choose between on `engine`; none where it has none."""
    if "turn_detection" in settings_not_followed(engine):
        return ()
    return _TURN_DETECTION_MODES


def remembers_callers(engine: VoiceEngine | str) -> bool:
    """Can an agent on `engine` be told what its earlier calls with this person said? True
    where no real call runs, so the switch can be worked on locally."""
    limits = hosted_agent_limits(engine)
    return limits.recalls_our_calls or limits is NO_HOSTED_LIMITS


def runs_our_call_rules(engine: VoiceEngine | str) -> bool:
    """Do calls on `engine` run on our call rules (`engine.call_instructions`) and the agent's
    own speech-habit block after them? Always on our own keys, where neither engine has rules
    of its own."""
    name = engine if isinstance(engine, str) else engine.name
    return name in OWN_KEY_ENGINES


def bolna_lookup_values(values: dict[str, str]) -> dict[str, str]:
    """What Bolna's caller lookup may answer: every value but those Bolna fills on each call
    itself (`bolna.call_values`)."""
    return call_values(values)


def engine_greeting(engine: VoiceEngine, *, notices: str, first_words: str) -> str:
    """What `engine` holds as an agent's greeting: the field the publish limits measure and
    the read-back compares. `first_words` (the notices and the opening line,
    `compose_first_utterance`) where the engine speaks one field as the whole first
    utterance; `notices` alone where the model greets after them.

    Takes the two strings rather than the agent's config so this module renders nothing:
    every agent rendering in `engine/` goes through `compose_engine_prompt` (hard rule 5's
    guard reads each module there for exactly that)."""
    if hosted_agent_limits(engine).greeting_is_first_words:
        return first_words
    return notices.strip()


#: Engines an operator knows by a name of their own and whose numbers need no console step.
_LABELS: Final[dict[str, str]] = {BolnaEngine.name: "Bolna", "pipecat": "our own call loop"}


def engine_platform_label(engine: VoiceEngine) -> str:
    """The name an OPERATOR knows this engine's vendor by, for operator-facing sentences.

    Never put in a client-facing sentence: which platform runs a client's calls is our
    deployment detail.
    """
    return _LABELS.get(engine.name, "the voice platform")


def number_buying_place(engine: str) -> str | None:
    """Where a new number is bought when our account there sells none through its API, as one
    sentence for an operator; None where it can be bought from our console."""
    cfg = get_settings()
    if engine == BolnaEngine.name and cfg.bolna_telephony_provider == "trunk":
        return "Buy the number from the phone company behind our trunk. It then shows here."
    if engine == "pipecat" and cfg.carrier == "exotel":
        # Its search states a rent in no named currency
        # (`own-loop-findings/2026-12-02/exotel/exophones_api-reference_available-numbers.md`),
        # and a number without a known rent is never bought.
        return "Buy the number in the Exotel dashboard. It then shows here."
    return None


def incoming_calls_blocked(engine: str) -> str | None:
    """Why an incoming call would reach nobody on any number of this account, as one sentence
    for an operator; None when it would be answered."""
    cfg = get_settings()
    if engine == "pipecat" and cfg.carrier == "exotel" and not (cfg.exotel_flow_id or "").strip():
        return (
            "Incoming calls need one answering flow made by hand in Exotel. Make it, then save "
            "its id under Voice engine in Platform configuration. Outgoing calls work without it."
        )
    return None


__all__ = [
    "NO_HOSTED_LIMITS",
    "OWN_KEYS_LIMITS",
    "OWN_KNOWLEDGE_TOOL",
    "CallSetting",
    "HostedAgentLimits",
    "bolna_lookup_values",
    "engine_greeting",
    "engine_platform_label",
    "hosted_agent_limits",
    "incoming_calls_blocked",
    "number_application_not_accepted",
    "number_buying_place",
    "settings_not_followed",
    "split_for_text_cap",
    "turn_detection_modes",
]
