"""The speech our own keys buy, shared by the engines that run on them (D-1097).

On Bolna and on our own call loop every agent hears through Sarvam, thinks with our Gemini
and speaks on one of two rungs: Clear is Sarvam's Bulbul, and on our own loop Gnani's Timbre too
while an operator has it switched on; Studio is Cartesia. This module
holds what does not depend on which of the two engines carries the call: how a voice is
named in our catalogue, the values a dial fills into the prompt, and which of the two voice
keys is installed.

A Clear voice's catalogue id carries its Bulbul generation (`sarvam-v4-kavitha_te_conversation`)
because a v3 voice fails on v4 Flash and the reverse (`bolna-findings/snapshots/2026-12-02/
pages/docs/sarvam-voice.md`), so the model is a fact about the voice and not a second choice
that could disagree with it. A Gnani voice's names its model for the same reason
(`gnani-v3-lakshmi`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Final, Literal
from uuid import UUID

from whyb_shared import gnani_speech, spoken_lines
from whyb_shared.engine import (
    DETAILS_VARIABLE,
    EARLIER_CALLS_VARIABLE,
    LAYER_SEPARATOR,
    NAME_VARIABLE,
    PHONE_VARIABLE,
    PLATFORM_CALL_VARIABLES,
    REASON_VARIABLE,
    TODAY_VARIABLE,
    AgentConfig,
    CallContext,
    ExecutionSnapshot,
    call_details_value,
    call_instructions,
    call_reason_value,
    call_variable_value,
    contact_call_variables,
    introduction_names,
    phone_value,
    said_first_values,
    today_value,
    without_this_call,
)
from whyb_shared.events import CallBilling
from whyb_shared.spoken_style import opening_in

from apps.api.core.brand import SPOKEN_PRODUCT
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.engine.catalogue import OwnVoiceKeyState
from apps.api.engine.forwarding_probe import (
    FORWARDING_TEST_AGENT_NAMES,
    TEST_CALL_MAX_SECONDS,
    TEST_CALL_PURPOSE,
    TEST_CALL_SCRIPT,
    ForwardingLegReport,
)

#: The zone an engine works out the date and time of a call in, sent with a call's values.
CALL_CLOCK: Final[dict[str, str]] = {"timezone": "Asia/Kolkata"}


@dataclass(frozen=True, slots=True)
class KeysInstalled:
    """What putting our keys in an engine's account came to, by setting name."""

    installed: tuple[str, ...]
    #: Not saved on our side, so the engine's own is used and billed.
    missing: tuple[str, ...]


#: One of our keys in an engine's account: there and ours, there and somebody else's, not there,
#: or not saved on our side at all.
KeyHeld = Literal["ours", "another", "absent", "unsaved"]


async def read_bolna_keys(values: Mapping[str, str]) -> dict[str, KeyHeld] | None:
    """`BolnaEngine.own_keys_held` without our values, by Bolna's provider name, for a screen.
    None on a deployment with no Bolna key."""
    from apps.api.engine.bolna import BolnaEngine

    key = values.get("bolna_api_key") or get_settings().bolna_api_key
    if not (key or "").strip():
        return None
    held = await BolnaEngine(api_key=key).own_keys_held(values)
    return {name: state for name, (_value, state) in held.items()}


async def install_bolna_keys(
    values: Mapping[str, str], *, replace_settings: frozenset[str]
) -> KeysInstalled | None:
    """`BolnaEngine.install_own_keys` for a worker holding the stored keys, Bolna's own among
    them. None on a deployment with no Bolna key."""
    from apps.api.engine.bolna import BolnaEngine

    key = values.get("bolna_api_key") or get_settings().bolna_api_key
    if not (key or "").strip():
        return None
    return await BolnaEngine(api_key=key).install_own_keys(
        values, replace_settings=replace_settings
    )


async def read_bolna_account(
    values: Mapping[str, str],
) -> tuple[Decimal | None, int | None] | None:
    """`BolnaEngine.account` for the same worker: the wallet in dollars and the calls it runs at
    once. None on a deployment with no Bolna key."""
    from apps.api.engine.bolna import BolnaEngine

    key = values.get("bolna_api_key") or get_settings().bolna_api_key
    return await BolnaEngine(api_key=key).account() if (key or "").strip() else None


