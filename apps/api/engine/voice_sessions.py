"""One agent and one call, as the session our loop runs on (D-1097).

Pure: everything is passed in, so what a caller will hear is a function of the agent's record
and the call's facts, and the same call opened twice gets the same session. The database half
is `worker/voice_service`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal, cast

from pydantic import SecretStr
from whyb_shared import call_words, voice_lines
from whyb_shared.call_script import (
    business_names_of,
    compiled_waits,
    fill_spoken_line,
    pronunciations_of,
    substitute_variables,
)
from whyb_shared.engine import (
    AgentConfig,
    HandoffSpec,
    TurnDetection,
    call_temperature,
    compose_engine_prompt,
    compose_first_utterance,
)
from whyb_shared.events import CallDirection
from whyb_shared.opening_notices import says_ai, says_recorded
from whyb_shared.speech_stops import OpenStep, SpeechRules
from whyb_shared.spoken_names import Names, SaidName, names_together
from whyb_shared.spoken_numbers import spoken_figures
from whyb_shared.spoken_style import style_for
from whyb_shared.voice_session import (
    EDITED_WORDS_MAX,
    LINE_TOOLS,
    NAMES_MAX,
    SWAPS_MAX,
    CallManners,
    CameBack,
    HandOver,
    HearingConfig,
    LoopTuning,
    SessionKeys,
    SessionTool,
    SpeakingConfig,
    SpeechProvider,
    StandInVoice,
    ThinkingConfig,
    TurnTaking,
    VoiceSession,
)

from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine.gnani_voices import stand_in_for
from apps.api.engine.in_call_actions import CALL_ID_HEADER, SECRET_HEADER
from apps.api.engine.own_stack import (
    CLEAR_PROVIDER,
    GNANI_PROVIDER,
    STUDIO_PROVIDER,
    SpokenVoice,
    in_call_model,
    nudge_line,
    second_model,
    spoken_voice,
    takes_emotion,
    with_call_frame,
)
from apps.api.engine.voice_records import HeldAgent

log = get_logger(__name__)

#: Our turn detection in the loop's words. `smart`, a model that judges the end of a turn, is
#: what agents saved before `timer_v2` hold.
_TURN_MODES: Final[dict[TurnDetection, Literal["timer", "ear", "check"]]] = {
    "timer": "timer",
    "ear": "ear",
    "smart": "check",
    "timer_v2": "check",
}
_OfficeSound = Literal["office", "office-quiet"]
#: Cartesia reads digits, dates and amounts by the locale it is told, apart from the language it
#: speaks (`own-loop-findings/2026-12-03/cartesia/advanced-capabilities.md`, "Hindi voice, English
#: digit reading"). This is the one for a language whose figures are said the English way.
_ENGLISH_FIGURES: Final = "en-IN"


def call_prompt(agent: HeldAgent) -> str:
    """The instructions a call on this agent runs on, its `{{fields}}` still to be filled."""
    if agent.override is not None:
        return agent.override[1]
    composed = compose_engine_prompt(agent.config)
    return with_call_frame(composed, agent.config)


def first_words(agent: HeldAgent) -> str:
    """What this agent says before anybody speaks, unless the dial brings its own words."""
    return agent.override[0] if agent.override else compose_first_utterance(agent.config)


def prompt_digest(prompt: str) -> str:
    return hashlib.sha256(prompt.encode()).hexdigest()


#: Each voice's company in the loop's words.
_PROVIDERS: Final[dict[str, SpeechProvider]] = {
    CLEAR_PROVIDER: "sarvam",
    STUDIO_PROVIDER: "cartesia",
    GNANI_PROVIDER: "gnani",
}


def _speaking(cfg: AgentConfig, *, own_voice: bool) -> SpeakingConfig:
    """`own_voice` False: a Gnani voice that cannot be used now is spoken by its stand-in from
    the first word."""
    voice = spoken_voice(cfg)
    stand_in = stand_in_for(cfg.engine_voice_id) if voice.provider == GNANI_PROVIDER else None
    if stand_in is not None and not own_voice:
        voice, stand_in = SpokenVoice(CLEAR_PROVIDER, stand_in.model, stand_in.speaker), None
    tuning = cfg.engine_byok_voice_tuning
    speed = tuning.speed if tuning is not None else cfg.engine_speaking_speed
    provider = _PROVIDERS[voice.provider]
    return SpeakingConfig(
        provider=provider,
        model=(tuning.model if tuning is not None else None) or voice.model,
        voice=voice.voice_id,
        language=cfg.language_primary,
        speed=float(speed) if speed is not None else None,
        volume=float(tuning.volume) if tuning is not None and tuning.volume is not None else None,
        # Kept on the agent, so it is there again if the agent's language changes to English.
        emotion=tuning.emotion
        if tuning is not None and takes_emotion(cfg.language_primary)
        else None,
        dictionary_id=tuning.dictionary_id if tuning is not None else None,
        other_languages=list(cfg.languages_extra),
        read_numbers_as=_ENGLISH_FIGURES
        if provider == STUDIO_PROVIDER and _figures_in_english(cfg.language_primary)
        else None,
        stand_in=StandInVoice(model=stand_in.model, voice=stand_in.speaker)
        if stand_in is not None
        else None,
    )


def _figures_in_english(language: str) -> bool:
    """Whether the founder's number rules for `language` have prices said the English way
    (`spoken_style.json`, `number_rules`). The model is told to write them in words; this is for
    the digits it lets through."""
    style = style_for(language)
    return style is not None and not style.native_price_words


def _turn_taking(cfg: AgentConfig) -> TurnTaking:
    """The word lists as they stand now, for the languages this agent speaks and English, which
    every call has some of."""
    settings = get_settings()
    spoken = dict.fromkeys(
        tag.split("-")[0].lower() for tag in (cfg.language_primary, *cfg.languages_extra, "en-IN")
    )
    stalls = call_words.table("turn_checks.stall_words")

    def listed(name: str, stall: str = "") -> list[str]:
        by_language = call_words.table(f"turn_taking.{name}")
        found: dict[str, None] = {}
        for language in spoken:
            found.update(dict.fromkeys(by_language.get(language, ())))
            found.update(dict.fromkeys(stalls.get(language, {}).get(stall, ())))
        return list(found)

    return TurnTaking(
        mode=_TURN_MODES[cfg.turn_detection],
        early_answers=cfg.early_answers,
        unfinished_wait_ms=settings.own_loop_unfinished_wait_ms,
        number_wait_ms=settings.own_loop_number_wait_ms,
        noise_wait_ms=settings.own_loop_noise_wait_ms,
        listening=listed("listening", "acknowledgements"),
        stop=listed("stop", "waits"),
        more_to_come=listed("more_to_come"),
        twice=listed("twice"),
        thrice=listed("thrice"),
        digits=[
            *call_words.words("turn_checks._DIGIT_WORDS.1"),
            *call_words.words("turn_checks._DIGIT_WORDS.2"),
            call_words.say("turn_checks._DIGIT_WORDS.3"),
            *call_words.words("turn_checks._DIGIT_WORDS.4"),
            *call_words.words("turn_taking.english_digits"),
        ],
        number_question=call_words.say("turn_checks._PHONE_NUMBER"),
        keypad_wait_ms=settings.own_loop_keypad_wait_ms,
        ask_after_quiet_ms=settings.own_loop_ask_after_quiet_ms,
    )


def _manners(
    agent: HeldAgent, *, direction: CallDirection, time_limit_s: int, first_part: bool
) -> CallManners:
    cfg = agent.config
    settings = get_settings()
    if agent.override is not None:
        # It says one sentence and goodbye; the limits only bound a caller who stays on.
        return CallManners(
            max_call_seconds=min(time_limit_s, settings.stopped_agent_call_seconds),
            end_when_finished=True,
            interrupt_words=cfg.interrupt_words,
            end_after_silence_s=settings.stopped_agent_silence_seconds,
            filler_after_ms=cfg.thinking_delay_ms,
            goodbye_wait_ms=settings.own_loop_goodbye_wait_ms,
        )
    placed = direction == "outbound"
    return CallManners(
        max_call_seconds=time_limit_s,
        end_when_finished=cfg.end_call_on_finish,
        interrupt_words=cfg.interrupt_words,
        # Somebody who rang is waiting to be greeted; only the person we rang says hello first.
        wait_to_open_ms=(cfg.opening_wait_ms or settings.own_loop_opening_wait_ms)
        if placed and cfg.opening_waits_for_caller
        else None,
        nudge_after_s=cfg.nudge_after_seconds,
        nudge_count=cfg.nudge_count if cfg.nudge_after_seconds else 0,
        nudge_phrase=nudge_line(cfg),
        end_after_silence_s=cfg.end_after_silence_seconds,
        filler_lines=list(cfg.filler_lines)[:20],
        filler_after_ms=cfg.thinking_delay_ms,
        filler_repeat_ms=cfg.thinking_repeat_ms,
        lookup_filler_after_ms=settings.own_loop_lookup_filler_ms,
        reask_after_ms=cfg.reask_after_ms or None,
        background_sound=cast(_OfficeSound | None, cfg.ambience),
        background_volume_pct=cfg.ambience_volume_pct,
        # Only when the line is first answered: a later part continues a conversation with a
        # person, where a mailbox check would hold the agent's speech and could hang up on them.
        leave_on_voicemail=placed and first_part and cfg.detect_machines,
        voicemail_hold_opening=settings.own_loop_voicemail_hold_opening,
        voicemail_quiet_ms=settings.own_loop_voicemail_quiet_ms,
        voicemail_message=settings.own_loop_voicemail_message,
        voicemail_message_wait_ms=settings.own_loop_voicemail_message_wait_ms,
        goodbye_wait_ms=settings.own_loop_goodbye_wait_ms,
        nudge_answer_ms=settings.own_loop_nudge_answer_ms,
        wrap_up_s=settings.own_loop_wrap_up_seconds,
    )


def speech_rules(prompt: str) -> SpeechRules:
    """Which mistakes of an agent on these instructions are stopped before they are heard."""
    settings = get_settings()
    return SpeechRules(
        repeats=settings.own_loop_stop_repeats,
        steps=settings.own_loop_stop_steps,
        wording=settings.own_loop_stop_wording,
        guesses=settings.own_loop_stop_guesses,
        ask_again=settings.own_loop_ask_again,
        ask_again_limit_ms=settings.own_loop_ask_again_limit_ms,
        ask_again_filler_ms=settings.own_loop_ask_again_filler_ms,
        steps_waiting=[
            OpenStep(action=action[:600], wait_for=wait[:600])
            for action, wait in compiled_waits(prompt)[:200]
        ],
    )


def _edited_words() -> dict[str, Any] | None:
    """The word lists edited on the console. None, which keeps the loop on the lists it has, when
    they are too long to send while a caller waits."""
    edited = call_words.edited()
    size = len(json.dumps(edited, ensure_ascii=False))
    if size > EDITED_WORDS_MAX:
        log.error("voice_session_words_too_long", extra={"characters": size})
        return None
    return edited


def _hearing_language(cfg: AgentConfig) -> str | None:
    """The language the recogniser is told, or None to let it find each turn's own.

    Told wherever it can be: under `auto` a short Telugu "yes" was heard as Marathi (D-984). English
    beside the main language is no reason not to, because the recogniser writes the English words of
    an Indian-language call in that language's letters (`own-loop-findings/2026-12-03/sarvam/
    speech-to-text_keyterms.md`, "Choosing the transcription mode"). With another Indian language
    it must be free to hear that one, and the loop has a turn it takes for a language the agent does
    not speak heard again (`providers.Hearing`)."""
    others = {tag.split("-")[0].lower() for tag in cfg.languages_extra}
    main = cfg.language_primary
    return main if others <= {"en", main.split("-")[0].lower()} else None


def said_names(cfg: AgentConfig) -> list[SaidName]:
    """What the agent's script teaches, then what its business does, then the two names everybody
    says, as they are written."""
    own = [(name, name) for name in (cfg.business, cfg.spoken_name) if name.strip()]
    body = cfg.system_prompt
    return names_together(pronunciations_of(body), business_names_of(body), own)[:NAMES_MAX]


_SENTENCE: Final = re.compile(r".+?(?:[.?!।](?=\s)|$)\s*", re.DOTALL)


def _ready_to_say(opening: str, cfg: AgentConfig) -> str:
    """`opening` with its figures written out and the names the business teaches, and every sentence
    that says a notice as it was (hard rule 5). The names the agent's own script teaches are in it
    already (`engine.said_as_taught`)."""
    names = Names(business_names_of(cfg.system_prompt))

    def said(plain: str) -> str:
        return names.put_back(spoken_figures(names.hold(plain), cfg.language_primary))

    out, plain = "", ""
    for sentence in _SENTENCE.findall(opening):
        if sentence.strip() in cfg.opening_line or says_ai(sentence) or says_recorded(sentence):
            out, plain = out + said(plain) + sentence, ""
        else:
            plain += sentence
    return out + said(plain)


def opening_words(agent: HeldAgent, values: Mapping[str, str | None], *, brought: str = "") -> str:
    """The opening exactly as the loop says it, which changes nothing in it
    (`manners.Conductor.say`, `as_written`): what sound made ahead of a call has to match.
    `brought`: the first words a dial came with; a stopped agent says its own line whatever came."""
    said = brought if brought and agent.override is None else first_words(agent)
    return _ready_to_say(fill_spoken_line(said, dict(values)), agent.config).strip()


def _word_swaps(cfg: AgentConfig) -> dict[str, list[tuple[str, str]]]:
    swaps: dict[str, list[tuple[str, str]]] = {}
    for tag in (cfg.language_primary, *cfg.languages_extra):
        style = style_for(tag)
        if style is not None:
            swaps[style.tag] = list(style.speech_swaps[:SWAPS_MAX])
    return swaps


def session_tools(agent: HeldAgent, *, secret: str | None, call_ref: str) -> list[SessionTool]:
    """What the agent can do on this call. None while it is stopped, and none without the
    secret our own door asks for: a tool that can only be refused is worse than no tool.

    A business's action named like something the loop does itself is sent under another name:
    the model is refused two functions of one name, and then the whole call fails."""
    if agent.override is not None or secret is None:
        return []
    return [
        SessionTool(
            name=f"our_{tool['name']}" if tool["name"] in LINE_TOOLS else str(tool["name"]),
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
    #: Which time on the line this is, and where the call stood when the caller came back.
    part: int = 0
    came_back: CameBack | None = None
    #: They came back before the agent had said a word, so the opening is still owed.
    unopened: bool = False
    comes_back: bool = False
    #: The agent's own voice may be used. Only a Gnani voice is ever asked about
    #: (`worker/gnani_places`).
    own_voice: bool = True


def build_session(agent: HeldAgent, call: SessionCall) -> VoiceSession:
    cfg = agent.config
    settings = get_settings()
    values: dict[str, str | None] = {**call.values}
    prompt = substitute_variables(call_prompt(agent), values)
    speaking = _speaking(cfg, own_voice=call.own_voice)
    return VoiceSession(
        engine_call_id=call.ref,
        direction=call.direction,
        system_prompt=prompt,
        prompt_sha256=prompt_digest(prompt),
        # A caller who came back has heard the opening and the notices in it, unless the line broke
        # before it was said.
        first_words=""
        if call.came_back is not None and not call.unopened
        else opening_words(agent, values, brought=call.opening),
        hearing=HearingConfig(
            model=settings.own_stack_stt_model,
            language=_hearing_language(cfg),
            # No key terms: a name given as one came back for words nobody could make out (D-948).
            silence_ms=min(max(cfg.turn_silence_ms, 100), 3000),
            threshold=settings.own_loop_speech_threshold_percent / 100,
            min_speech_ms=settings.own_loop_min_speech_ms,
        ),
        thinking=ThinkingConfig(
            model=in_call_model(cfg),
            temperature=call_temperature(cfg),
            max_tokens=cfg.max_reply_tokens,
            second_after_ms=settings.own_loop_second_request_ms,
            second_share_pct=settings.own_loop_second_request_share_pct,
            second_model=second_model(cfg),
        ),
        speaking=speaking,
        keys=SessionKeys(
            sarvam=SecretStr(settings.sarvam_voice_api_key or ""),
            google=SecretStr(settings.gemini_api_key or ""),
            cartesia=SecretStr(settings.cartesia_api_key or "")
            if speaking.provider == STUDIO_PROVIDER
            else None,
            gnani=SecretStr(settings.gnani_api_key or "")
            if speaking.provider == GNANI_PROVIDER
            else None,
        ),
        turn_taking=_turn_taking(cfg),
        tools=session_tools(agent, secret=call.secret, call_ref=call.ref),
        hand_over=HandOver(trigger=call.hand_over.trigger, say_before=call.hand_over.spoken_line)
        if call.hand_over is not None and (agent.override is None or agent.forward is not None)
        else None,
        manners=_manners(
            agent,
            direction=call.direction,
            time_limit_s=call.time_limit_s,
            first_part=call.part == 0 and call.came_back is None,
        ),
        own_lines={
            tag: voice_lines.lines_for(tag) for tag in (cfg.language_primary, *cfg.languages_extra)
        },
        recording_url=SecretStr(call.recording_url) if call.recording_url else None,
        part=call.part,
        came_back=call.came_back,
        comes_back=call.comes_back,
        loop=LoopTuning(
            speculation_timeout_ms=settings.own_loop_speculation_timeout_ms,
            idle_seconds=settings.own_loop_idle_seconds,
            heartbeat_seconds=settings.own_loop_stall_seconds,
            voice_failover=settings.own_loop_voice_failover,
            first_sound_ms=settings.own_loop_first_sound_ms,
        ),
        speech=speech_rules(prompt),
        edited_words=_edited_words(),
        word_swaps=_word_swaps(cfg),
        speech_swaps=_word_swaps(cfg),
        said_names=said_names(cfg),
    )


__all__ = [
    "SessionCall",
    "build_session",
    "call_prompt",
    "first_words",
    "opening_words",
    "prompt_digest",
    "said_names",
    "session_tools",
    "speech_rules",
]
