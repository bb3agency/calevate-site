"""What a hosted engine's own limits and console mean for our product surfaces.

A `control_plane` engine holds our agent in ITS records, so some of our text has to fit
ITS fields, and some of our setup happens in ITS console rather than through an API. Both
are vendor facts (hard rule 2 keeps them in this package), and both are needed OUTSIDE the
adapter: the publish path must refuse an agent that will not fit before anything is written
to the vendor, and the admin numbers screen must tell an operator which console steps make
a phone ring. So each adapter's ceilings are collected here from the adapter's own
constants, keyed by its `name`, and business code asks this module instead of an adapter.

An engine with no entry has no limit we know of and no console step to show — the answer
for every engine whose agents and numbers we manage ourselves.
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
from apps.api.engine.thinnest import (
    CALL_SECONDS_MAX,
    ENGINE_ADDED_PROMPT_CHARS,
    ENGINE_DEFAULT_CALL_RULES_CHARS,
    GREETING_MAX_CHARS,
    INSTRUCTIONS_MAX_CHARS,
    KB_TEXT_MAX_CHARS,
    PLATFORM_AGENT_FIELDS,
    PLATFORM_VOICE_VALUES,
    PURPOSE_MAX_CHARS,
)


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
    #: Does the engine hold the business facts (the prompt's [T0 FACTS] block) as a knowledge
    #: document instead of in the prompt? On ThinnestAI the prompt is re-sent on every turn
    #: and costs on each one, so the facts move out and the prompt holds the rules and the script
    #: (founder's decision, 6 Oct 2026; `agents/engine_facts.py`).
    facts_in_knowledge: bool = False
    #: Does the engine speak one greeting field verbatim as the whole first utterance? Then
    #: that field holds the agent's opening line AND the notices (`compose_first_utterance`,
    #: D-861). False where the notices are spoken and the model then greets from the prompt.
    greeting_is_first_words: bool = False
    #: The engine's own name for its knowledge-search tool, which the prompt names so the
    #: agent searches before saying it does not know. ThinnestAI's is `search_knowledge`, on
    #: whenever the agent has knowledge (`thinnest-findings/mirror/snapshots/2026-10-08/
    #: pages/api-reference/tools/list-built-in-tools.md:673-690`).
    knowledge_tool: str | None = None
    #: Does the engine hold the script's stages in a step list of its own? ThinnestAI's
    #: agent has `steps` (at most 12, update-agent.md:588-595), which its console says
    #: "replace the script in its prompt", so the stages go there and leave `instructions`.
    native_steps: bool = False
    #: The longest call the engine will run, in seconds (ThinnestAI: `voice.maxCallSeconds`
    #: 60-1200). None where our own ceiling is the only one.
    call_seconds_max: int | None = None
    #: Does the engine give the model what earlier calls with this person said, in a section
    #: of its own? The prompt then carries only the rule not to invent an earlier call
    #: (`AgentConfig.caller_memory_in_engine`, D-814, D-973).
    remembers_callers: bool = False
    #: Do we give the model what our own calls with this person said, on an engine that keeps
    #: no memory (`crm/caller_lookup.earlier_calls`, D-1098)?
    recalls_our_calls: bool = False
    #: About how many characters the engine adds around our prompt on every turn (its own
    #: rules, outside `prompt_chars`). None where it adds nothing we know of.
    added_prompt_chars: int | None = None
    #: The engine's default call rules, added on top of `added_prompt_chars` on every turn of
    #: an agent that does not replace them (ours do while `engine_call_instructions` is on,
    #: D-850). None where the engine has no such default.
    default_call_rules_chars: int | None = None
    #: How many of a client's own during-call actions one agent may carry. ThinnestAI says
    #: "Eight tools per agent" and that its calendar and spreadsheet switches "share one
    #: budget: eight on at once" (snapshots/2026-10-08/pages/agent/actions.md:55-57, :213);
    #: the pages do not say whether custom actions count toward it. Our three platform actions
    #: plus four of the client's is seven, UNKNOWN whether the built-in tools also count
    #: (OPERATIONS gate A-6). Bolna and our own loop publish no limit; theirs is ours, because
    #: every tool is read on every turn and a model picks worse from a long list.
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

#: ThinnestAI's field ceilings, read from the adapter that sends the fields so there is one
#: copy of each. VERIFIED-VENDOR-DOCS, `thinnest-findings/mirror/snapshots/2026-10-07/pages/`:
#: `instructions` up to 20,000 characters and `greeting` up to 200
#: (`api-reference/agents/update-agent.md:426-436`); a call's `purpose` is required, spoken
#: first, under 300 (`api-reference/calls/place-call.md:7`); knowledge `text` capped at
#: 200,000 (6 Oct record, `pages/api-reference/knowledge.md:52`).
THINNEST_LIMITS: Final = HostedAgentLimits(
    prompt_chars=INSTRUCTIONS_MAX_CHARS,
    greeting_chars=GREETING_MAX_CHARS,
    call_opening_chars=PURPOSE_MAX_CHARS,
    call_opening_required=True,
    kb_text_chars=KB_TEXT_MAX_CHARS,
    facts_in_knowledge=True,
    # `ThinnestEngine._agent_body` sends `compose_first_utterance` as `greeting`.
    greeting_is_first_words=True,
    knowledge_tool="search_knowledge",
    native_steps=True,
    call_seconds_max=CALL_SECONDS_MAX,
    # `voice.pastConversations` (`ThinnestEngine._agent_body`): the engine reads the person's
    # earlier conversations to the model in its own fenced section after our instructions
    # (`channels/voice.md:218-249` of the 18 Oct 2026 snapshot; prompt order VENDOR-STATED,
    # ThinnestAI email of 18 Oct 2026), and no dial or lookup of ours fills a memory slot.
    remembers_callers=True,
    added_prompt_chars=ENGINE_ADDED_PROMPT_CHARS,
    default_call_rules_chars=ENGINE_DEFAULT_CALL_RULES_CHARS,
    client_actions_max=4,
)

#: Our tool that searches the business's knowledge, where the engine has no search of its own.
#: The same name as ThinnestAI's built-in one, so a prompt, a practice test and a call record
#: say one thing on every engine.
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
    # Every engine but ThinnestAI runs real calls on our own keys; `fake` runs none.
    **dict.fromkeys(SELECTABLE_ENGINES - {"fake"}, OWN_KEYS_LIMITS),
    "thinnest": THINNEST_LIMITS,
}

#: The call-behaviour values every agent of an engine is published with that only a deploy
#: can change (`thinnest.PLATFORM_VOICE_VALUES` and `PLATFORM_AGENT_FIELDS`): interruptions,
#: cross-channel recall, the vocabulary rule. Values the console sets (filler timing, wording
#: temperature) are republished by saving them (`core/platform_config.LIVE_AGENTS`). Part
#: of `agents/live_apply.platform_prompt_revision`, so a change reaches every live agent by
#: the worker-start republish instead of surfacing as drift on each one.
PLATFORM_AGENT_VALUES: Final[dict[str, dict[str, Any]]] = {
    "thinnest": {**PLATFORM_VOICE_VALUES, **PLATFORM_AGENT_FIELDS},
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
#: Every mode, and the ones our loop tells apart: ThinnestAI's `smart` is a model that judges the
#: end of a turn, which on our loop is `timer_v2`, and an agent left on it is treated so.
_TURN_DETECTION_MODES: Final[tuple[TurnDetection, ...]] = ("timer", "ear", "smart", "timer_v2")
_OWN_LOOP_MODES: Final[tuple[TurnDetection, ...]] = ("timer", "ear", "timer_v2")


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
    name = engine if isinstance(engine, str) else engine.name
    return _OWN_LOOP_MODES if name in OWN_KEY_ENGINES else _TURN_DETECTION_MODES


def turn_pause_counts(engine: VoiceEngine | str, mode: TurnDetection) -> bool:
    """Does the agent's own pause have a part in ending a turn? Always on our keys, where it is
    the recogniser's; not under ThinnestAI's check, which is sent no pause."""
    name = engine if isinstance(engine, str) else engine.name
    return name in OWN_KEY_ENGINES or mode != "timer_v2"


def remembers_callers(engine: VoiceEngine | str) -> bool:
    """Can an agent on `engine` be told what its earlier calls with this person said? True
    where no real call runs, so the switch can be worked on locally."""
    limits = hosted_agent_limits(engine)
    return limits.remembers_callers or limits.recalls_our_calls or limits is NO_HOSTED_LIMITS


def runs_our_call_rules(engine: VoiceEngine | str) -> bool:
    """Do calls on `engine` run on our call rules (`engine.call_instructions`) and the agent's
    own speech-habit block after them? Always on our own keys, where neither engine has rules of
    its own; behind the console's switch on ThinnestAI, where ours replace the defaults."""
    name = engine if isinstance(engine, str) else engine.name
    if name in OWN_KEY_ENGINES:
        return True
    return name == "thinnest" and get_settings().thinnest_call_instructions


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