#: The company behind each rung's voice, as `platform_voice_catalog.provider` spells it.
CLEAR_PROVIDER: Final = "sarvam"
STUDIO_PROVIDER: Final = "cartesia"
#: The other company whose voices are Clear, on our own call loop only.
GNANI_PROVIDER: Final = gnani_speech.PROVIDER

_CLEAR_MODELS: Final[dict[str, str]] = {"v4": "bulbul:v4-flash", "v3": "bulbul:v3"}
_CLEAR_ID: Final = re.compile(r"^sarvam-(v3|v4)-([a-z0-9_-]{1,80})$")
_GNANI_ID: Final = re.compile(r"^gnani-(v3|v25)-([a-z]{1,40})$")


@dataclass(frozen=True, slots=True)
class SpokenVoice:
    """The voice an agent speaks, in the provider's own terms."""

    provider: str
    model: str
    voice_id: str


def clear_voice_id(model: str, speaker: str) -> str | None:
    """Our id for a Bulbul voice; None for a generation we do not sell."""
    for generation, name in _CLEAR_MODELS.items():
        if name == model:
            return f"sarvam-{generation}-{speaker}"
    return None


#: The generation whose voices speak every language, used where the chosen one has none.
CLEAR_EVERY_LANGUAGE_MODEL: Final = "bulbul:v3"


def clear_voice_of(voice_id: str | None) -> SpokenVoice | None:
    """The Bulbul voice one of our Clear ids names; None for an id that is not one."""
    matched = _CLEAR_ID.match(voice_id or "")
    if matched is None:
        return None
    return SpokenVoice(CLEAR_PROVIDER, _CLEAR_MODELS[matched.group(1)], matched.group(2))


def gnani_voice_id(model: str, voice: str) -> str | None:
    """Our id for a Gnani voice; None for a model we do not sell."""
    for generation, name in gnani_speech.MODELS.items():
        if name == model:
            return f"{GNANI_PROVIDER}-{generation}-{voice.lower()}"
    return None


def gnani_voice_of(voice_id: str | None) -> SpokenVoice | None:
    """The Gnani voice one of our ids names; None for an id that is not one."""
    matched = _GNANI_ID.match(voice_id or "")
    if matched is None:
        return None
    # Gnani names every voice with one capitalised word.
    return SpokenVoice(
        GNANI_PROVIDER, gnani_speech.MODELS[matched.group(1)], matched.group(2).capitalize()
    )


def spoken_voice(cfg: AgentConfig) -> SpokenVoice:
    """The voice `cfg` names. Refused by name when it names none, or one of another engine's:
    sent on, either would speak a voice nobody chose and nobody priced."""
    if cfg.engine_byok_voice_id:
        return SpokenVoice(
            STUDIO_PROVIDER, get_settings().own_stack_studio_tts_model, cfg.engine_byok_voice_id
        )
    voice = clear_voice_of(cfg.engine_voice_id) or gnani_voice_of(cfg.engine_voice_id)
    if voice is None:
        raise ProblemError(
            kind="business_rule",
            code="engine_voice_not_in_catalogue",
            title="This voice is not offered",
            detail="The agent's voice is not one this account's calls can be spoken in.",
            remediation="Choose a voice from the list on the agent's voice settings.",
        )
    return voice


def ran_on(provider: str | None) -> CallBilling | None:
    """What a call spoken by `provider` is billed as on our own keys: the voice that really spoke
    it, whatever the agent was moved to since (`billing/engine_minutes.rate_key_ran`)."""
    if provider == STUDIO_PROVIDER:
        return CallBilling(keys="llm_voice")
    if provider == CLEAR_PROVIDER:
        return CallBilling(keys="llm", voice_plan="studio")
    if provider == GNANI_PROVIDER:
        # Clear to the client. To us Gnani is paid by the character, as Cartesia is, while the
        # attested Clear minute holds Sarvam's voice.
        return CallBilling(keys="llm", voice_plan="studio", voice_apart=True)
    return None


