"""What our own call loop and our API say to each other about one call (D-1097).

`apps/voice-worker` runs on another machine and holds one standing secret. Everything a call
needs arrives in `VoiceSession` when the call connects, the keys included, so a change in the
console reaches the next call and nothing about a client is baked into the loop's image. What
happened comes back once, as `CallReport`.

The loop reports what it heard, said and spent. It decides nothing about money, tenants or
which row a call belongs to: those stay with the API, which resolves the call from a claim it
signed itself.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from calevate_shared.events import CallDirection, Speaker

#: The loop's routes on the API.
SESSIONS_PATH: Final = "/v1/worker/voice"

#: Strict for whoever WRITES one of these, so a misspelt field fails where it was written. Whoever
#: RECEIVES one validates with `extra="ignore"`: the loop and the API are deployed apart, and a
#: field only one of them knows must not cost a call or its report.
_STRICT = ConfigDict(extra="forbid")

CarrierName = Literal["plivo", "exotel"]
SpeechProvider = Literal["sarvam", "cartesia"]

_Ref = Annotated[str, Field(min_length=1, max_length=200)]
_Phone = Annotated[str, Field(max_length=32)]


class OpenSession(BaseModel):
    """A call whose audio has just reached the loop, as the carrier described it."""

    model_config = _STRICT

    carrier: CarrierName
    carrier_call_id: _Ref
    #: The claim our answer document put in the stream address, and its signature. Empty on a
    #: carrier whose stream address is fixed in its console; the API then asks the carrier.
    claim: str = Field(default="", max_length=400)
    signature: str = Field(default="", max_length=128)
    from_number: _Phone = ""
    to_number: _Phone = ""


class HearingConfig(BaseModel):
    model_config = _STRICT

    provider: Literal["sarvam"] = "sarvam"
    model: str
    #: BCP-47; None lets the recogniser decide, which a many-language agent needs.
    language: str | None
    keyterms: list[str] = Field(default_factory=list, max_length=50)
    #: The quiet that ends the caller's turn.
    silence_ms: int = Field(ge=100, le=3000)


class ThinkingConfig(BaseModel):
    model_config = _STRICT

    model: str
    temperature: float = Field(ge=0, le=2)
    max_tokens: int = Field(ge=50, le=4000)


class SpeakingConfig(BaseModel):
    model_config = _STRICT

    provider: SpeechProvider
    model: str
    voice: str
    language: str
    speed: float | None = None
    volume: float | None = None
    emotion: str | None = None
    dictionary_id: str | None = None


class SessionKeys(BaseModel):
    """The provider keys this one call runs on."""

    model_config = _STRICT

    sarvam: SecretStr
    google: SecretStr
    cartesia: SecretStr | None = None


#: What the loop itself lets an agent do on the line. The last is the name Bolna's adapter gives
#: the same tool, so a script that mentions it means one thing on either engine.
END_CALL: Final = "end_call"
VOICEMAIL: Final = "voicemail_reached"
HAND_OVER: Final = "transfer_call_to_team"
LINE_TOOLS: Final = frozenset({END_CALL, VOICEMAIL, HAND_OVER})


class SessionTool(BaseModel):
    """One thing the agent can do mid-call: a POST to our API carrying the model's values."""

    model_config = _STRICT

    name: str
    description: str
    #: JSON-schema properties by parameter name, and the ones the model must fill.
    properties: dict[str, dict[str, str]]
    required: list[str]
    url: str
    headers: dict[str, SecretStr]
    #: Said while it runs, when the tool may take longer than a breath.
    say_before: str | None = None


class HandOver(BaseModel):
    """A person on duty who can take the call, and what the agent says first."""

    model_config = _STRICT

    trigger: str
    say_before: str


class CallManners(BaseModel):
    """How the agent behaves on the line: the client's call settings, in our words."""

    model_config = _STRICT

    max_call_seconds: int = Field(ge=30, le=7200)
    end_when_finished: bool
    #: Words said over the agent before it stops; 1 stops it at any speech.
    interrupt_words: int = Field(ge=1, le=6)
    #: Hold the opening until the person who picked up speaks, or this long in silence.
    wait_to_open_ms: int | None = None
    nudge_after_s: int | None = None
    nudge_count: int = 0
    nudge_phrase: str = ""
    end_after_silence_s: int | None = None
    filler_lines: list[str] = Field(default_factory=list, max_length=20)
    filler_after_ms: int = Field(ge=200, le=10_000)
    leave_on_voicemail: bool = False
    #: The quiet after a goodbye in which the caller may still say something.
    goodbye_wait_ms: int = Field(default=1500, ge=500, le=10_000)
    #: A nudge is a question, so the line is not closed on silence sooner than this after one.
    nudge_answer_ms: int = Field(default=4000, ge=1000, le=20_000)
    #: How long before the limit the model is told to finish.
    wrap_up_s: int = Field(default=30, ge=10, le=120)