@dataclass(frozen=True, slots=True)
class EngineNumberConsole:
    """Where an engine's numbers are rented, when that is a console step.

    Exists for engines that rent numbers only in their own console (`provision_number`
    refuses by name there): the admin numbers screen lists what the engine holds, offers
    to record each for the client, and shows these steps instead of a buy button that
    would refuse.
    """

    platform_label: str
    steps: tuple[str, ...]
    notes: tuple[str, ...]


#: ThinnestAI: renting is a console step; recording and attaching are ours (D-691,
#: `campaigns/engine_numbers.py`). Steps paraphrase
#: `channels/phone-numbers.md:29-56` (rent and point), `:77-84` (Indian KYC), `:488-512`
#: (Inbound and Outbound pickers), `:431-434` (Dial-out ready), `:664-669` (140-series for
#: promotional calls), `:457-463` and `:615-619` (owner/admin only; releasing is permanent).
THINNEST_NUMBER_CONSOLE: Final = EngineNumberConsole(
    platform_label="ThinnestAI",
    steps=(
        "In the ThinnestAI console, open Phone Numbers in the main sidebar and choose "
        "Buy / Import number.",
        "Pick India, and a city if you want a local code, then choose a number and confirm "
        "its monthly price. An Indian number is issued only after the business's KYC "
        "clears, on the KYC tab of the same page.",
        "Leave Inbound and Outbound empty in that console. Back here, the number appears "
        "in the list above: choose Record this number. A rented number is priced at the "
        "attested monthly rate from today.",
        "Attach the recorded number to this client's agent on this page. Calevate points "
        "the number at the agent on ThinnestAI and keeps it that way; a change made in "
        "their console is put back by the daily number check.",
        "Ring the number. You should hear the agent's first words (any notices switched "
        "on, then its opening line), then the agent.",
    ),
    notes=(
        "Promotional calls in India need a 140-series number registered with DLT. An "
        "ordinary number is for service and transactional calls only.",
        "Renting, moving and releasing numbers needs an owner or admin on the ThinnestAI "
        "workspace. Releasing a rented number is permanent.",
    ),
)