#: The longest line a preview speaks; each is charged to our key per character.
PREVIEW_TEXT_MAX: Final = 200


def preview_line(text: str | None, language: str | None) -> str:
    """The words a preview speaks: `text`, else our greeting in `language`, else a fixed line
    in English."""
    words = (text or "").strip()
    if len(words) > PREVIEW_TEXT_MAX:
        raise ProblemError(
            kind="validation",
            code="engine_preview_text_too_long",
            title="The preview line is too long",
            detail=f"A preview line can be at most {PREVIEW_TEXT_MAX} characters.",
            remediation="Shorten the line and play it again.",
        )
    if words:
        return words
    greeting = opening_in(language, "inbound") or spoken_lines.lines("handover")["en-IN"]
    return greeting.replace("{business}", SPOKEN_PRODUCT).strip()


def forwarding_test_config(leg: int, *, tenant_id: UUID, recorded: bool) -> AgentConfig:
    """The agent that places leg `leg` of a forwarding test on our own keys. It is no
    client's agent: it has no tools, no knowledge and no number."""
    from apps.api.engine.sarvam_voices import every_language_voice

    return AgentConfig(
        tenant_id=str(tenant_id),
        agent_id=str(tenant_id),
        holder=f"forwarding-test-{leg}",
        name=FORWARDING_TEST_AGENT_NAMES[leg - 1],
        direction="outbound",
        language_primary="en-IN",
        system_prompt=TEST_CALL_SCRIPT,
        opening_line=TEST_CALL_PURPOSE,
        engine_voice_id=every_language_voice(),
        call_is_recorded=recorded,
        max_call_duration_s=TEST_CALL_MAX_SECONDS,
        end_call_on_finish=True,
        detect_machines=False,
    )


def forwarding_leg_report(snapshot: ExecutionSnapshot, cfg: AgentConfig) -> ForwardingLegReport:
    return ForwardingLegReport(
        ended=snapshot.terminal,
        answered=None if snapshot.duration_s is None else snapshot.duration_s > 0,
        seconds=snapshot.duration_s,
        llm_usage=snapshot.llm_usage,
        llm_model=in_call_model(cfg),
    )


def own_key_state() -> OwnVoiceKeyState:
    """Whether our own voice and model keys are installed, as the catalogue asks it. Always
    "switched on": on these engines our keys are the only way a call runs."""
    cfg = get_settings()
    held = bool((cfg.cartesia_api_key or "").strip())
    return OwnVoiceKeyState(
        enabled=True,
        scope="voice",
        complete=held,
        using="own" if held else "none",
        voice_provider=STUDIO_PROVIDER if held else None,
        llm_provider="google" if (cfg.gemini_api_key or "").strip() else None,
        llm_verified=bool((cfg.gemini_api_key or "").strip()),
    )


def missing_own_keys() -> tuple[str, ...]:
    """The settings a call on our own keys cannot run without, by field name. Never Gnani's key:
    without it a Gnani voice's calls speak in its Sarvam stand-in (`gnani_voices`)."""
    cfg = get_settings()
    wanted = ("sarvam_voice_api_key", "gemini_api_key")
    return tuple(name for name in wanted if not (getattr(cfg, name) or "").strip())


#: What the recogniser takes: `saaras:v4` refuses a list past 50 terms of 64 characters
#: (`bolna-findings/snapshots/2026-12-02/pages/docs/sarvam-transcriber.md`).
HEARING_TERMS_MAX: Final = 50
HEARING_TERM_CHARS: Final = 64


def hearing_terms(cfg: AgentConfig) -> list[str]:
    """The names a caller says and a general model mishears: the business's and the agent's,
    each also as the owner taught the voice to say it, because the recogniser writes a
    caller's words in the call's own script."""
    names = introduction_names(name=cfg.spoken_name, business=cfg.business, body=cfg.system_prompt)
    terms: dict[str, None] = {}
    for name in names:
        term = " ".join(name.replace(",", " ").split())
        if 1 < len(term) <= HEARING_TERM_CHARS:
            terms.setdefault(term, None)
    return list(terms)[:HEARING_TERMS_MAX]