class ReportedTurn(BaseModel):
    model_config = _STRICT

    speaker: Speaker
    text: str = Field(max_length=8000)
    start_ms: int = Field(ge=0)
    end_ms: int | None = None


class CameBack(BaseModel):
    """The caller was put through and nobody picked up: the call goes on where it was."""

    model_config = _STRICT

    #: What was said before, on the call's clock.
    turns: list[ReportedTurn] = Field(default_factory=list, max_length=2000)
    #: What the model is told happened, and what to do about it.
    note: str
    #: How far into the call this part begins.
    began_ms: int = Field(ge=0)
    #: Where the audio so far is read, so the call's one recording is put back whole.
    recording_so_far: SecretStr | None = None


class VoiceSession(BaseModel):
    """Everything one call runs on."""

    model_config = _STRICT

    engine_call_id: str
    direction: CallDirection
    system_prompt: str
    #: Returned in the report from what the loop really held, so a prompt that did not arrive
    #: whole is caught on the first call (hard rule 5).
    prompt_sha256: str
    first_words: str
    hearing: HearingConfig
    thinking: ThinkingConfig
    speaking: SpeakingConfig
    keys: SessionKeys
    tools: list[SessionTool] = Field(default_factory=list, max_length=20)
    hand_over: HandOver | None = None
    manners: CallManners
    #: What the loop says on its own account, by `voice_lines.LineKey`, in the call's language.
    own_lines: dict[str, str] = Field(default_factory=dict, max_length=20)
    #: Where the call's audio is put when it ends; None when the call is not recorded.
    recording_url: SecretStr | None = None
    #: Which time on the line this is, from 0, given back on the report.
    part: int = Field(default=0, ge=0)
    came_back: CameBack | None = None


class RefusedSession(BaseModel):
    """A call no agent may take (no credit, no agent, a paused line). The loop hangs up."""

    model_config = _STRICT

    refused: Literal[True] = True
    reason: str


class TurnTiming(BaseModel):
    """How long one reply took, in milliseconds from the end of the caller's speech."""

    model_config = _STRICT

    turn: int = Field(ge=0)
    first_token_ms: int | None = None
    first_audio_ms: int | None = None
    #: The first sound was a filler line rather than the answer.
    filler_first: bool = False


class CallSpend(BaseModel):
    """What the call used of each provider, counted by the loop."""

    model_config = _STRICT

    heard_seconds: float = Field(default=0, ge=0)
    spoken_characters: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)


EndReason = Literal[
    "caller_hung_up",
    "agent_finished",
    "handed_over",
    "silence",
    "time_limit",
    "voicemail",
    "provider_failed",
    "shut_down",
]


class CallReport(BaseModel):
    """The loop's one account of a call that was answered."""

    model_config = _STRICT

    engine_call_id: str
    carrier_call_id: _Ref
    end_reason: EndReason
    answered_at: datetime
    ended_at: datetime
    prompt_sha256: str
    turns: list[ReportedTurn] = Field(default_factory=list, max_length=2000)
    timings: list[TurnTiming] = Field(default_factory=list, max_length=2000)
    spend: CallSpend = Field(default_factory=CallSpend)
    interruptions: int = Field(default=0, ge=0)
    #: A provider that failed during the call, by what it does; never its message.
    failed_provider: Literal["hearing", "thinking", "speaking", ""] = ""
    recorded: bool = False
    #: `VoiceSession.part`. Times are on this part's own clock.
    part: int = Field(default=0, ge=0)


__all__ = [
    "END_CALL",
    "HAND_OVER",
    "LINE_TOOLS",
    "SESSIONS_PATH",
    "VOICEMAIL",
    "CallManners",
    "CallReport",
    "CallSpend",
    "CameBack",
    "CarrierName",
    "EndReason",
    "HandOver",
    "HearingConfig",
    "OpenSession",
    "RefusedSession",
    "ReportedTurn",
    "SessionKeys",
    "SessionTool",
    "SpeakingConfig",
    "SpeechProvider",
    "ThinkingConfig",
    "TurnTiming",
    "VoiceSession",
]