_NUMBER_CONSOLE_BY_ENGINE: Final[dict[str, EngineNumberConsole]] = {
    "thinnest": THINNEST_NUMBER_CONSOLE
}


#: Engines an operator knows by a name of their own and whose numbers need no console step.
_LABELS: Final[dict[str, str]] = {BolnaEngine.name: "Bolna", "pipecat": "our own call loop"}


def engine_platform_label(engine: VoiceEngine) -> str:
    """The name an OPERATOR knows this engine's vendor by, for operator-facing sentences.

    Never put in a client-facing sentence: which platform runs a client's calls is our
    deployment detail.
    """
    console = _NUMBER_CONSOLE_BY_ENGINE.get(engine.name)
    if console is not None:
        return console.platform_label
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


def engine_number_console(engine: VoiceEngine | str) -> EngineNumberConsole | None:
    """The console steps for `engine`'s numbers, or `None` where we manage them ourselves.

    Takes the engine NAME as well as an adapter, for callers that hold only the configured
    name (`campaigns/provisioning.provisioning_not_configured`).
    """
    name = engine if isinstance(engine, str) else engine.name
    return _NUMBER_CONSOLE_BY_ENGINE.get(name)


__all__ = [
    "NO_HOSTED_LIMITS",
    "OWN_KEYS_LIMITS",
    "OWN_KNOWLEDGE_TOOL",
    "THINNEST_LIMITS",
    "THINNEST_NUMBER_CONSOLE",
    "CallSetting",
    "EngineNumberConsole",
    "HostedAgentLimits",
    "bolna_lookup_values",
    "engine_greeting",
    "engine_number_console",
    "engine_platform_label",
    "hosted_agent_limits",
    "incoming_calls_blocked",
    "number_application_not_accepted",
    "number_buying_place",
    "settings_not_followed",
    "split_for_text_cap",
    "turn_detection_modes",
    "turn_pause_counts",
]