def nudge_line(cfg: AgentConfig) -> str:
    """What the agent asks after a caller goes quiet: the business's own words, else the
    line written for the call's language, else a short English hello. These engines have no
    question of their own in the caller's language."""
    if cfg.nudge_phrase and cfg.nudge_phrase.strip():
        return cfg.nudge_phrase.strip()
    entry = "still_there" if cfg.caller_has_screen else "on_the_line"
    written = spoken_lines.lines(entry).get(cfg.language_primary)
    return written or spoken_lines.lines("still_on_call")["en-IN"]


def with_call_frame(composed: str, cfg: AgentConfig) -> str:
    """`composed` (`compose_engine_prompt` of `cfg`) with our call rules in it, as both engines
    on our keys run it: neither has call rules of its own, or a field for ours.

    Our call frame and the agent's speech-habit block (`call_instructions`) go after every
    rule and before this call's values: late enough to weigh, and
    still ahead of what changes per call, so the model's cached prefix covers them."""
    rules = without_this_call(composed)
    return f"{rules}{LAYER_SEPARATOR}{call_instructions(cfg)}{composed[len(rules) :]}"


def in_call_model(cfg: AgentConfig) -> str:
    """The Gemini model this agent answers with: its own choice, else the platform's."""
    return cfg.engine_own_model or get_settings().in_call_model_default


def second_model(cfg: AgentConfig) -> str | None:
    """The other model asked where the agent's own is slow or fails: the console's choice, while
    it may still run on our key and costs what somebody attested (hard rule 7). None asks the
    agent's own again."""
    # Imported here: `agents` reads this package.
    from apps.api.agents.own_model import second_model_refused

    chosen = get_settings().own_loop_second_model
    if chosen is None or chosen == in_call_model(cfg) or second_model_refused(chosen) is not None:
        return None
    return chosen


def call_variables(to: str, ctx: CallContext, *, opening: str) -> dict[str, str]:
    """Every value a dial fills into the prompt, each platform field present.

    A field left out is spoken or read as its own name on an engine that keeps an unfilled
    placeholder visible, so a field with nothing in it is sent empty. The platform's own
    values win a name, then the client's caller lookup, then the person's list columns.
    """
    columns = contact_call_variables(dict(ctx.contact_details))
    named = {key: call_variable_value(value) for key, value in ctx.fields.items()}
    platform = {
        PHONE_VARIABLE: phone_value(to),
        DETAILS_VARIABLE: call_details_value(dict(ctx.contact_details)),
        REASON_VARIABLE: call_reason_value(ctx.context_note),
        NAME_VARIABLE: call_variable_value(ctx.lead_name) if ctx.lead_name else "",
        TODAY_VARIABLE: today_value(datetime.now(UTC)),
        EARLIER_CALLS_VARIABLE: ctx.earlier_calls,
        **said_first_values(opening),
    }
    blank = dict.fromkeys(PLATFORM_CALL_VARIABLES, "")
    return {**blank, **columns, **named, **{k: v for k, v in platform.items() if v}}


__all__ = [
    "CALL_CLOCK",
    "CLEAR_EVERY_LANGUAGE_MODEL",
    "CLEAR_PROVIDER",
    "GNANI_PROVIDER",
    "HEARING_TERMS_MAX",
    "PREVIEW_TEXT_MAX",
    "STUDIO_PROVIDER",
    "KeyHeld",
    "KeysInstalled",
    "SpokenVoice",
    "call_variables",
    "clear_voice_id",
    "clear_voice_of",
    "gnani_voice_id",
    "gnani_voice_of",
    "hearing_terms",
    "in_call_model",
    "install_bolna_keys",
    "missing_own_keys",
    "nudge_line",
    "own_key_state",
    "preview_line",
    "ran_on",
    "read_bolna_keys",
    "second_model",
    "spoken_voice",
    "with_call_frame",
]
